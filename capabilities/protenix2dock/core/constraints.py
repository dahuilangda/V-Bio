"""TFG constraint builders for protenix2dock.

Computes covalent bond/angle distance constraints, steric-shell pairs and
VDW shell constraints — all in the official TFG PairwiseDistancePotential
array format.
"""
from __future__ import annotations

import math
from itertools import combinations
from typing import Any

import numpy as np

import logging

log = logging.getLogger("protenix2dock.core.constraints")

from core.geometry_tables import (
    STD_AA_BONDS,
    ideal_bond_length_residue,
    ideal_bond_angle,
)


_STD_AA_BONDS = STD_AA_BONDS
_ideal_bond_length_residue = ideal_bond_length_residue
_ideal_bond_angle = ideal_bond_angle
_BOND_BAND = 0.04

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
    theta = _ideal_bond_angle(first_name, centre_name, second_name, str(comp_ids[centre]))
    rest = math.sqrt(max(
        first_length * first_length + second_length * second_length
        - 2 * first_length * second_length * math.cos(math.radians(theta)), 0.25))
    backbone = {first_name, centre_name, second_name} & {'N', 'CA', 'C', 'O'}
    return rest, 0.12 if backbone else 0.20




def compute_free_chain_tfg_constraints(
    info: dict[str, Any],
    coords: np.ndarray,
    mask: np.ndarray,
    free_entities: set[int] | None = None,
    bond_band: float = 0.15,
    cyclic_chains: bool = False,
) -> dict[str, np.ndarray] | None:
    """Bond and angle constraints for the free chains in official TFG format.

    Follows extract_pairwise_distance_bounds_from_mol semantics
    (protenix/data/core/geometry_featurizer.py): bonds from the residue
    chemical graph with ideal element-pair lengths, angles from bond
    triples (pairs sharing a bonded centre). The output feeds the TFG
    PairwiseDistancePotential, which projects x0 with the official
    angles-then-bonds ordering and a minimum-norm solve.

    Standard residues use _STD_AA_BONDS (chemistry, independent of input
    deformation); non-standard components use distance detection on the
    assembled coordinates (CCD conformer geometry is intact). The peptide
    C(i)-N(i+1) link and the terminal C-OXT bond always apply; with
    cyclic_chains=True the head-tail C(last)-N(first) amide bond is added
    as a TRUE bond (is_bond=1) with automatic flanking angles — the
    boltz2 `protein.cyclic` analogue for the protenix path.

    Returns the pairwise_distance_* arrays or None.
    """
    asym = info["asym"]
    res_id = info["res_id"]
    comp_of = np.asarray(info["comp_ids"])
    atom_names = [str(a) for a in np.asarray(info["atom_names"]).astype(str)]
    elements = np.char.upper(np.asarray(info["elements"]).astype(str))
    asym_to_entity = info["asym_to_entity"]

    aromatic_residues = {"PHE", "TYR", "TRP", "HIS"}

    def _is_aro_side(i: int) -> bool:
        if str(comp_of[i]).upper() not in aromatic_residues:
            return False
        return atom_names[i].lstrip("0123456789") not in (
            "N", "CA", "C", "O", "OXT")

    groups: dict[tuple[int, int], list[int]] = {}
    order: dict[int, list[int]] = {}
    for i in range(len(asym)):
        if mask[i] <= 0 or _is_aro_side(i):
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

        def bond(i: int, j: int, rest: float | None = None, band: float = bond_band) -> None:
            key = (min(i, j), max(i, j))
            if key in chain_bonds:
                return
            chain_bonds.add(key)
            if rest is None:
                res_comp = str(comp_of[i]).upper()
                rest = _ideal_bond_length_residue(
                    res_comp, elements[i], elements[j],
                    atom_names[i], atom_names[j])
            index.append([i, j])
            upper.append(rest + band)
            lower.append(max(rest - band, 0.5))
            is_bond.append(1)
            is_angle.append(0)
            if not constrained_by_features(i, j):
                projected_rows.append(len(index) - 1)

        # peptide amide bond length (Engh & Huber): NOT the generic C-N
        # single bond 1.47 — using 1.47 for backbone links leaves the
        # projection band [1.32,1.62] which the denoiser fills to 1.5-1.6
        AMIDE = 1.33

        for rid, comp, atoms in residues:
            graph = _STD_AA_BONDS.get(comp)
            if graph is not None:
                for a, b in graph:
                    if a in atoms and b in atoms:
                        bond(atoms[a], atoms[b], band=_BOND_BAND)
            else:
                names = sorted(atoms)
                for x in range(len(names)):
                    for y in range(x + 1, len(names)):
                        i, j = atoms[names[x]], atoms[names[y]]
                        d = float(np.linalg.norm(coords[i] - coords[j]))
                        has_S = 'S' in (elements[i], elements[j])
                        has_SE = 'SE' in (elements[i], elements[j])
                        cutoff = 2.2 if (has_S or has_SE) else 1.95
                        if d <= cutoff:
                            # CCD-conformer distance IS the ideal rest —
                            # using a generic element-pair default here
                            # crushes Se bonds (1.96 to 1.50) and stretches
                            # NCAA carbonyls (1.21 to 1.43)
                            bond(i, j, rest=float(np.clip(d, 0.8, 2.4)))
            if graph is not None:
                # alpha-amino acid backbone: graph confirms this is standard
                for a, b in (('N', 'CA'), ('CA', 'C'), ('C', 'O'), ('C', 'OXT')):
                    if a in atoms and b in atoms:
                        bond(atoms[a], atoms[b], band=_BOND_BAND)
            # beta-amino acids (BALA) and other non-standard topologies:
            # the fallback distance detection above already found the real
            # bonds — a by-name CA-C here would crush a 2.48 A true
            # separation into a 1.52 A constraint
        for pos in range(len(residues) - 1):
            c_atom = residues[pos][2].get('C')
            n_atom = residues[pos + 1][2].get('N')
            if c_atom is not None and n_atom is not None:
                bond(c_atom, n_atom, rest=AMIDE, band=_BOND_BAND)
        if cyclic_chains and len(residues) >= 3:
            c_last = residues[-1][2].get('C')
            n_first = residues[0][2].get('N')
            if c_last is not None and n_first is not None:
                # true amide bond with the peptide rest length; flanking
                # angles auto-generate from the neighbours pass below
                bond(c_last, n_first, rest=AMIDE, band=_BOND_BAND)
        # disulfide: CYS SG-SG within bonding distance is chemistry
        sg_atoms = [(rid, atoms['SG']) for rid, comp, atoms in residues
                    if comp == 'CYS' and 'SG' in atoms]
        for x in range(len(sg_atoms)):
            for y in range(x + 1, len(sg_atoms)):
                i, j = sg_atoms[x][1], sg_atoms[y][1]
                if float(np.linalg.norm(coords[i] - coords[j])) <= 2.15:
                    bond(i, j)

        # angle pairs: two bonds sharing a centre, official
        # build_angle_triples_from_bonds semantics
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

    for asym_v, rids in order.items():
        chain_atoms = [i for i in range(len(asym))
                       if int(asym[i]) == asym_v and elements[i] != 'H']
        res_of = {i: int(res_id[i]) for i in range(len(asym)) if int(asym[i]) == asym_v}
        covered = {(min(pair[0], pair[1]), max(pair[0], pair[1])) for pair in index}
        for x, i in enumerate(chain_atoms):
            for j in chain_atoms[x + 1:]:
                if res_of[i] == res_of[j]:
                    continue
                if (min(i, j), max(i, j)) in covered:
                    continue
                index.append([i, j])
                upper.append(1e3)
                lower.append(3.0)
                is_bond.append(0)
                is_angle.append(0)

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


