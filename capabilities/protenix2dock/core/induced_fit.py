from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from core.ccd import component
from core.geometry_tables import STD_AA_BONDS

_GEOMETRY_TOLERANCE = 0.01
_PAIR_CHUNK_SIZE = 65_536


def _residues(info, rows):
    groups = {}
    for i in rows:
        key = int(info["asym"][i]), int(info["res_id"][i])
        groups.setdefault(key, {})[str(info["atom_names"][i])] = int(i)
    for atoms in groups.values():
        yield str(info["comp_ids"][next(iter(atoms.values()))]), atoms


def _volume(coords, rows):
    points = coords[rows]
    return float(np.linalg.det(points[:3] - points[3]))


def peptide_stereo(info, peptide_rows):
    reference = info["ref_pos"]
    invert = np.zeros(len(reference), dtype=bool)
    centers, orientations = [], []
    for code, atoms in _residues(info, peptide_rows):
        if code == "GLY":
            continue
        if not {"N", "CA", "C", "CB"} <= atoms.keys():
            raise ValueError(f"Cannot determine alpha chirality for {code}")
        alpha = [atoms[k] for k in ("N", "C", "CB", "CA")]
        volume = _volume(reference, alpha)
        if not np.isfinite(volume) or abs(volume) < 0.5:
            raise ValueError(f"Degenerate alpha reference for {code}")
        invert[list(atoms.values())] = volume > 0
        centers.append(alpha)
        orientations.append(1.0)
        if code in {"ILE", "THR"}:
            branch = "CG1" if code == "ILE" else "OG1"
            beta = [atoms[k] for k in ("CA", branch, "CG2", "CB")]
            beta_volume = _volume(reference, beta)
            if not np.isfinite(beta_volume) or abs(beta_volume) < 0.5:
                raise ValueError(f"Degenerate beta reference for {code}")
            centers.append(beta)
            orientations.append(np.sign(beta_volume * volume))
    return {
        "peptide_rows": np.asarray(peptide_rows, dtype=np.int64),
        "invert_reference": invert,
        "d_chiral_index": np.asarray(centers, dtype=np.int64).reshape(-1, 4).T,
        "d_chiral_orientation": np.asarray(orientations, dtype=np.float32),
    }


def _sidechain_torsions(code, atoms):
    entry = component(code)
    if entry is None:
        return
    children = {}
    for parent, child in STD_AA_BONDS[code]:
        if parent in atoms and child in atoms:
            children.setdefault(parent, []).append(child)
    parent, first, second = "N", "CA", "CB"
    while children.get(second) and (
        (first, second) in entry.rotatable_bonds or (second, first) in entry.rotatable_bonds
    ):
        branch = children[second][0]
        pending = children[second].copy()
        distal = set()
        while pending:
            name = pending.pop()
            if name not in distal:
                distal.add(name)
                pending.extend(children.get(name, []))
        yield [atoms[name] for name in (parent, first, second, branch)], sorted(atoms[k] for k in distal)
        parent, first, second = first, second, branch


def receptor_torsions(info: dict[str, Any], coords, receptor_mask):
    residues = list(_residues(info, np.flatnonzero(receptor_mask)))
    sulfurs = [atoms["SG"] for code, atoms in residues if code == "CYS" and "SG" in atoms]
    locked = set()
    for i, row in enumerate(sulfurs):
        for other in sulfurs[:i]:
            if np.linalg.norm(coords[row] - coords[other]) <= 2.15:
                locked.update((row, other))
    levels = {}
    for code, atoms in residues:
        if code not in STD_AA_BONDS or code == "PRO" or atoms.get("SG") in locked:
            continue
        if not {"N", "CA", "CB"} <= atoms.keys():
            continue
        for depth, (quad, distal) in enumerate(_sidechain_torsions(code, atoms)):
            angles, moving = levels.setdefault(depth, ([], []))
            moving.extend((row, len(angles)) for row in distal)
            angles.append([*quad, atoms["CB"]])
    channels = {}
    for depth, (angles, moving) in levels.items():
        channels[f"chi_atoms_{depth}"] = np.asarray(angles, dtype=np.int64).T
        channels[f"chi_branch_{depth}"] = np.asarray(moving, dtype=np.int64).T
    return channels


