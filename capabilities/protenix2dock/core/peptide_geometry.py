from __future__ import annotations

from pathlib import Path
from itertools import combinations

import numpy as np

from core.ccd import template
from core.geometry_tables import STD_AA_BONDS

_GEOMETRY_TOLERANCE = 0.01
_MIN_PLANE_COSINE = np.cos(np.deg2rad(2.0))
RECEPTOR_CLEARANCE = 2.2
_PAIR_CHUNK_SIZE = 65_536


def _residues(info, rows):
    groups = {}
    for i in rows:
        key = int(info["asym"][i]), int(info["res_id"][i])
        groups.setdefault(key, {})[str(info["atom_names"][i])] = int(i)
    for atoms in groups.values():
        yield str(info["comp_ids"][next(iter(atoms.values()))]), atoms


def sidechain_axes(info, receptor, linked):
    axes = []
    for code, atoms in _residues(info, np.flatnonzero(receptor)):
        if code not in STD_AA_BONDS or code in {"CYS", "PRO", "GLY", "ALA"}:
            continue
        if linked.intersection(atoms.values()) or not {"CA", "CB"} <= atoms.keys():
            continue
        distal = {name for bond in STD_AA_BONDS[code] for name in bond} - {"N", "CA", "C", "O", "OXT", "CB"}
        if distal and distal <= atoms.keys():
            axes.extend((atoms["CA"], atoms["CB"], atoms[name]) for name in sorted(distal))
    return np.asarray(axes, dtype=np.int64).reshape(-1, 3)


def _volume(coords, rows):
    points = coords[rows]
    return float(np.linalg.det(points[:3] - points[3]))


def _stereo_centers(code, atoms):
    if code in STD_AA_BONDS:
        yield ("N", "C", "CB", "CA")
        if code in {"ILE", "THR"}:
            yield ("CA", "CG1" if code == "ILE" else "OG1", "CG2", "CB")
        return
    mol = template(code)
    if mol is None or not hasattr(mol, "atom_map"):
        raise ValueError(f"Missing CCD stereochemistry for {code}")
    names = {idx: name for name, idx in mol.atom_map.items() if name in atoms}
    for atom in mol.GetAtoms():
        if int(atom.GetChiralTag()) not in (1, 2):
            continue
        center = names.get(atom.GetIdx())
        if center is None:
            continue
        neighbors = sorted(names[n.GetIdx()] for n in atom.GetNeighbors() if n.GetIdx() in names)
        if len(neighbors) < 3:
            raise ValueError(f"Incomplete stereocenter at {code}.{center}")
        if center == "CA" and {"N", "C"} <= set(neighbors):
            neighbors = ["N", "C", *(n for n in neighbors if n not in {"N", "C"})]
        for group in combinations(neighbors, 3):
            yield (*group, center)


def peptide_stereo(info, peptide_rows, *, normalize_alpha=True):
    reference = info["ref_pos"]
    invert = np.zeros(len(reference), dtype=bool)
    d_rows = np.zeros(len(reference), dtype=bool)
    centers, orientations = [], []
    for code, atoms in _residues(info, peptide_rows):
        if code == "GLY":
            continue
        volumes = []
        handedness = 1
        alpha_set = False
        for names in _stereo_centers(code, atoms):
            if not set(names) <= atoms.keys():
                raise ValueError(f"Incomplete stereocenter for {code}")
            rows = [atoms[name] for name in names]
            volume = _volume(reference, rows)
            if not np.isfinite(volume) or abs(volume) < 0.5:
                raise ValueError(f"Degenerate stereocenter at {code}.{names[-1]}")
            if not alpha_set and names[-1] == "CA" and names[:2] == ("N", "C"):
                d_rows[list(atoms.values())] = volume < 0
                if normalize_alpha:
                    handedness = np.sign(volume)
                alpha_set = True
            centers.append(rows)
            volumes.append(volume)
        invert[list(atoms.values())] = normalize_alpha and handedness > 0
        orientations.extend(np.sign(volumes) * handedness)
    return {
        "invert_reference": invert,
        "d_rows": d_rows,
        "center_index": np.asarray(centers, dtype=np.int64).reshape(-1, 4).T,
        "volume_sign": np.asarray(orientations, dtype=np.float32),
    }