def projected_pairs(constraints: dict[str, np.ndarray] | None) -> list[list[int]]:
    """Atom row pairs of the projected channel."""
    if constraints is None or "projected_rows" not in constraints:
        return []
    index = np.asarray(constraints["pairwise_distance_index"])
    return index[:, np.asarray(constraints["projected_rows"], dtype=np.int64)].T.tolist()


def restrict_to_projected(constraints: dict[str, np.ndarray] | None) -> int:
    """Keep the projected rows and every steric floor of a TFG channel; returns
    the number of projected rows.

    The blind peptide route projects the standard residues, the peptide links
    and the declared chemistry of the free chain. A non-standard residue is
    constrained as a whole by the featurizer and is not projected a second
    time: two target sets for one pair tear the residue apart. Steric floors
    stay because the engine reads its deep-burial guard from them.
    """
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
    bond_band: float = 0.15,
) -> dict[str, np.ndarray] | None:
    """Add declared covalent bonds to a TFG constraint set.

    ``bonds`` holds (atom row, atom row, rest length) for each bond. A bond,
    the angles it encloses and every constraint inside a fully bonded residue
    it touches join ``projected_rows``; a bond replaces the steric floor of
    its own pair.
    """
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
        if row is None or (bond and not columns["pairwise_distance_is_bond"][row]):
            values = (rest + band, max(rest - band, 0.5), int(bond), int(not bond))
            if row is None:
                row = rows[key] = len(index)
                index.append(key)
                for column, value in zip(_PAIRWISE_KEYS, values):
                    columns[column].append(value)
            else:
                for column, value in zip(_PAIRWISE_KEYS, values):
                    columns[column][row] = value
        projected.add(row)

    neighbours: dict[int, set[int]] = {}
    for position, (a, b) in enumerate(index):
        if columns["pairwise_distance_is_bond"][position]:
            neighbours.setdefault(a, set()).add(b)
            neighbours.setdefault(b, set()).add(a)
    touched: set[int] = set()
    for first, second, rest in bonds:
        add(first, second, rest, bond_band, True)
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
    floor: float = 3.1,
    interchain_bond_pairs: list[tuple[int, int]] | None = None,
) -> dict[str, np.ndarray] | None:
    """Inter-chain VDW shell: every binder heavy atom keeps a lower-bound
    distance to every receptor heavy atom near the binding site.

    The shell feeds the ENERGY channel (flat-bottom penalty, k=1) and the
    FK resampling energy; the projection channel consumes these pairs only
    through the deep-burial guard (PairwiseDistancePotential projects
    clash pairs below PROTENIX_CLASH_PROJECT_FLOOR, 2.6 A -- catastrophic
    interpenetration only; the 2.6-3.4 A packing band belongs to the
    denoiser's interface prior, which the crystal bound-peptide envelope
    shows is physical down to 2.52 A contacts).

    Receptor set: every receptor heavy atom. upper=1e3 (inactive),
    is_bond=0, is_angle=0 — pure clash floor semantics; pairs covalently
    bonded across chains are excluded via ``interchain_bond_pairs``."""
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
    # the assembled table's first entity is the receptor (staging contract)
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
    # atoms-first pairs ([2, N]) — the convention of the free-chain
    # constraints this merges with
    pair_index = np.stack([
        np.repeat(bnd_rows, len(rec_rows)),
        np.tile(rec_rows, len(bnd_rows)),
    ], axis=0)
    # pairs covalently bonded ACROSS chains must not be clash-constrained:
    # the shell would fight the bond (VinaStericPotential excludes the same
    # set); relevant whenever a linker/bicyclic chain bonds binder to receptor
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
    return {
        "pairwise_distance_index": pair_index,
        "pairwise_distance_upper_bound": np.full(n, 1e3, dtype=np.float32),
        "pairwise_distance_lower_bound": np.full(n, float(floor), dtype=np.float32),
        "pairwise_distance_is_bond": np.zeros(n, dtype=np.int64),
        "pairwise_distance_is_angle": np.zeros(n, dtype=np.int64),
    }