def receptor_template(info, coords, receptor_mask, *, d_target):
    from protenix.data.constants import ATOM14, STD_RESIDUES_WITH_GAP

    tokens = info["atom_to_token_idx"]
    size = int(tokens.max()) + 1
    types = np.full((1, size), STD_RESIDUES_WITH_GAP["-"], dtype=np.int64)
    positions = np.zeros((1, size, 24, 3), dtype=np.float32)
    mask = np.zeros((1, size, 24), dtype=np.float32)
    expected_sign = -1 if d_target else 1
    for code, atoms in _residues(info, np.flatnonzero(receptor_mask)):
        if code not in STD_AA_BONDS:
            continue
        frame = ["C", "CA", "N"] if code == "GLY" else ["C", "CA", "N", "CB"]
        if not all(name in atoms for name in frame):
            raise ValueError(f"Incomplete receptor frame for {code}")
        rows = [atoms[name] for name in frame]
        token = tokens[rows[0]]
        if np.any(tokens[rows] != token):
            raise ValueError(f"Split receptor token for {code}")
        if code != "GLY":
            volume = _volume(coords, [atoms[k] for k in ("N", "C", "CB", "CA")])
            if not np.isfinite(volume) or expected_sign * volume <= 0.5:
                raise ValueError(f"Unexpected receptor chirality at {code} token {token + 1}")
        if d_target and code in {"ILE", "THR"}:
            branch = "CG1" if code == "ILE" else "OG1"
            if branch not in atoms or "CG2" not in atoms:
                raise ValueError(f"Incomplete receptor side chain for {code} token {token + 1}")
            beta = _volume(coords, [atoms[k] for k in ("CA", branch, "CG2", "CB")])
            if not np.isfinite(beta) or beta >= -0.5:
                raise ValueError(f"Unexpected receptor beta chirality at {code} token {token + 1}")
        types[0, token] = STD_RESIDUES_WITH_GAP[code]
        slots = [ATOM14[code].index(name) for name in frame]
        positions[0, token, slots] = coords[rows]
        mask[0, token, slots] = 1
    if not mask.any():
        raise ValueError("No receptor template frames")
    template = {"template_aatype": types, "template_atom_positions": positions, "template_atom_mask": mask}
    if d_target:
        template["receptor_tokens"] = np.unique(tokens[np.flatnonzero(receptor_mask)])
    return template


def _distance_violation(coords, bounds, pinned):
    first, second = bounds["pairwise_distance_index"]
    lower = bounds["pairwise_distance_lower_bound"]
    upper = bounds["pairwise_distance_upper_bound"]
    for start in range(0, len(first), _PAIR_CHUNK_SIZE):
        block = slice(start, start + _PAIR_CHUNK_SIZE)
        delta = coords[first[block]] - coords[second[block]]
        distance = np.linalg.norm(delta, axis=-1)
        outside = (distance < lower[block] - _GEOMETRY_TOLERANCE) | (
            distance > upper[block] + _GEOMETRY_TOLERANCE
        )
        if not outside.any():
            continue
        i = start + int(outside.argmax())
        if bounds["pairwise_distance_is_bond"][i]:
            return "bond_length"
        if bounds["pairwise_distance_is_angle"][i]:
            return "bond_angle"
        if pinned[first[i]] != pinned[second[i]]:
            return "interface_clash"
        return "internal_clash"
    return None


def check_docked_geometry(path, state, *, induced_fit):
    import gemmi
    from scipy.spatial import cKDTree

    info = state["info"]
    structure = gemmi.read_structure(str(path))
    atoms = [atom for chain in structure[0] for residue in chain for atom in residue]
    if not np.array_equal([a.name for a in atoms], info["atom_names"]):
        raise ValueError("Docked structure and input atom tables differ")
    coords = np.asarray([a.pos.tolist() for a in atoms])
    if not np.isfinite(coords).all():
        return "nonfinite_coordinates"
    rows = info["entity_rows"][state["peptide_entity"]]
    stereo = peptide_stereo(info, rows)
    centers = stereo["d_chiral_index"].T
    signs = stereo["d_chiral_orientation"] * (-1 if induced_fit else 1)
    if any(_volume(coords, q) * sign <= 0.5 for q, sign in zip(centers, signs)):
        return "peptide_chirality"
    receptor = np.flatnonzero(state["receptor_mask"])
    pinned = receptor
    if induced_fit:
        fixed = np.isin(info["atom_names"][receptor], ["N", "CA", "C", "O", "CB"])
        pinned = receptor[fixed]
        pairs = cKDTree(coords[receptor]).query_pairs(2.0, output_type="ndarray")
        a, b = receptor[pairs.T]
        separated = (info["asym"][a] != info["asym"][b]) | (np.abs(info["res_id"][a] - info["res_id"][b]) > 1)
        initial = state["coords"]
        if np.any(separated & (np.linalg.norm(initial[a] - initial[b], axis=-1) >= 2.0)):
            return "receptor_clash"
    delta = coords[pinned] - state["coords"][pinned]
    if induced_fit:
        delta -= delta.mean(axis=0)
    if np.max(np.linalg.norm(delta, axis=-1)) > _GEOMETRY_TOLERANCE:
        return "receptor_drift"
    if not induced_fit and state.get("distance_bounds") is not None:
        return _distance_violation(coords, state["distance_bounds"], state["receptor_mask"])
    return None


def filter_docked_samples(summary, state, *, induced_fit):
    rejected, structures, accepted = [], [], set()
    for row in summary["structures"]:
        path = Path(row["path"])
        sample = int(path.stem.rsplit("_sample_", 1)[1])
        reason = check_docked_geometry(path, state, induced_fit=induced_fit)
        if reason:
            rejected.append({"seed": row["seed"], "sample": sample, "reason": reason})
        else:
            structures.append(row)
            accepted.add((row["seed"], sample))
    scores = [s for s in summary["confidences"] if (s["seed"], s["sample"]) in accepted]
    if not scores:
        raise RuntimeError(f"No valid docked structures. Rejected samples: {rejected}")
    summary.update(structures=structures, rejected_samples=rejected, confidences=scores,
                   n_confidences=len(scores), best=max(scores, key=lambda s: s["ranking_score"] or 0))
