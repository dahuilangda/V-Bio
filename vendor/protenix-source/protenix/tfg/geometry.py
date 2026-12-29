from __future__ import annotations

import numpy as np
from scipy.optimize import minimize
from scipy.spatial import cKDTree


_PAIR_CHUNK_SIZE = 65_536
_MAX_SHIFT = 0.75
_VOLUME_FLOOR = 1.5
_TETHER = 0.0001
_TORSION_BUFFER = np.deg2rad(1.0)


def _lengths(coords, index):
    return np.linalg.norm(coords[index[0]] - coords[index[1]], axis=1)


def _nearby_pairs(coords, channels):
    pairs = channels["pairwise_distance_index"]
    lower = channels["pairwise_distance_lower_bound"]
    bonds = channels["pairwise_distance_is_bond"]
    angles = channels["pairwise_distance_is_angle"]
    keep = np.zeros(len(lower), dtype=bool)
    for start in range(0, len(lower), _PAIR_CHUNK_SIZE):
        block = slice(start, start + _PAIR_CHUNK_SIZE)
        steric = (bonds[block] + angles[block]) == 0
        distances = _lengths(coords, pairs[:, block])
        keep[block] = steric & (distances < lower[block] + 2 * _MAX_SHIFT)
    return pairs[:, keep], lower[keep]


def _receptor_pairs(coords, channels):
    receptor = np.flatnonzero(channels["flexible_receptor"])
    cutoff = float(channels["receptor_clearance"])
    tree = cKDTree(coords[receptor])
    pairs = tree.query_pairs(cutoff + 2 * _MAX_SHIFT, output_type="ndarray").T
    a, b = receptor[pairs]
    chains, residues = channels["asym"], channels["res_id"]
    separated = (chains[a] != chains[b]) | (np.abs(residues[a] - residues[b]) > 1)
    nonbonded = _lengths(channels["receptor_reference"], pairs) >= cutoff
    index = receptor[pairs[:, separated & nonbonded]]
    return index, np.full(index.shape[1], cutoff + 0.05)


def _volumes(coords, centers):
    a, b, c, origin = coords[centers]
    u, v, w = a - origin, b - origin, c - origin
    normal = np.cross(v, w)
    volume = np.einsum("ij,ij->i", u, normal)
    return volume, (normal, np.cross(w, u), np.cross(u, v))


def _torsion_terms(channels):
    empty = np.empty((4, 0), dtype=np.int64)
    stereo = channels.get("stereo_bond_index", empty)
    planar = channels.get("planar_dihedral_index", empty)
    trans = np.asarray(channels.get("stereo_bond_orientation", [])) > 0.5
    direction = np.r_[np.where(trans, -1, 1), np.zeros(planar.shape[1])]
    return np.hstack((stereo, planar)), direction


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _torsion_errors(coords, terms, gradient=None):
    index, direction = terms
    if not index.size:
        return np.empty(0)
    a, b, c, d = coords[index]
    u, axis, v = a - b, c - b, d - c
    length = np.maximum(np.linalg.norm(axis, axis=1), 1e-10)
    axis /= length[:, None]
    left, right = np.cross(axis, u), np.cross(axis, v)
    sine, cosine = _dot(left, v), _dot(left, right)
    sign = np.where(direction == 0, np.copysign(1, cosine), direction)
    angle = np.arctan2(sign * sine, sign * cosine)
    error = angle - np.clip(angle, -_TORSION_BUFFER, _TORSION_BUFFER)
    if gradient is not None and error.any():
        first = -left * (error / np.maximum(_dot(left, left), 1e-10))[:, None]
        last = right * (error / np.maximum(_dot(right, right), 1e-10))[:, None]
        middle = (first * _dot(u, axis)[:, None] + last * _dot(v, axis)[:, None]) / length[:, None]
        for rows, force in zip(index, (first, middle - first, -middle - last, last)):
            np.add.at(gradient, rows, force)
    return error