def compute_stereo_peptide_bonds(
    info: dict[str, Any],
    mask: np.ndarray,
    free_entities: set[int] | None = None,
) -> dict[str, np.ndarray] | None:
    """Peptide-bond omega stereo constraints for the free chain(s).

    Each non-X-Pro peptide bond contributes the torsion quadruple
    (CA_i, C_i, N_i+1, CA_i+1) with trans orientation: the amide plane is
    a partial double bond and |omega| must stay near 180 deg. X-Pro bonds
    stay free -- cis-Pro (~5% of natural X-Pro) is a legitimate design
    motif and a hard trans band would forbid it.

    Distance-band proxies cannot see the twist: a 120-160 deg omega keeps
    both CA-CA and O-CA inside any sane band; only the true dihedral
    constraint does (StereoBondPotential, trans within 20 deg).
    """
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

    quads: list[list[int]] = []
    orients: list[float] = []
    by_chain: dict[int, dict[int, dict[str, int]]] = {}
    for (a, r, name), row in rows.items():
        by_chain.setdefault(a, {}).setdefault(r, {})[name] = row
    for ch_res in by_chain.values():
        for r in sorted(ch_res):
            atoms = ch_res[r]
            nxt = ch_res.get(r + 1)
            if nxt is None:
                continue
            if not {"CA", "C"} <= atoms.keys() or not {"N", "CA"} <= nxt.keys():
                continue
            if comp_ids[nxt["N"]].upper() == "PRO":
                continue  # X-Pro may be cis (~5% in nature); stay free
            quads.append([atoms["CA"], atoms["C"], nxt["N"], nxt["CA"]])
            orients.append(1.0)
    if not quads:
        return None
    return {
        "stereo_bond_index": np.asarray(quads, dtype=np.int64).T,
        "stereo_bond_orientation": np.asarray(orients, dtype=np.float32),
    }
