"""TFG constraint builders for protenix2dock."""
from __future__ import annotations

import math
from itertools import combinations
from typing import Any

import numpy as np

import logging

log = logging.getLogger("protenix2dock.core.constraints")

from core.ccd import component
from core.geometry_tables import (
    CLASH_OVERLAP,
    HYBRID_ANGLES,
    STD_AA_BONDS,
    vdw_radii,
    element_bond_angle,
    ideal_bond_band,
    ideal_bond_length_residue,
    named_bond_angle,
)


_STD_AA_BONDS = STD_AA_BONDS
_ideal_bond_length_residue = ideal_bond_length_residue
_BOND_BAND = 0.04
_CLOSURE_BAND = 0.08

def _hybrid_angle(comp: str, name: str) -> float | None:
    """Angle at a template atom from its hybridization, None in a strained ring or without a template."""
    from core import ccd

    mol = ccd.ccd_templates().get(comp.upper())
    index = (getattr(mol, "atom_map", None) or {}).get(name)
    if index is None:
        return None
    atom = mol.GetAtomWithIdx(index)
    if atom.IsInRingSize(3) or atom.IsInRingSize(4):
        return None
    return HYBRID_ANGLES.get(atom.GetHybridization().name)


def _enclosed_distance(info: dict[str, Any], first: int, centre: int, second: int) -> tuple[float, float]:
    """Rest length and band of the distance enclosed by two bonds sharing ``centre``."""
    asym = np.asarray(info["asym"])
    res_id = np.asarray(info["res_id"])
    comp_ids = np.asarray(info["comp_ids"])
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    names = np.asarray(info["atom_names"]).astype(str)

    def side(atom: int) -> tuple[str, str, str]:
        residue = str(comp_ids[atom]).upper()
        if int(asym[atom]) != int(asym[centre]) or int(res_id[atom]) != int(res_id[centre]):
            residue = "ALL"
        return residue, elements[atom], str(names[atom])

    first_residue, first_element, first_name = side(first)
    second_residue, second_element, second_name = side(second)
    centre_element, centre_name = elements[centre], str(names[centre])
    first_length = _ideal_bond_length_residue(
        first_residue, first_element, centre_element, first_name, centre_name)
    second_length = _ideal_bond_length_residue(
        second_residue, centre_element, second_element, centre_name, second_name)
    theta = named_bond_angle(first_name, centre_name, second_name, str(comp_ids[centre]))
    band = 0.12 if {first_name, centre_name, second_name} & {'N', 'CA', 'C', 'O'} else 0.20
    spans = any(int(asym[atom]) != int(asym[centre]) or int(res_id[atom]) != int(res_id[centre])
                for atom in (first, second))
    if theta is None and spans:
        closure = element_bond_angle((first_element, centre_element, second_element)) or _hybrid_angle(
            str(comp_ids[centre]), centre_name)
        if closure is not None:
            theta, band = closure, _CLOSURE_BAND
    rest = math.sqrt(max(
        first_length * first_length + second_length * second_length
        - 2 * first_length * second_length * math.cos(math.radians(theta or 111.0)), 0.25))
    return rest, band


