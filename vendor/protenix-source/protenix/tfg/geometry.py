from __future__ import annotations

import numpy as np
from scipy.optimize import minimize
from scipy.spatial import cKDTree


_PAIR_CHUNK_SIZE = 65_536
_MAX_SHIFT = 0.75
_VOLUME_FLOOR = 1.5
_TETHER = 0.0001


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


def _project_sample(start, channels):
    if not np.isfinite(start).all():
        return start
    free = channels["motion"].astype(bool)
    centers = channels["peptide_chiral_index"]
    signs = channels["peptide_volume_sign"]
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
            and np.all(_volumes(start, centers)[0] * signs >= _VOLUME_FLOOR)):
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
        loss = np.sum(error**2) + np.sum(deficit**2) + _TETHER * np.sum(offset**2)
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
