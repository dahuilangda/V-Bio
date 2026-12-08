"""Chemical component dictionary access: one parse per component."""

from __future__ import annotations

import os
import pickle
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import gemmi
import numpy as np


@dataclass(frozen=True)
class CcdComponent:
    name: str
    coords: dict[str, np.ndarray] = field(default_factory=dict)
    bonds: list[tuple[str, str]] = field(default_factory=list)
    rotatable_bonds: frozenset[tuple[str, str]] = field(default_factory=frozenset)


def _root() -> Path:
    root = os.environ.get("PROTENIX_ROOT_DIR", "").strip()
    if not root:
        raise RuntimeError("PROTENIX_ROOT_DIR is not set")
    return Path(root) / "common"


@lru_cache(maxsize=None)
def _document() -> object:
    return gemmi.cif.read(str(_root() / "components.cif"))


def ccd_root() -> Path:
    return _root()


@lru_cache(maxsize=None)
def ccd_templates() -> dict:
    """Reference molecules keyed by component name; empty when the cache has none."""
    path = _root() / "components.cif.rdkit_mol.pkl"
    if not path.is_file():
        return {}
    with path.open("rb") as handle:
        return pickle.load(handle)


@lru_cache(maxsize=None)
def _component(name: str) -> CcdComponent | None:
    block = _document().find_block(name)
    if block is None:
        return None
    coords: dict[str, np.ndarray] = {}
    table = block.find(
        "_chem_comp_atom.",
        ["atom_id", "pdbx_model_Cartn_x_ideal", "pdbx_model_Cartn_y_ideal", "pdbx_model_Cartn_z_ideal",
         "model_Cartn_x", "model_Cartn_y", "model_Cartn_z"],
    )
    for row in table:
        atom = str(row[0]).strip()
        try:
            coords[atom] = np.array([float(row[1]), float(row[2]), float(row[3])])
        except (ValueError, IndexError):
            try:
                coords[atom] = np.array([float(row[4]), float(row[5]), float(row[6])])
            except (ValueError, IndexError):
                continue
    bonds = [(str(row[0]).strip(), str(row[1]).strip())
             for row in block.find("_chem_comp_bond.", ["atom_id_1", "atom_id_2"])]
    orders = [str(value).strip().upper()
              for value in block.find_values("_chem_comp_bond.value_order")] or [""] * len(bonds)
    aromatic = [str(value).strip().upper() == "Y"
                for value in block.find_values("_chem_comp_bond.pdbx_aromatic_flag")] or [True] * len(bonds)
    return CcdComponent(
        name=name, coords=coords, bonds=bonds,
        rotatable_bonds=_rotatable_bonds(bonds, orders, aromatic))


def _rotatable_bonds(
    bonds: list[tuple[str, str]], orders: list[str], aromatic: list[bool],
) -> frozenset[tuple[str, str]]:
    """Single bonds outside every ring."""
    neighbours: dict[str, set[str]] = {}
    for first, second in bonds:
        neighbours.setdefault(first, set()).add(second)
        neighbours.setdefault(second, set()).add(first)
    rotatable = set()
    for position, (first, second) in enumerate(bonds):
        if orders[position] != "SING" or aromatic[position]:
            continue
        seen, pending = {first}, [first]
        while pending and second not in seen:
            atom = pending.pop()
            for other in neighbours[atom]:
                if (atom, other) in ((first, second), (second, first)):
                    continue
                if other not in seen:
                    seen.add(other)
                    pending.append(other)
        if second not in seen:
            rotatable.add((first, second))
    return frozenset(rotatable)


def component(res_name: str) -> CcdComponent | None:
    """The dictionary entry of a component, or None when it has none."""
    return _component(res_name.strip().upper())


def ideal_coordinates(res_name: str) -> dict[str, np.ndarray]:
    return (component(res_name) or CcdComponent(res_name.strip().upper())).coords


def bond_graph(res_name: str) -> tuple[dict[str, np.ndarray], list[tuple[str, str]]] | None:
    entry = component(res_name)
    return (entry.coords, entry.bonds) if entry is not None else None


def template(res_name: str):
    """The RDKit reference molecule of a component, or None when it has none."""
    entry = component(res_name)
    return ccd_templates().get(entry.name) if entry is not None else None
