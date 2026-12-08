"""Covalent topology around the unpinned atoms, for the engine's motion space."""
from __future__ import annotations

from typing import Any

import numpy as np

from core.ccd import component

_BACKBONE = frozenset({"N", "CA", "C", "O", "OXT"})
_DISULFIDE = 2.15


def free_atom_bonds(
    info: dict[str, Any],
    coords: np.ndarray,
    mask: np.ndarray,
    pin: np.ndarray,
    declared: list[tuple[int, int]],
) -> dict[str, np.ndarray] | None:
    """The covalent bonds with at least one unpinned atom, and which of them rotate.

    Intra-residue bonds come from the chemical components; ``declared`` holds
    (row, row) bonds outside them, such as a ring closure or a linker
    attachment. A bond rotates when its component lists it as a single bond
    outside every ring; peptide links never rotate. None without free atoms.
    """
    asym = np.asarray(info["asym"])
    res_id = np.asarray(info["res_id"])
    names = np.asarray(info["atom_names"]).astype(str)
    comp_ids = np.asarray(info["comp_ids"]).astype(str)
    present = np.asarray(mask) > 0
    free = present & (np.asarray(pin) <= 0)

    residues: dict[tuple[int, int], dict[str, int]] = {}
    for row in np.nonzero(present)[0]:
        residues.setdefault((int(asym[row]), int(res_id[row])), {})[names[row]] = int(row)

    index: list[list[int]] = []
    rotatable: list[bool] = []
    seen: set[tuple[int, int]] = set()

    def add(first: int, second: int, rotates: bool = False) -> None:
        key = (min(first, second), max(first, second))
        if key not in seen:
            seen.add(key)
            index.append(list(key))
            rotatable.append(rotates)

    sulfurs = []
    for (chain, residue), atoms in residues.items():
        if "SG" in atoms and comp_ids[atoms["SG"]].upper() == "CYS":
            sulfurs.append(atoms["SG"])
        if not any(free[row] for row in atoms.values()):
            continue
        entry = component(str(comp_ids[next(iter(atoms.values()))]))
        if entry is not None:
            for first, second in entry.bonds:
                if first in atoms and second in atoms:
                    add(atoms[first], atoms[second],
                        (first, second) in entry.rotatable_bonds
                        and not {first, second} <= _BACKBONE)
        previous = residues.get((chain, residue - 1), {})
        following = residues.get((chain, residue + 1), {})
        if "N" in atoms and "C" in previous:
            add(previous["C"], atoms["N"])
        if "C" in atoms and "N" in following:
            add(atoms["C"], following["N"])
    for position, first in enumerate(sulfurs):
        for second in sulfurs[position + 1:]:
            if (free[first] or free[second]) and float(
                    np.linalg.norm(coords[first] - coords[second])) <= _DISULFIDE:
                add(first, second, True)
    for first, second in declared:
        add(first, second)
    if not index:
        return None
    return {
        "bond_index": np.asarray(index, dtype=np.int64).T,
        "bond_rotatable": np.asarray(rotatable, dtype=bool),
        "backbone": present & np.isin(names, sorted(_BACKBONE)),
    }
