from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import yaml

from backend.core.errors import UserInputError
from backend.services.common_utils import ProteinMsaMode, classify_protein_msa
from backend.runtime.backends.request import PredictionRequest


_ELEMENT_SYMBOL_RE = re.compile(r"^[A-Za-z]{1,2}$")
DEFAULT_POCKET_DISTANCE = 8.0
MIN_POCKET_DISTANCE = 4.5


@dataclass
class ChainAssignment:
    chain_id: str
    entity: int
    copy_index: int
    entity_kind: str


@dataclass
class ProtenixPreparation:
    input_name: str
    payload: List[Dict[str, Any]]
    chain_assignments: Dict[str, ChainAssignment]
    chain_alias_map: Dict[str, str]
    entity_chain_ids: Dict[int, List[str]]
    entity_kinds: Dict[int, str]
    entity_seq_positions: Dict[int, int]
    entity_msa_modes: Dict[int, ProteinMsaMode]


def _sanitize_label(label: Optional[str], fallback: str) -> str:
    text = (label or "").strip()
    if not text:
        text = fallback
    safe = []
    for ch in text:
        if ch.isalnum() or ch in ("_", "-"):
            safe.append(ch)
        else:
            safe.append("_")
    sanitized = "".join(safe)
    return sanitized or fallback




def _normalize_ids(raw_ids_value: Any) -> Optional[List[str]]:
    if raw_ids_value is None:
        return None
    if isinstance(raw_ids_value, list):
        return [str(item) for item in raw_ids_value]
    return [str(raw_ids_value)]