def compute_free_chain_tfg_constraints(
    info: dict[str, Any],
    coords: np.ndarray,
    mask: np.ndarray,
    free_entities: set[int] | None = None,
    cyclic_chains: bool = False,
    detect_disulfides: bool = True,
) -> dict[str, np.ndarray] | None:
    """Bond and angle constraints for the free chains in official TFG format."""
    asym = info["asym"]
    res_id = info["res_id"]
    comp_of = np.asarray(info["comp_ids"])
    atom_names = [str(a) for a in np.asarray(info["atom_names"]).astype(str)]
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    asym_to_entity = info["asym_to_entity"]

    groups: dict[tuple[int, int], list[int]] = {}
    order: dict[int, list[int]] = {}
    for i in range(len(asym)):
        if mask[i] <= 0:
            continue
        asym_v, rid = int(asym[i]), int(res_id[i])
        if free_entities is not None and asym_to_entity[asym_v] not in free_entities:
            continue
        groups.setdefault((asym_v, rid), []).append(i)
        seq = order.setdefault(asym_v, [])
        if rid not in seq:
            seq.append(rid)

    index: list[list[int]] = []
    upper: list[float] = []
    lower: list[float] = []
    is_bond: list[int] = []
    is_angle: list[int] = []
    projected_rows: list[int] = []

    for asym_v, rids in order.items():
        residues: list[tuple[int, str, dict[str, int]]] = []
        for rid in rids:
            rows = groups.get((asym_v, rid), [])
            comp = str(comp_of[rows[0]]).upper() if rows else ""
            residues.append((rid, comp, {atom_names[i]: i for i in rows}))

        chain_bonds: set[tuple[int, int]] = set()

        def constrained_by_features(i: int, j: int) -> bool:
            return (asym[i] == asym[j] and res_id[i] == res_id[j]
                    and _STD_AA_BONDS.get(str(comp_of[i]).upper()) is None)

        def bond(i: int, j: int, rest: float | None = None, band: float | None = None) -> None:
            key = (min(i, j), max(i, j))
            if key in chain_bonds:
                return
            chain_bonds.add(key)
            if rest is None:
                res_comp = str(comp_of[i]).upper()
                rest = _ideal_bond_length_residue(
                    res_comp, elements[i], elements[j],
                    atom_names[i], atom_names[j])
            if band is None:
                band = ideal_bond_band(elements[i], elements[j])
            index.append([i, j])
            upper.append(rest + band)
            lower.append(max(rest - band, 0.5))
            is_bond.append(1)
            is_angle.append(0)
            if not constrained_by_features(i, j):
                projected_rows.append(len(index) - 1)

        AMIDE = 1.33

        for rid, comp, atoms in residues:
            graph = _STD_AA_BONDS.get(comp)
            if graph is not None:
                for a, b in graph:
                    if a in atoms and b in atoms:
                        bond(atoms[a], atoms[b], band=_BOND_BAND)
            else:
                entry = component(comp)
                if entry is None:
                    raise ValueError(f"Missing CCD bond graph for {comp}")
                for a, b in entry.bonds:
                    if a not in atoms or b not in atoms:
                        continue
                    i, j = atoms[a], atoms[b]
                    ref = info.get("ref_pos", coords)
                    distance = float(np.linalg.norm(ref[i] - ref[j]))
                    if not np.isfinite(distance) or distance < 0.5:
                        raise ValueError(f"Invalid reference bond {comp}.{a}-{b}")
                    bond(i, j, rest=distance)
            if graph is not None:
                for a, b in (('N', 'CA'), ('CA', 'C'), ('C', 'O'), ('C', 'OXT')):
                    if a in atoms and b in atoms:
                        bond(atoms[a], atoms[b], band=_BOND_BAND)
        for pos in range(len(residues) - 1):
            c_atom = residues[pos][2].get('C')
            n_atom = residues[pos + 1][2].get('N')
            if c_atom is not None and n_atom is not None:
                bond(c_atom, n_atom, rest=AMIDE, band=_BOND_BAND)
        if cyclic_chains and len(residues) >= 3:
            c_last = residues[-1][2].get('C')
            n_first = residues[0][2].get('N')
            if c_last is not None and n_first is not None:
                bond(c_last, n_first, rest=AMIDE, band=_BOND_BAND)
        sg_atoms = [(rid, atoms['SG']) for rid, comp, atoms in residues
                    if comp == 'CYS' and 'SG' in atoms] if detect_disulfides else []
        for x in range(len(sg_atoms)):
            for y in range(x + 1, len(sg_atoms)):
                i, j = sg_atoms[x][1], sg_atoms[y][1]
                if float(np.linalg.norm(coords[i] - coords[j])) <= 2.15:
                    bond(i, j)

        neighbours: dict[int, set[int]] = {}
        for a, b in chain_bonds:
            neighbours.setdefault(a, set()).add(b)
            neighbours.setdefault(b, set()).add(a)
        seen: set[tuple[int, int]] = set(chain_bonds)
        for shared, partners in neighbours.items():
            for i, j in combinations(sorted(partners), 2):
                key = (i, j) if i < j else (j, i)
                if key in seen:
                    continue
                seen.add(key)
                rest, band = _enclosed_distance(info, i, shared, j)
                index.append([key[0], key[1]])
                upper.append(rest + band)
                lower.append(max(rest - band, 0.5))
                is_bond.append(0)
                is_angle.append(1)
                if not constrained_by_features(i, j):
                    projected_rows.append(len(index) - 1)

    if not index:
        return None
    return {
        "pairwise_distance_index": np.asarray(index, dtype=np.int64).T,
        "pairwise_distance_upper_bound": np.asarray(upper, dtype=np.float32),
        "pairwise_distance_lower_bound": np.asarray(lower, dtype=np.float32),
        "pairwise_distance_is_bond": np.asarray(is_bond, dtype=np.float32),
        "pairwise_distance_is_angle": np.asarray(is_angle, dtype=np.float32),
        "projected_rows": np.unique(np.asarray(projected_rows, dtype=np.int64)),
    }


