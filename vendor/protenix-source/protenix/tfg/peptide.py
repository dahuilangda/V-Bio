from __future__ import annotations

import torch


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
    if "flexible_receptor" in channels:
        receptor = torch.as_tensor(channels["flexible_receptor"], device=ref.device, dtype=torch.bool)
        if receptor.shape != invert.shape or not receptor.any() or receptor.all():
            raise ValueError("Invalid flexible receptor mask")
        reflected = ~receptor
        if "reflected_rows" in channels:
            reflected = reflected & torch.as_tensor(channels["reflected_rows"], device=ref.device, dtype=torch.bool)
        features["p2d_mobile"] = torch.where(reflected)[0]
        if features["p2d_mobile"].numel():
            features["p2d_flexible_tokens"] = torch.unique(features["atom_to_token_idx"][receptor]).long()
    for key, value in template.as_protenix_dict().items():
        if key not in {"template_atom_mask", "template_atom_positions"}:
            features[key] = torch.as_tensor(value, device=ref.device)


def prepare_chirality(features, channels, device):
    def tensor(name):
        return torch.as_tensor(channels[name], device=device)

    centers = tensor("peptide_chiral_index")
    signs = -tensor("peptide_volume_sign")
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


def reflected_features(features):
    tokens = features.get("p2d_flexible_tokens")
    if tokens is None:
        return None
    vectors = features["template_unit_vector"]
    return {
        **features,
        "ref_pos": -features["ref_pos"],
        "d_lm": -features["d_lm"],
        "template_unit_vector": vectors * vectors.new_tensor([1, 1, -1]),
        "p2d_receptor_tokens": tokens,
    }


def merge_predictions(native, reflected, mobile):
    return native.index_copy(-2, mobile, reflected.index_select(-2, mobile))