def _coerce_positive_int(value: Any, context: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid integer for {context}: {value}") from exc
    if parsed <= 0:
        raise ValueError(f"{context} must be > 0, got {parsed}")
    return parsed


def _normalize_ion_symbol(smiles_value: str) -> Optional[str]:
    """Element symbol for a single-atom SMILES, else None.

    RDKit-based so every single-atom species is recognized regardless of
    charge, implicit hydrogens, or isotope notation: [Fe], [Fe+3], [Cl-],
    [Na+], [NH4+] (ammonium -> N), [OH-] (hydroxide -> O).  Multi-atom
    SMILES and unparseable input return None (normal ligand path).
    """
    from rdkit import Chem

    mol = Chem.MolFromSmiles(str(smiles_value).strip())
    if mol is None or mol.GetNumAtoms() != 1 or mol.GetNumBonds() != 0:
        return None
    symbol = mol.GetAtomWithIdx(0).GetSymbol()
    return symbol[0].upper() + symbol[1:].lower()


def _normalize_protenix_ccd_code(value: Any, context: str) -> str:
    code = str(value or "").strip().upper()
    if not code:
        raise UserInputError(f"{context} requires a non-empty CCD code.")
    if code.startswith("CCD_"):
        code = code[4:]
    if not re.fullmatch(r"[A-Z0-9]{1,12}", code):
        raise UserInputError(f"Invalid CCD code for {context}: {value}")
    return f"CCD_{code}"


def _normalize_protein_modifications(raw_mods: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_mods, list):
        return []
    mods: List[Dict[str, Any]] = []
    for item in raw_mods:
        if not isinstance(item, dict):
            continue
        ptm_type = (
            item.get("ptmType")
            or item.get("ccd")
            or item.get("ccdCode")
            or item.get("modification")
            or item.get("modificationType")
        )
        ptm_pos = item.get("ptmPosition")
        if ptm_pos is None:
            ptm_pos = item.get("position")
        if ptm_pos is None:
            ptm_pos = item.get("residuePosition")
        if ptm_type is None or ptm_pos is None:
            continue
        mods.append(
            {
                "ptmType": _normalize_protenix_ccd_code(ptm_type, "protein modification"),
                "ptmPosition": _coerce_positive_int(ptm_pos, "protein modification position"),
            }
        )
    return mods


def _normalize_nucleic_modifications(raw_mods: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_mods, list):
        return []
    mods: List[Dict[str, Any]] = []
    for item in raw_mods:
        if not isinstance(item, dict):
            continue
        mod_type = item.get("modificationType") or item.get("modification") or item.get("ccd")
        base_pos = item.get("basePosition")
        if base_pos is None:
            base_pos = item.get("position")
        if base_pos is None:
            base_pos = item.get("residuePosition")
        if mod_type is None or base_pos is None:
            continue
        mods.append(
            {
                "modificationType": _normalize_protenix_ccd_code(mod_type, "nucleic acid modification"),
                "basePosition": _coerce_positive_int(base_pos, "nucleic acid modification position"),
            }
        )
    return mods


def _parse_bond_atom(
    atom_data: Any,
    chain_alias_map: Dict[str, str],
    chain_assignments: Dict[str, ChainAssignment],
) -> Tuple[ChainAssignment, int, str]:
    if not isinstance(atom_data, (list, tuple)) or len(atom_data) != 3:
        raise ValueError(
            "Bond atom specification must be [chain_id, residue_index, atom_name]."
        )

    chain_raw, residue_raw, atom_name = atom_data
    chain_key = str(chain_raw).strip()
    if not chain_key:
        raise ValueError("Bond atom chain ID cannot be empty.")

    resolved = (
        chain_alias_map.get(chain_key)
        or chain_alias_map.get(chain_key.upper())
        or chain_alias_map.get(chain_key.lower())
    )
    if not resolved:
        raise ValueError(f"Unknown chain ID '{chain_raw}' referenced in bond constraint.")

    assignment = chain_assignments.get(resolved)
    if assignment is None:
        raise ValueError(f"Unknown chain ID '{chain_raw}' referenced in bond constraint.")

    residue_index = _coerce_positive_int(residue_raw, f"bond residue for chain {resolved}")
    atom_label = str(atom_name).strip()
    if not atom_label:
        raise ValueError("Bond atom name cannot be empty.")

    return assignment, residue_index, atom_label


def _build_covalent_bond_payload(
    assignment1: ChainAssignment,
    residue1: int,
    atom1: str,
    assignment2: ChainAssignment,
    residue2: int,
    atom2: str,
) -> Dict[str, Any]:
    return {
        "entity1": assignment1.entity,
        "copy1": assignment1.copy_index,
        "position1": residue1,
        "atom1": atom1,
        "entity2": assignment2.entity,
        "copy2": assignment2.copy_index,
        "position2": residue2,
        "atom2": atom2,
    }


def _resolve_chain(
    chain: Any,
    chain_alias_map: Dict[str, str],
    chain_assignments: Dict[str, ChainAssignment],
    context: str,
) -> ChainAssignment:
    key = str(chain).strip()
    assignment = (
        chain_assignments.get(chain_alias_map.get(key))
        or chain_assignments.get(chain_alias_map.get(key.upper()))
        or chain_assignments.get(chain_alias_map.get(key.lower()))
    )
    if assignment is None:
        raise ValueError(f"{context} references unknown chain {chain!r}.")
    return assignment


def _covalent_bond(
    bond: Dict[str, Any],
    chain_alias_map: Dict[str, str],
    chain_assignments: Dict[str, ChainAssignment],
) -> Dict[str, Any]:
    assignment1, residue1, atom1 = _parse_bond_atom(bond.get("atom1"), chain_alias_map, chain_assignments)
    assignment2, residue2, atom2 = _parse_bond_atom(bond.get("atom2"), chain_alias_map, chain_assignments)
    return _build_covalent_bond_payload(assignment1, residue1, atom1, assignment2, residue2, atom2)


def _pocket_constraint(
    pocket: Dict[str, Any],
    chain_alias_map: Dict[str, str],
    chain_assignments: Dict[str, ChainAssignment],
    entity_kinds: Dict[int, str],
) -> Dict[str, Any]:
    binder = _resolve_chain(pocket.get("binder"), chain_alias_map, chain_assignments, "Pocket constraint binder")
    if entity_kinds[binder.entity] != "protein":
        raise ValueError("Pocket constraint binder must be a protein chain.")
    contacts = pocket.get("contacts") or []
    if not contacts:
        raise ValueError("Pocket constraint needs at least one contact residue.")
    contact_residues: List[Dict[str, Any]] = []
    for chain, position in contacts:
        assignment = _resolve_chain(chain, chain_alias_map, chain_assignments, "Pocket constraint contact")
        label = f"Pocket contact {chain}:{position}"
        if entity_kinds[assignment.entity] != "protein":
            raise ValueError(f"{label} must be a protein residue.")
        if (assignment.entity, assignment.copy_index) == (binder.entity, binder.copy_index):
            raise ValueError(f"{label} lies on the binder chain itself.")
        contact_residues.append({
            "entity": assignment.entity,
            "copy": assignment.copy_index,
            "position": _coerce_positive_int(position, "pocket contact residue"),
        })
    max_distance = float(pocket.get("max_distance") or DEFAULT_POCKET_DISTANCE)
    if max_distance < MIN_POCKET_DISTANCE:
        raise ValueError(
            f"Pocket max_distance must be at least {MIN_POCKET_DISTANCE} A, got {max_distance}."
        )
    return {
        "pocket": {
            "max_distance": max_distance,
            "binder_chain": {"entity": binder.entity, "copy": binder.copy_index},
            "contact_residues": contact_residues,
        }
    }


def parse_yaml_for_protenix(
    yaml_content: str,
    default_input_name: str = "boltz_protenix",
) -> ProtenixPreparation:
    data = yaml.safe_load(yaml_content) or {}
    request = PredictionRequest.from_yaml(yaml_content)

    input_name = data.get("name") or data.get("title") or default_input_name
    input_name = _sanitize_label(str(input_name), default_input_name)

    chain_assignments: Dict[str, ChainAssignment] = {}
    chain_alias_map: Dict[str, str] = {}
    entity_chain_ids: Dict[int, List[str]] = {}
    entity_kinds: Dict[int, str] = {}
    entity_seq_positions: Dict[int, int] = {}
    entity_msa_modes: Dict[int, ProteinMsaMode] = {}

    sequences_payload: List[Dict[str, Any]] = []
    entity_index = 0

    def prepare_chain_ids(raw_ids: List[str]) -> List[str]:
        for chain_id in raw_ids:
            chain_alias_map[chain_id] = chain_id
            chain_alias_map[chain_id.upper()] = chain_id
            chain_alias_map[chain_id.lower()] = chain_id
        return list(raw_ids)

    for entity in request.entities:
        entity_type = entity.kind
        info = entity.raw
        if entity_type == "ion":
            entity_type = "ligand"
            info = {"id": entity.ids, "ccd": entity.ccd}
        raw_ids_list = list(entity.ids)

        entity_index += 1

        if entity_type == "protein":
            sequence = str(info.get("sequence", "")).strip().upper()
            if not sequence:
                raise ValueError("Protein entries must include a non-empty sequence.")
            chain_ids = prepare_chain_ids(raw_ids_list)
            payload: Dict[str, Any] = {
                "sequence": sequence,
                "count": len(chain_ids),
            }
            raw_msa = info.get("msa")
            entity_msa_modes[entity_index] = classify_protein_msa(raw_msa)
            if raw_msa is not None:
                if isinstance(raw_msa, dict):
                    legacy_msa = dict(raw_msa)
                    if legacy_msa:
                        payload["msa"] = legacy_msa
                else:
                    msa_text = str(raw_msa).strip()
                    if msa_text and msa_text.lower() != "empty":
                        payload["unpairedMsaPath"] = msa_text
            mods = _normalize_protein_modifications(info.get("modifications"))
            if mods:
                payload["modifications"] = mods
            sequences_payload.append({"proteinChain": payload})
            entity_kinds[entity_index] = "protein"

        elif entity_type == "dna":
            sequence = str(info.get("sequence", "")).strip().upper()
            if not sequence:
                raise ValueError("DNA entries must include a non-empty sequence.")
            chain_ids = prepare_chain_ids(raw_ids_list)
            payload = {
                "sequence": sequence,
                "count": len(chain_ids),
            }
            mods = _normalize_nucleic_modifications(info.get("modifications"))
            if mods:
                payload["modifications"] = mods
            sequences_payload.append({"dnaSequence": payload})
            entity_kinds[entity_index] = "dna"

        elif entity_type == "rna":
            sequence = str(info.get("sequence", "")).strip().upper()
            if not sequence:
                raise ValueError("RNA entries must include a non-empty sequence.")
            chain_ids = prepare_chain_ids(raw_ids_list)
            payload = {
                "sequence": sequence,
                "count": len(chain_ids),
            }
            mods = _normalize_nucleic_modifications(info.get("modifications"))
            if mods:
                payload["modifications"] = mods
            sequences_payload.append({"rnaSequence": payload})
            entity_kinds[entity_index] = "rna"

        elif entity_type == "ligand":
            chain_ids = prepare_chain_ids(raw_ids_list)
            ligand_text: Optional[str] = None
            ligand_from_ccd = "ccd" in info or "ccdCodes" in info
            if ligand_from_ccd:
                ccd_value = info.get("ccd", info.get("ccdCodes"))
                if isinstance(ccd_value, list):
                    raw_codes = [str(code).strip().upper() for code in ccd_value if str(code).strip()]
                else:
                    raw_codes = [str(ccd_value).strip().upper()]
                codes: List[str] = []
                for code in raw_codes:
                    code_text = code[4:] if code.startswith("CCD_") else code
                    if code_text:
                        codes.append(code_text)
                if not codes:
                    raise ValueError("Ligand CCD code must be non-empty.")
                ligand_text = f"CCD_{'_'.join(codes)}"
            elif "smiles" in info:
                ligand_text = str(info.get("smiles", "")).strip()
            if not ligand_text:
                raise ValueError("Ligand entries must define either non-empty 'ccd' or 'smiles'.")

            ion_symbol = None
            if not ligand_from_ccd:
                ion_symbol = _normalize_ion_symbol(ligand_text)
                if ion_symbol:
                    ion_symbol = ion_symbol.upper()
            if ion_symbol and _ELEMENT_SYMBOL_RE.match(ion_symbol):
                sequences_payload.append({"ion": {"ion": ion_symbol, "count": len(chain_ids)}})
                entity_kinds[entity_index] = "ion"
            else:
                sequences_payload.append({"ligand": {"ligand": ligand_text, "count": len(chain_ids)}})
                entity_kinds[entity_index] = "ligand"

        else:
            raise ValueError(f"Unsupported entity type '{entity_type}' in YAML for Protenix backend.")

        entity_chain_ids[entity_index] = list(chain_ids)
        entity_seq_positions[entity_index] = len(sequences_payload) - 1
        for copy_idx, chain_id in enumerate(chain_ids, start=1):
            chain_assignments[chain_id] = ChainAssignment(
                chain_id=chain_id,
                entity=entity_index,
                copy_index=copy_idx,
                entity_kind=entity_kinds[entity_index],
            )

    if not sequences_payload:
        raise ValueError("Failed to parse any valid sequence entries for Protenix input.")

    covalent_bonds: List[Dict[str, Any]] = []
    pocket: Optional[Dict[str, Any]] = None
    for constraint in data.get("constraints") or []:
        if not isinstance(constraint, dict):
            continue
        if "bond" in constraint:
            covalent_bonds.append(_covalent_bond(constraint["bond"], chain_alias_map, chain_assignments))
        elif "pocket" in constraint:
            if pocket is not None:
                raise ValueError("Protenix takes one pocket constraint per prediction.")
            pocket = _pocket_constraint(constraint["pocket"], chain_alias_map, chain_assignments, entity_kinds)
        else:
            raise ValueError(
                f"Unsupported constraint type in protenix input: {sorted(constraint.keys())}"
            )

    payload: List[Dict[str, Any]] = [{
        "name": input_name,
        "sequences": sequences_payload,
        "covalent_bonds": covalent_bonds,
    }]
    if pocket is not None:
        payload[0]["constraint"] = pocket

    return ProtenixPreparation(
        input_name=input_name,
        payload=payload,
        chain_assignments=chain_assignments,
        chain_alias_map=chain_alias_map,
        entity_chain_ids=entity_chain_ids,
        entity_kinds=entity_kinds,
        entity_seq_positions=entity_seq_positions,
        entity_msa_modes=entity_msa_modes,
    )


def apply_protein_msa_paths(
    prep: ProtenixPreparation,
    chain_msa_paths: Dict[str, str],
    disabled_msa_path: Optional[str] = None,
) -> int:
    if not prep.payload:
        return 0
    root_item = prep.payload[0]
    sequences = root_item.get("sequences", []) if isinstance(root_item, dict) else []

    assigned = 0
    for entity_index, chain_ids in prep.entity_chain_ids.items():
        if prep.entity_kinds.get(entity_index) != "protein":
            continue
        seq_pos = prep.entity_seq_positions.get(entity_index)
        if seq_pos is None or seq_pos < 0 or seq_pos >= len(sequences):
            continue
        entry = sequences[seq_pos]
        protein = entry.get("proteinChain") if isinstance(entry, dict) else None
        if not isinstance(protein, dict):
            continue

        protein.pop("pairedMsaPath", None)
        protein.pop("unpairedMsaPath", None)
        protein.pop("msa", None)

        mode = prep.entity_msa_modes[entity_index]
        if mode is ProteinMsaMode.DISABLED:
            if disabled_msa_path:
                protein["unpairedMsaPath"] = disabled_msa_path
            continue

        selected_path: Optional[str] = None
        for chain_id in chain_ids:
            candidate = chain_msa_paths.get(chain_id)
            if candidate:
                selected_path = str(candidate)
                break

        if selected_path:
            protein["unpairedMsaPath"] = selected_path
        if selected_path:
            assigned += 1
    return assigned


def serialize_protenix_json(content: Any) -> str:
    return json.dumps(content, indent=2, ensure_ascii=False)