_PAIRWISE_KEYS = ("pairwise_distance_upper_bound", "pairwise_distance_lower_bound",
                  "pairwise_distance_is_bond", "pairwise_distance_is_angle")
_ONE_FOUR_FLOOR = 2.4


def compute_steric_constraints(
    constraints: dict[str, np.ndarray] | None,
    info: dict[str, Any],
    atoms: list[int] | np.ndarray,
) -> dict[str, np.ndarray] | None:
    """Lower-bound distances of the heavy atoms in ``atoms`` that neither a bond nor an angle relates."""
    bonds = [] if constraints is None else np.asarray(constraints["pairwise_distance_index"]).T[
        np.asarray(constraints["pairwise_distance_is_bond"]) > 0]
    neighbours: dict[int, set[int]] = {}
    for first, second in bonds:
        neighbours.setdefault(int(first), set()).add(int(second))
        neighbours.setdefault(int(second), set()).add(int(first))
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    selected = [int(row) for row in atoms if elements[row] != "H"]
    related: dict[int, set[int]] = {}
    one_four: dict[int, set[int]] = {}
    for atom in selected:
        seen, frontier = {atom}, {atom}
        for _ in range(2):
            frontier = set().union(*(neighbours.get(other, set()) for other in frontier)) - seen
            seen |= frontier
        related[atom] = seen
        one_four[atom] = set().union(*(neighbours.get(other, set()) for other in frontier)) - seen
    pairs = [[first, second] for position, first in enumerate(selected)
             for second in selected[position + 1:] if second not in related[first]]
    if not pairs:
        return None
    radii = vdw_radii(elements)
    lower = [radii[first] + radii[second] - CLASH_OVERLAP if second not in one_four[first] else _ONE_FOUR_FLOOR
             for first, second in pairs]
    return {
        "pairwise_distance_index": np.asarray(pairs, dtype=np.int64).T,
        "pairwise_distance_upper_bound": np.full(len(pairs), 1e3, dtype=np.float32),
        "pairwise_distance_lower_bound": np.asarray(lower, dtype=np.float32),
        "pairwise_distance_is_bond": np.zeros(len(pairs), dtype=np.float32),
        "pairwise_distance_is_angle": np.zeros(len(pairs), dtype=np.float32),
    }


def projected_pairs(constraints: dict[str, np.ndarray] | None) -> list[list[int]]:
    """Atom row pairs of the projected channel."""
    if constraints is None or "projected_rows" not in constraints:
        return []
    index = np.asarray(constraints["pairwise_distance_index"])
    return index[:, np.asarray(constraints["projected_rows"], dtype=np.int64)].T.tolist()