def _relax_sidechains(start, channels):
    axes = channels.get("sidechain_axes")
    if axes is None or not len(axes):
        return start
    radii = channels["contact_radii"]
    mobile = channels["motion"].astype(bool)
    ligand = np.flatnonzero(mobile)
    if not len(ligand):
        return start
    cutoff = 2 * radii.max()
    tree = cKDTree(start[ligand])
    close = tree.query(start[axes[:, 2]], distance_upper_bound=cutoff)[0] < cutoff
    coords = start.copy()
    for ca in np.unique(axes[close, 0]):
        group = axes[axes[:, 0] == ca]
        cb, rows = group[0, 1], group[:, 2]
        axis = coords[cb] - coords[ca]
        length = np.linalg.norm(axis)
        if length < 1e-6:
            continue
        axis /= length
        offsets = coords[rows] - coords[cb]
        radial = offsets - np.outer(offsets @ axis, axis)
        reach = np.linalg.norm(offsets, axis=1).max() + cutoff
        neighbors = np.flatnonzero(np.linalg.norm(coords - coords[cb], axis=1) <= reach)
        neighbors = np.setdiff1d(neighbors, np.r_[ca, cb, rows])
        floors = radii[rows, None] + radii[neighbors]
        distances = np.linalg.norm(coords[rows, None] - coords[neighbors], axis=-1)
        binder = mobile[neighbors]
        if not np.any(distances[:, binder] < floors[:, binder]):
            continue
        angles = np.deg2rad(np.arange(-30, 31, 3))[:, None, None]
        candidates = (coords[rows] + (np.cos(angles) - 1) * radial
                      + np.sin(angles) * np.cross(axis, radial))
        gaps = np.linalg.norm(candidates[:, :, None] - coords[neighbors], axis=-1)
        safe = np.all(gaps[:, :, ~binder] >= np.minimum(floors, distances)[:, ~binder] - 1e-6, axis=(1, 2))
        overlap = np.maximum(floors[:, binder] - gaps[:, :, binder], 0)
        loss = np.sum(overlap ** 2, axis=(1, 2)) + 0.05 * angles.ravel() ** 2
        coords[rows] = candidates[np.argmin(np.where(safe, loss, np.inf))]
    return coords


def _project_sample(start, channels):
    if not np.isfinite(start).all():
        return start
    start = _relax_sidechains(start, channels)
    free = channels["motion"].astype(bool)
    centers = channels["peptide_chiral_index"]
    signs = channels["peptide_volume_sign"]
    torsions = _torsion_terms(channels)
    pairs, floors = _nearby_pairs(start, channels)
    local = channels["local_index"]
    lower = channels["local_lower"]
    upper = channels["local_upper"]
    if "flexible_receptor" in channels:
        free |= channels["flexible_receptor"]
        centers = np.hstack((centers, channels["receptor_chiral_index"]))
        signs = np.r_[signs, channels["receptor_volume_sign"]]
        contacts, clearance = _receptor_pairs(start, channels)
        pairs = np.hstack((pairs, contacts))
        floors = np.r_[floors, clearance]
        receptor = channels["receptor_local_index"]
        lengths = _lengths(start, receptor)
        local = np.hstack((local, receptor))
        lower = np.r_[lower, lengths]
        upper = np.r_[upper, lengths]
    a, b = np.hstack((local, pairs))
    lower = np.r_[lower, floors]
    upper = np.r_[upper, np.full(len(floors), np.inf)]
    lengths = _lengths(start, (a, b))
    if (np.all(lengths >= lower - 0.001) and np.all(lengths <= upper + 0.001)
            and np.all(_volumes(start, centers)[0] * signs >= _VOLUME_FLOOR)
            and np.all(np.abs(_torsion_errors(start, torsions)) <= 0.001)):
        return start

    def objective(offset):
        coords = start.copy()
        coords[free] += offset.reshape(-1, 3)
        delta = coords[a] - coords[b]
        distance = np.linalg.norm(delta, axis=1)
        error = distance - np.clip(distance, lower, upper)
        forces = delta * (error / np.maximum(distance, 1e-10))[:, None]
        gradient = np.zeros_like(coords)
        np.add.at(gradient, a, forces)
        np.add.at(gradient, b, -forces)
        volumes, normals = _volumes(coords, centers)
        deficit = np.minimum(volumes * signs - _VOLUME_FLOOR, 0)
        for index, normal in zip(centers[:3], normals):
            correction = normal * (deficit * signs)[:, None]
            np.add.at(gradient, index, correction)
            np.add.at(gradient, centers[3], -correction)
        torsion = _torsion_errors(coords, torsions, gradient)
        loss = np.sum(error**2) + np.sum(deficit**2) + np.sum(torsion**2) + _TETHER * np.sum(offset**2)
        return 0.5 * loss, gradient[free].ravel() + _TETHER * offset

    result = minimize(objective, np.zeros(3 * free.sum()), jac=True, method="L-BFGS-B",
                      options={"maxiter": 250, "ftol": 1e-12, "gtol": 1e-7})
    shift = result.x.reshape(-1, 3)
    if not np.isfinite(shift).all() or np.any(np.linalg.norm(shift, axis=1) > _MAX_SHIFT):
        return start
    coords = start.copy()
    coords[free] += shift
    return coords


def project_geometry(coordinates, channels):
    samples = coordinates.detach().cpu().double().numpy().reshape(-1, *coordinates.shape[-2:])
    projected = np.stack([_project_sample(sample, channels) for sample in samples])
    return coordinates.new_tensor(projected).reshape_as(coordinates)