def mirrored_receptor(path, chains):
    import gemmi

    for chain in gemmi.read_structure(str(path))[0]:
        if chain.name not in chains:
            continue
        for residue in chain:
            if residue.name not in STD_AA_BONDS or residue.name == "GLY":
                continue
            frame = [residue.find_atom(name, "*") for name in ("N", "C", "CB", "CA")]
            if all(frame):
                return _volume(np.asarray([a.pos.tolist() for a in frame]), [0, 1, 2, 3]) < 0
    return False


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


def _plane_cosine(coords, index):
    a, b, c, d = coords[index]
    axis = c - b
    left = np.cross(b - a, axis)
    right = np.cross(axis, d - c)
    lengths = np.linalg.norm(left, axis=1) * np.linalg.norm(right, axis=1)
    return np.einsum("ij,ij->i", left, right) / np.maximum(lengths, 1e-10)


def _check_torsions(coords, stereo, planar):
    if stereo is not None:
        cosine = _plane_cosine(coords, stereo["stereo_bond_index"])
        direction = np.where(stereo["stereo_bond_orientation"] > 0.5, -1, 1)
        if np.any(direction * cosine < _MIN_PLANE_COSINE):
            return "peptide_bond_stereo"
    if planar is not None:
        cosine = _plane_cosine(coords, planar["planar_dihedral_index"])
        if np.any(np.abs(cosine) < _MIN_PLANE_COSINE):
            return "planarity"
    return None


def check_docked_geometry(path, state):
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
    stereo = state.get("stereo") or peptide_stereo(info, rows)
    centers = stereo["center_index"].T
    flexible = state["mode"] == "fit"
    signs = state.get("peptide_volume_sign", stereo["volume_sign"] * (-1 if flexible else 1))
    if any(_volume(coords, q) * sign <= 0.5 for q, sign in zip(centers, signs)):
        return "peptide_chirality"
    receptor = np.flatnonzero(state["receptor_mask"])
    if flexible:
        target = peptide_stereo(info, receptor)
        if any(_volume(coords, q) * sign <= 0.5
               for q, sign in zip(target["center_index"].T, target["volume_sign"])):
            return "receptor_chirality"
        cutoff = RECEPTOR_CLEARANCE
        pairs = cKDTree(coords[receptor]).query_pairs(cutoff, output_type="ndarray")
        a, b = receptor[pairs.T]
        separated = (info["asym"][a] != info["asym"][b]) | (np.abs(info["res_id"][a] - info["res_id"][b]) > 1)
        initial = state["coords"]
        if np.any(separated & (np.linalg.norm(initial[a] - initial[b], axis=-1) >= cutoff)):
            return "receptor_clash"
    else:
        axes = state.get("sidechain_axes")
        if axes is not None and len(axes):
            receptor = np.setdiff1d(receptor, axes[:, 2])
            initial = state["coords"]
            for ca in np.unique(axes[:, 0]):
                group = axes[axes[:, 0] == ca]
                rows = np.r_[ca, group[0, 1], group[:, 2]]
                if np.array_equal(coords[rows], initial[rows]):
                    continue
                before = initial[rows] - initial[ca]
                after = coords[rows] - coords[ca]
                u, _, vt = np.linalg.svd(before.T @ after)
                rotation = u @ np.diag([1, 1, np.linalg.det(u @ vt)]) @ vt
                if np.max(np.linalg.norm(before @ rotation - after, axis=1)) > _GEOMETRY_TOLERANCE:
                    return "receptor_sidechain_geometry"
        delta = coords[receptor] - state["coords"][receptor]
        if np.max(np.linalg.norm(delta, axis=-1)) > _GEOMETRY_TOLERANCE:
            return "receptor_drift"
    if state.get("distance_bounds") is not None:
        violation = _distance_violation(coords, state["distance_bounds"], state["receptor_mask"])
        if violation:
            return violation
    return _check_torsions(coords, state.get("stereo_bonds"), state.get("planar_groups"))


def filter_docked_samples(summary, state):
    rejected, structures, accepted = [], [], set()
    for row in summary["structures"]:
        path = Path(row["path"])
        sample = int(path.stem.rsplit("_sample_", 1)[1])
        reason = check_docked_geometry(path, state)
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