def restrict_to_projected(constraints: dict[str, np.ndarray] | None) -> int:
    """Keep the projected rows and every steric floor of a TFG channel; returns the number of projected rows."""
    if constraints is None or "projected_rows" not in constraints:
        return 0
    rows = constraints.pop("projected_rows")
    chemistry = constraints["pairwise_distance_is_bond"] + constraints["pairwise_distance_is_angle"]
    keep = chemistry == 0
    keep[rows] = True
    constraints["pairwise_distance_index"] = constraints["pairwise_distance_index"][:, keep]
    for key in _PAIRWISE_KEYS:
        constraints[key] = constraints[key][keep]
    return int(len(rows))


def add_declared_bonds(
    constraints: dict[str, np.ndarray] | None,
    info: dict[str, Any],
    bonds: list[tuple[int, int, float]],
) -> dict[str, np.ndarray] | None:
    """Add declared covalent bonds to a TFG constraint set."""
    if not bonds:
        return constraints
    base = constraints or {}
    columns = {
        key: ([] if key not in base else np.asarray(base[key]).tolist())
        for key in _PAIRWISE_KEYS
    }
    index = [] if "pairwise_distance_index" not in base else np.asarray(
        base["pairwise_distance_index"]).T.tolist()
    projected = set(
        np.asarray(base["projected_rows"], dtype=np.int64).tolist()) if "projected_rows" in base else set()
    rows = {(min(a, b), max(a, b)): position for position, (a, b) in enumerate(index)}

    def add(first: int, second: int, rest: float, band: float, bond: bool) -> None:
        key = (min(first, second), max(first, second))
        row = rows.get(key)
        rank = 1 + int(bond)
        if row is None:
            row = rows[key] = len(index)
            index.append(key)
            for column in _PAIRWISE_KEYS:
                columns[column].append(0)
        elif rank <= 2 * int(columns["pairwise_distance_is_bond"][row]) + int(
                columns["pairwise_distance_is_angle"][row]):
            projected.add(row)
            return
        values = (rest + band, max(rest - band, 0.5), int(bond), int(not bond))
        for column, value in zip(_PAIRWISE_KEYS, values):
            columns[column][row] = value
        projected.add(row)

    neighbours: dict[int, set[int]] = {}
    for position, (a, b) in enumerate(index):
        if columns["pairwise_distance_is_bond"][position]:
            neighbours.setdefault(a, set()).add(b)
            neighbours.setdefault(b, set()).add(a)
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    touched: set[int] = set()
    for first, second, rest in bonds:
        add(first, second, rest, ideal_bond_band(elements[first], elements[second]), True)
        neighbours.setdefault(first, set()).add(second)
        neighbours.setdefault(second, set()).add(first)
        touched.update((first, second))
    for centre in sorted(touched):
        for first, second in combinations(sorted(neighbours[centre]), 2):
            add(first, second, *_enclosed_distance(info, first, centre, second), False)

    asym = np.asarray(info["asym"])
    res_id = np.asarray(info["res_id"])
    atom_residue = {row: (int(asym[row]), int(res_id[row])) for row in range(len(asym))}
    bonded = set(neighbours)
    for residue in {atom_residue[row] for row in touched}:
        inside = [
            position for position, (a, b) in enumerate(index)
            if atom_residue[a] == residue and atom_residue[b] == residue]
        atoms = {atom for position in inside for atom in index[position]}
        if atoms and atoms <= bonded:
            projected.update(inside)

    merged = {key: np.asarray(value, dtype=np.float32) for key, value in columns.items()}
    merged["pairwise_distance_index"] = np.asarray(index, dtype=np.int64).T
    merged["projected_rows"] = np.asarray(sorted(projected), dtype=np.int64)
    return merged


