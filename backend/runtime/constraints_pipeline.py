from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from Bio import Align
import gemmi
import yaml


def build_alignment_indices(query_seq: str, template_seq: str) -> Tuple[List[int], List[int]]:
    if not query_seq or not template_seq:
        return [], []

    aligner = Align.PairwiseAligner()
    aligner.mode = "global"
    alignment = aligner.align(query_seq, template_seq)[0]
    query_indices: List[int] = []
    template_indices: List[int] = []

    for query_block, template_block in zip(alignment.aligned[0], alignment.aligned[1]):
        q_start, q_end = query_block
        t_start, t_end = template_block
        length = min(q_end - q_start, t_end - t_start)
        for offset in range(length):
            query_indices.append(int(q_start + offset))
            template_indices.append(int(t_start + offset))

    return query_indices, template_indices


def build_chain_sequence_map(yaml_data: dict) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for item in yaml_data.get("sequences", []):
        if not isinstance(item, dict):
            continue
        protein = item.get("protein") or item.get("proteinChain")
        if protein is None or not isinstance(protein, dict):
            continue
        seq = protein.get("sequence", "")
        ids = protein.get("id") or protein.get("chain_id")
        if isinstance(ids, list):
            chain_ids = ids
        else:
            chain_ids = [ids] if ids is not None else []
        if not chain_ids:
            continue
        for chain_id in chain_ids:
            mapping[chain_id] = seq
    return mapping


def _normalize_chain_id_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item is not None and str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def sanitize_constraints_for_chain_lengths(yaml_content: str) -> str:
    yaml_data = yaml.safe_load(yaml_content) or {}
    if not isinstance(yaml_data, dict):
        raise ValueError("constraint sanitization expects a YAML mapping at the top level.")
    constraints = yaml_data.get("constraints")
    if not isinstance(constraints, list) or not constraints:
        return yaml_content

    from backend.runtime.run_single_prediction import (
        _extract_protein_chain_lengths_from_yaml,
        _extract_sequence_chain_types_from_yaml,
    )
    _extract_sequence_chain_types_from_yaml(yaml_data)
    chain_lengths = _extract_protein_chain_lengths_from_yaml(yaml_data)
    if not chain_lengths:
        return yaml_content

    invalid_pocket_contacts: List[str] = []
    invalid_bonds: List[str] = []
    for constraint in constraints:
        if not isinstance(constraint, dict):
            continue
        pocket = constraint.get("pocket")
        if isinstance(pocket, dict):
            contacts = pocket.get("contacts")
            if not isinstance(contacts, list):
                continue
            for contact in contacts:
                if not isinstance(contact, (list, tuple)) or len(contact) < 2:
                    invalid_pocket_contacts.append(str(contact))
                    continue
                chain_id = str(contact[0] or "").strip()
                try:
                    residue_number = int(contact[1])
                except Exception:
                    residue_number = 0
                chain_len = int(chain_lengths.get(chain_id) or 0)
                if not chain_id or residue_number <= 0 or (chain_len > 0 and residue_number > chain_len):
                    invalid_pocket_contacts.append(f"{chain_id}:{residue_number}")
            continue

        bond = constraint.get("bond")
        if isinstance(bond, dict):
            atom2 = bond.get("atom2")
            if isinstance(atom2, (list, tuple)) and len(atom2) >= 2:
                chain_id = str(atom2[0] or "").strip()
                try:
                    residue_number = int(atom2[1])
                except Exception:
                    residue_number = 0
                chain_len = int(chain_lengths.get(chain_id) or 0)
                if not (chain_id and residue_number > 0 and (chain_len <= 0 or residue_number <= chain_len)):
                    invalid_bonds.append(f"{chain_id}:{residue_number}")
                continue

    if invalid_pocket_contacts or invalid_bonds:
        pocket_preview = ", ".join(invalid_pocket_contacts[:8]) if invalid_pocket_contacts else ""
        bond_preview = ", ".join(invalid_bonds[:8]) if invalid_bonds else ""
        raise ValueError(
            "Invalid constraints for protein chain length mapping. "
            f"invalid_pocket_contacts=[{pocket_preview}] invalid_bonds=[{bond_preview}]"
        )
    return yaml_content


def _load_template_chain_mappings(
    template_path: Path,
    preferred_chain: Optional[str] = None,
) -> List[Tuple[str, str, List[int]]]:
    structure = gemmi.read_structure(str(template_path))
    structure.setup_entities()
    if len(structure) == 0:
        return []
    aa3_to1 = {
        "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G",
        "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P", "SER": "S",
        "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V", "SEC": "U", "PYL": "O",
    }
    preferred = str(preferred_chain or "").strip()
    chains: List[Tuple[str, str, List[int]]] = []
    for chain in structure[0]:
        seen: set[Tuple[int, str]] = set()
        sequence_chars: List[str] = []
        residue_numbers: List[int] = []
        for residue in chain:
            if residue.het_flag != "A":
                continue
            residue_key = (int(residue.seqid.num), str(residue.seqid.icode or "").strip())
            if residue_key in seen:
                continue
            seen.add(residue_key)
            residue_numbers.append(int(residue.seqid.num))
            sequence_chars.append(aa3_to1.get(str(residue.name or "").strip().upper(), "X"))
        if sequence_chars:
            chains.append((str(chain.name or "").strip(), "".join(sequence_chars), residue_numbers))
    chains.sort(key=lambda c: c[0] != preferred)
    return chains


