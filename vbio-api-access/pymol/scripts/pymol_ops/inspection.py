from __future__ import annotations

from typing import Any

from .common import BLANK_CHAIN, CHAIN_SELECTION, CRYSTALLIZATION_ADDITIVES, NUCLEIC_RESN, SOLVENT_RESN, STANDARD_AA, residue_number


def inspect_object(cmd: Any, obj: str) -> dict[str, Any]:
    model = cmd.get_model(obj)
    chain_res: dict[str, dict[tuple[str, str], str]] = {}
    secondary: dict[str, dict[str, str]] = {}
    ligands_map: dict[tuple[str, str, str], int] = {}
    metals: set[str] = set()
    additives: set[str] = set()
    solvent_atoms = 0
    bfactors: list[float] = []
    chain_indices: set[int] = set()
    metal_indices: set[int] = set()
    cmd.iterate(f"({obj}) and ({CHAIN_SELECTION})", "ids.add(index)", space={"ids": chain_indices})
    cmd.iterate(f"({obj}) and metals", "ids.add(index)", space={"ids": metal_indices})

    for atom in model.atom:
        bfactors.append(float(atom.b))
        resn = str(atom.resn or "").strip().upper()
        chain = str(atom.chain or "").strip() or BLANK_CHAIN
        resi = residue_number(atom)
        if resn in SOLVENT_RESN:
            solvent_atoms += 1
        elif atom.index in chain_indices:
            chain_res.setdefault(chain, {})[(resi, resn)] = resn
            if atom.name == "CA" and atom.symbol == "C" and atom.q > 0:
                secondary.setdefault(chain, {})[resi] = atom.ss
        elif atom.index in metal_indices:
            metals.add(resn)
        elif resn in CRYSTALLIZATION_ADDITIVES:
            additives.add(resn)
        else:
            ligands_map[(chain, resi, resn)] = ligands_map.get((chain, resi, resn), 0) + 1

    chains: list[dict[str, Any]] = []
    for chain_id in sorted(chain_res):
        residues = chain_res[chain_id]
        resn_values = list(residues.values())
        aa_count = sum(1 for rn in resn_values if rn in STANDARD_AA)
        na_count = sum(1 for rn in resn_values if rn in NUCLEIC_RESN)
        non_std = sorted({rn for rn in resn_values if rn not in STANDARD_AA and rn not in NUCLEIC_RESN})
        if na_count > aa_count:
            kind = "nucleic"
        elif chain_id not in secondary and not aa_count:
            kind = "linked"
        elif len(residues) <= 35:
            kind = "peptide"
        else:
            kind = "protein"
        chains.append({
            "chain": chain_id,
            "kind": kind,
            "residue_count": len(residues),
            "non_natural": non_std,
        })

    ligands = [
        {"chain": chain, "resi": resi, "resn": resn, "atoms": count}
        for (chain, resi, resn), count in sorted(ligands_map.items())
    ]

    b_min = round(min(bfactors), 3) if bfactors else None
    b_max = round(max(bfactors), 3) if bfactors else None
    if b_min is None or b_max is None or (b_min == 0.0 and b_max == 0.0):
        bfactor_hint = "none"
    elif 0.0 <= b_min and b_max <= 1.05:
        bfactor_hint = "0-1 (consistent with normalized pLDDT or low B-factors)"
    elif 0.0 <= b_min and b_max <= 100.5:
        bfactor_hint = "0-100 (consistent with pLDDT or crystallographic B-factors)"
    else:
        bfactor_hint = "bfactor"

    return {
        "object": obj,
        "atom_count": len(model.atom),
        "states": int(cmd.count_states(obj)),
        "hydrogens": int(cmd.count_atoms(f"({obj}) and hydro")),
        "altlocs": int(cmd.count_atoms(f"({obj}) and not alt ''")),
        "chains": chains,
        "secondary_structure": {
            chain: {"helix": sum(ss == "H" for ss in residues.values()),
                    "sheet": sum(ss == "S" for ss in residues.values()), "observed": len(residues)}
            for chain, residues in secondary.items()
        },
        "ligands": ligands,
        "metals": sorted(metals),
        "additives": sorted(additives),
        "solvent_atoms": solvent_atoms,
        "bfactor_range": [b_min, b_max],
        "bfactor_hint": bfactor_hint,
    }