def resolve_entity_atom_rows(
    info: dict[str, Any],
    entity_no: int,
    position: int,
    atom_names: list[str],
) -> list[int]:
    """Assembled atom rows for (entity ordinal position, atom names)."""
    rows = list(info["entity_rows"][entity_no])
    res_id = np.asarray(info["res_id"])
    atom_names_all = np.asarray(info["atom_names"]).astype(str)
    out = []
    for r in rows:
        if int(res_id[r]) == int(position):
            name = str(atom_names_all[r]).lstrip("0123456789")
            if name in atom_names or str(atom_names_all[r]) in atom_names:
                out.append(int(r))
    return out


def compute_vdw_shell_constraints(
    info: dict[str, Any],
    binder_rows: list[int] | np.ndarray,
    interchain_bond_pairs: list[tuple[int, int]] | None = None,
) -> dict[str, np.ndarray] | None:
    """Inter-chain VDW shell: every binder heavy atom keeps a clash-free distance to every receptor heavy atom."""
    asym = np.asarray(info["asym"])
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    atom_names = np.asarray(info["atom_names"]).astype(str)
    stripped = np.char.lstrip(atom_names, "0123456789")
    is_h = np.char.startswith(stripped, "H") | np.char.startswith(stripped, "D") \
        | (elements == "H")
    asym_to_letter: dict[int, str] = {}
    for v in asym:
        v = int(v)
        if v not in asym_to_letter:
            asym_to_letter[v] = chr(ord("A") + len(asym_to_letter))
    rec_asym = {int(a) for a in np.unique(asym)} - {
        int(asym[r]) for r in binder_rows
    }
    rec_rows = np.array([
        i for i in range(len(asym))
        if int(asym[i]) in rec_asym and not is_h[i]
    ], dtype=np.int64)
    bnd_rows = np.array([int(r) for r in binder_rows if not is_h[r]], dtype=np.int64)
    if not len(rec_rows) or not len(bnd_rows):
        return None
    pair_index = np.stack([
        np.repeat(bnd_rows, len(rec_rows)),
        np.tile(rec_rows, len(bnd_rows)),
    ], axis=0)
    if interchain_bond_pairs:
        bonded = set()
        for a, b in interchain_bond_pairs:
            bonded.add((int(a), int(b)))
            bonded.add((int(b), int(a)))
        keep = np.array([
            (int(pair_index[0, c]), int(pair_index[1, c])) not in bonded
            for c in range(pair_index.shape[1])
        ])
        pair_index = pair_index[:, keep]
    n = pair_index.shape[1]
    radii = vdw_radii(elements)
    return {
        "pairwise_distance_index": pair_index,
        "pairwise_distance_upper_bound": np.full(n, 1e3, dtype=np.float32),
        "pairwise_distance_lower_bound": (radii[pair_index[0]] + radii[pair_index[1]] - CLASH_OVERLAP).astype(np.float32),
        "pairwise_distance_is_bond": np.zeros(n, dtype=np.int64),
        "pairwise_distance_is_angle": np.zeros(n, dtype=np.int64),
    }


