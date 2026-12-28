from __future__ import annotations

import torch
from torch.nn.functional import normalize


def augment_complex(x):
    from protenix.model.utils import uniform_random_rotation

    rotation = uniform_random_rotation(x[..., 0, 0].numel()).to(x).reshape(*x.shape[:-2], 3, 3)
    return x @ rotation, rotation


def condition_reference(features, channels):
    from protenix.data.template.template_featurizer import Templates

    ref = features["ref_pos"]
    invert = torch.as_tensor(channels["invert_reference"], device=ref.device)
    if invert.shape != ref.shape[:-1]:
        raise ValueError("Receptor template and model atom tables differ")
    features["ref_pos"] = torch.where(invert[:, None], -ref, ref)
    template = Templates.from_data_dict(channels)
    if template.aatype.shape[1] != features["asym_id"].numel():
        raise ValueError("Receptor template and model token tables differ")
    if "receptor_tokens" in channels:
        features["p2d_receptor_tokens"] = torch.as_tensor(
            channels["receptor_tokens"], dtype=torch.long, device=ref.device)
    for key, value in template.as_protenix_dict().items():
        if key not in {"template_atom_mask", "template_atom_positions"}:
            features[key] = torch.as_tensor(value, device=ref.device)


def prepare_induced_fit(features, channels, device):
    def tensor(name):
        return torch.as_tensor(channels[name], device=device)

    centers = tensor("d_chiral_index")
    signs = tensor("d_chiral_orientation")
    existing = features.get("chiral_index")
    if existing is not None and existing.numel():
        keep = ~torch.isin(existing[3], centers[3])
        idx = existing[:, keep]
        orient = features["chiral_orientation"][keep].float()
        invert = tensor("invert_reference")[idx[3]]
        centers = torch.cat((idx, centers), dim=1)
        signs = torch.cat((torch.where(invert, -orient, orient), signs))
    features["chiral_index"] = centers
    features["chiral_orientation"] = signs
    features["p2d_peptide"] = tensor("peptide_rows")
    levels = []
    while f"chi_atoms_{len(levels)}" in channels:
        depth = len(levels)
        levels.append((tensor(f"chi_atoms_{depth}"), tensor(f"chi_branch_{depth}")))
    features["p2d_sidechains"] = levels


def _dihedral(x, atoms):
    a, b, c, d = (x.index_select(-2, rows) for rows in atoms[:4])
    axis = normalize(c - b, dim=-1)
    left = torch.linalg.cross(axis, a - b)
    right = torch.linalg.cross(axis, d - c)
    return torch.atan2((torch.linalg.cross(left, right) * axis).sum(-1), (left * right).sum(-1))


def fit_sidechains(prediction, anchored, features):
    reference = features["p2d_ref"]
    peptide = prediction.index_select(-2, features["p2d_peptide"])
    result = anchored
    for atoms, branch in features["p2d_sidechains"]:
        distance = torch.cdist(reference[atoms[4]], peptide).amin(-1)
        weight = ((10.0 - distance) / 4.0).clamp(0.0, 1.0)
        delta = _dihedral(prediction, atoms) - _dihedral(reference, atoms)
        angle = torch.atan2(delta.sin(), delta.cos()) * weight
        rows, group = branch
        theta = angle.index_select(-1, group).unsqueeze(-1)
        pivot = result.index_select(-2, atoms[1])
        axis = normalize(result.index_select(-2, atoms[2]) - pivot, dim=-1)
        axis = axis.index_select(-2, group)
        points = result.index_select(-2, rows)
        tangent = torch.linalg.cross(axis, points - pivot.index_select(-2, group))
        rotated = points + theta.sin() * tangent + (1 - theta.cos()) * torch.linalg.cross(axis, tangent)
        result = result.index_copy(-2, rows, rotated)
    return result