def _build_template_residue_maps(
    templates: List[dict],
    yaml_data: Dict[str, Any],
) -> Dict[str, Dict[int, int]]:
    if not templates:
        return {}

    chain_seq_map = build_chain_sequence_map(yaml_data)
    if not chain_seq_map:
        return {}

    mapping_by_chain: Dict[str, Dict[int, int]] = {}
    for template in templates:
        chain_ids = [
            str(chain)
            for chain in (template.get("target_chain_ids") or template.get("chain_id") or [])
        ]
        source = (template.get("author_path") or template.get("cif")
                  or template.get("mmcif") or template.get("pdb"))
        source_path = Path(str(source or "").strip())
        if not source or not source_path.is_file():
            continue
        template_chains = _load_template_chain_mappings(
            source_path, template.get("template_chain_id") or template.get("template_id"))
        if not template_chains:
            continue

        for query_chain in chain_ids or sorted(chain_seq_map):
            query_seq = str(chain_seq_map.get(query_chain) or "").strip()
            if not query_seq:
                continue
            for template_chain_name, template_seq, residue_numbers in template_chains:
                query_indices, template_indices = build_alignment_indices(query_seq, template_seq)
                if not query_indices or not template_indices:
                    continue
                template_to_query = {int(t): int(q) + 1 for q, t in zip(query_indices, template_indices)}
                residue_map: Dict[int, int] = {}
                for template_idx, residue_number in enumerate(residue_numbers):
                    mapped_pos = template_to_query.get(int(template_idx))
                    if mapped_pos is not None:
                        residue_map[int(residue_number)] = int(mapped_pos)
                if not residue_map:
                    continue
                existing = mapping_by_chain.get(query_chain)
                if not existing or len(residue_map) > len(existing):
                    mapping_by_chain[query_chain] = residue_map
                if not chain_ids:
                    existing_by_name = mapping_by_chain.get(template_chain_name)
                    if not existing_by_name or len(residue_map) > len(existing_by_name):
                        mapping_by_chain[template_chain_name] = residue_map

    return mapping_by_chain


def remap_constraints_by_template_alignment(yaml_content: str, templates: Optional[List[dict]] = None) -> str:
    try:
        yaml_data = yaml.safe_load(yaml_content) or {}
    except Exception:
        return yaml_content
    if not isinstance(yaml_data, dict):
        return yaml_content

    constraints = yaml_data.get("constraints")
    if not isinstance(constraints, list) or not constraints:
        return yaml_content

    mapping_by_chain = _build_template_residue_maps(templates or [], yaml_data)

    if not mapping_by_chain:
        return yaml_content

    replaced_contacts = 0
    for constraint in constraints:
        if not isinstance(constraint, dict):
            continue
        pocket = constraint.get("pocket")
        if not isinstance(pocket, dict):
            continue
        contacts = pocket.get("contacts")
        if not isinstance(contacts, list):
            continue
        next_contacts: List[List[Any]] = []
        for contact in contacts:
            if not isinstance(contact, (list, tuple)) or len(contact) < 2:
                continue
            chain_id = str(contact[0] or "").strip()
            try:
                residue_number = int(contact[1])
            except Exception:
                residue_number = 0
            mapped = mapping_by_chain.get(chain_id, {}).get(residue_number)
            if mapped is not None and mapped != residue_number:
                replaced_contacts += 1
                residue_number = mapped
            next_contacts.append([chain_id, residue_number])
        pocket["contacts"] = next_contacts

    if replaced_contacts > 0:
        print(
            f"Remapped pocket contacts by template/query alignment: replaced={replaced_contacts}",
            file=sys.stderr,
        )
        yaml_data["constraints"] = constraints
        return yaml.safe_dump(yaml_data, sort_keys=False, default_flow_style=False)
    return yaml_content


def print_constraint_residue_summary(yaml_content: str) -> None:
    try:
        yaml_data = yaml.safe_load(yaml_content) or {}
    except Exception:
        return
    if not isinstance(yaml_data, dict):
        return
    from backend.runtime.run_single_prediction import _extract_protein_chain_lengths_from_yaml
    chain_lengths = _extract_protein_chain_lengths_from_yaml(yaml_data)
    constraints = yaml_data.get("constraints")
    if not isinstance(constraints, list) or not constraints:
        return
    chain_max_residue: Dict[str, int] = {}
    total_contacts = 0
    for constraint in constraints:
        if not isinstance(constraint, dict):
            continue
        pocket = constraint.get("pocket")
        if not isinstance(pocket, dict):
            continue
        contacts = pocket.get("contacts")
        if not isinstance(contacts, list):
            continue
        for contact in contacts:
            if not isinstance(contact, (list, tuple)) or len(contact) < 2:
                continue
            chain_id = str(contact[0] or "").strip()
            try:
                residue_number = int(contact[1])
            except Exception:
                continue
            if not chain_id:
                continue
            total_contacts += 1
            prev = int(chain_max_residue.get(chain_id) or 0)
            if residue_number > prev:
                chain_max_residue[chain_id] = residue_number
    if total_contacts <= 0:
        return
    print(
        f"Constraint summary: total_contacts={total_contacts}, max_residue_by_chain={chain_max_residue}, chain_lengths={chain_lengths}",
        file=sys.stderr,
    )