def compute_stereo_peptide_bonds(
    info: dict[str, Any],
    mask: np.ndarray,
    free_entities: set[int] | None = None,
    cyclic: bool = False,
) -> dict[str, np.ndarray] | None:
    """Trans amide planes of the free chains, the head-to-tail bond included when ``cyclic``."""
    asym = np.asarray(info["asym"])
    res_id = np.asarray(info["res_id"])
    atom_names = [str(a) for a in np.asarray(info["atom_names"]).astype(str)]
    comp_ids = [str(c) for c in np.asarray(info["comp_ids"]).astype(str)]
    asym_to_entity = info["asym_to_entity"]

    rows: dict[tuple[int, int, str], int] = {}
    for i in range(len(asym)):
        if mask[i] <= 0:
            continue
        if free_entities is not None and asym_to_entity[int(asym[i])] not in free_entities:
            continue
        rows.setdefault((int(asym[i]), int(res_id[i]), atom_names[i]), i)

    def trans_amide(donor: dict[str, int], acceptor: dict[str, int]) -> list[int] | None:
        """CA-C-N-CA rows of the bond from ``donor`` to ``acceptor``, None before a proline."""
        if not {"CA", "C"} <= donor.keys() or not {"N", "CA"} <= acceptor.keys():
            return None
        if comp_ids[acceptor["N"]].upper() == "PRO":
            return None
        return [donor["CA"], donor["C"], acceptor["N"], acceptor["CA"]]

    quads: list[list[int]] = []
    by_chain: dict[int, dict[int, dict[str, int]]] = {}
    for (a, r, name), row in rows.items():
        by_chain.setdefault(a, {}).setdefault(r, {})[name] = row
    for ch_res in by_chain.values():
        ordered = sorted(ch_res)
        for r in ordered:
            quad = trans_amide(ch_res[r], ch_res.get(r + 1, {}))
            if quad is not None:
                quads.append(quad)
        if cyclic and len(ordered) >= 3:
            quad = trans_amide(ch_res[ordered[-1]], ch_res[ordered[0]])
            if quad is not None:
                quads.append(quad)
    if not quads:
        return None
    return {
        "stereo_bond_index": np.asarray(quads, dtype=np.int64).T,
        "stereo_bond_orientation": np.ones(len(quads), dtype=np.float32),
    }


def _coplanar(mol) -> list[list[str]]:
    """Atom name quadruples of a reference molecule that stay in one plane."""
    if mol is None:
        return []
    from rdkit import Chem

    Chem.GetSymmSSSR(mol)
    names = {index: name for name, index in mol.atom_map.items()}
    heavy = [atom for atom in mol.GetAtoms() if atom.GetSymbol() != "H"]
    sp2 = {atom.GetIdx() for atom in heavy if atom.GetHybridization() == Chem.HybridizationType.SP2}
    quads: list[list[str]] = []
    for ring in mol.GetRingInfo().AtomRings():
        if 3 < len(ring) < 7 and set(ring) <= sp2:
            size = len(ring)
            quads += [[names[ring[(start + k) % size]] for k in range(4)] for start in range(size)]
    for atom in heavy:
        if atom.GetIdx() in sp2:
            neighbours = sorted(other.GetIdx() for other in atom.GetNeighbors() if other.GetSymbol() != "H")
            if len(neighbours) == 3:
                quads.append([names[neighbours[0]], names[neighbours[1]], names[atom.GetIdx()], names[neighbours[2]]])
    return quads


def compute_planar_dihedrals(
    info: dict[str, Any],
    free_entities: set[int] | None = None,
) -> dict[str, np.ndarray] | None:
    """Coplanar quadruples of the free residues: conjugated rings and sp2 centres."""
    from core import ccd

    asym = np.asarray(info["asym"])
    res_id = np.asarray(info["res_id"])
    comp_ids = np.asarray(info["comp_ids"])
    atom_names = np.asarray(info["atom_names"]).astype(str)
    asym_to_entity = info["asym_to_entity"]

    residues: dict[tuple[int, int], dict[str, int]] = {}
    for row in range(len(asym)):
        if free_entities is not None and asym_to_entity[int(asym[row])] not in free_entities:
            continue
        residues.setdefault((int(asym[row]), int(res_id[row])), {})[atom_names[row]] = row

    templates = ccd.ccd_templates()
    quadruples: dict[str, list[list[str]]] = {}
    rows: list[list[int]] = []
    for atoms in residues.values():
        comp = str(comp_ids[next(iter(atoms.values()))]).upper()
        if comp not in quadruples:
            quadruples[comp] = _coplanar(templates.get(comp))
        for names in quadruples[comp]:
            if all(name in atoms for name in names):
                rows.append([atoms[name] for name in names])
    if not rows:
        return None
    return {"planar_dihedral_index": np.asarray(rows, dtype=np.int64).T}
