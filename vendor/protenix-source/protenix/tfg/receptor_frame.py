from typing import NamedTuple

import torch


def _rigid_transform(points, source, target, weight=None):
    if weight is None:
        start = source.mean(dim=-2, keepdim=True)
        end = target.mean(dim=-2, keepdim=True)
    else:
        start = (weight * source).sum(dim=-2, keepdim=True)
        end = (weight * target).sum(dim=-2, keepdim=True)
    delta = points - start
    if source.shape[-2] < 3:
        return delta + end
    centered = source - start
    if weight is not None:
        centered = centered * weight
    u, singular, vh = torch.linalg.svd(centered.transpose(-2, -1) @ (target - end))
    signs = torch.ones_like(singular)
    signs[..., -1] = torch.linalg.det(u @ vh).sign()
    rotation = (u * signs.unsqueeze(-2)) @ vh
    resolved = singular[..., 1] > torch.finfo(singular.dtype).eps * singular[..., 0]
    return torch.where(resolved[..., None, None], delta @ rotation, delta) + end


class InterfaceContacts(NamedTuple):
    anchor: torch.Tensor
    mobile: torch.Tensor
    distance: torch.Tensor
    weight: torch.Tensor
    sigma_data: float

    @classmethod
    def from_distogram(cls, frame, logits, bins, sigma_data):
        distribution = logits.float().softmax(dim=-1)
        contact_bins = (bins < 8.0).sum()
        probability = distribution[..., :contact_bins].sum(dim=-1)
        i, j = torch.where(probability > 0.5)
        if i.unique().numel() < 3 or j.unique().numel() < 3:
            return None
        weight = 2 * probability[i, j] - 1
        median = (distribution[i, j].cumsum(dim=-1) < 0.5).sum(dim=-1)
        return cls(
            frame.reference[i],
            frame.binder[j],
            bins.to(logits.device)[median, None],
            (weight / weight.sum()).unsqueeze(-1),
            sigma_data,
        )

    def align(self, prediction, sigma):
        source = prediction.index_select(-2, self.mobile)
        delta = self.anchor - source
        distance = delta.norm(dim=-1, keepdim=True).clamp_min(1e-6)
        excess = (1 - self.distance / distance).clamp_min(0)
        variance = sigma.float().square()
        strength = variance / (variance + self.sigma_data**2)
        target = source + strength[..., None, None] * delta * excess
        fitted = _rigid_transform(prediction, source, target, self.weight)
        active = (excess > 0).any(dim=-2, keepdim=True) & (strength > 0)[..., None, None]
        return torch.where(active, fitted, prediction)


class ReceptorFrame(NamedTuple):
    receptor: torch.Tensor
    binder: torch.Tensor
    center: torch.Tensor
    reference: torch.Tensor

    @classmethod
    def from_features(cls, features):
        pin = features["p2d_pin"]
        representatives = features["distogram_rep_atom_mask"].bool()
        receptor = torch.where(representatives & pin)[0]
        binder = torch.where(representatives & ~pin)[0]
        if receptor.numel() < 4 or binder.numel() == 0:
            return None
        target = features["p2d_ref"].index_select(-2, receptor).float()
        center = target.mean(dim=-2, keepdim=True)
        return cls(receptor, binder, center, target)

    def align_binder(self, prediction):
        receptor = prediction.index_select(-2, self.receptor)
        origin = receptor.mean(dim=-2, keepdim=True)
        covariance = (receptor - origin).transpose(-2, -1) @ (self.reference - self.center)
        u, singular, vh = torch.linalg.svd(covariance)
        frame = u @ vh
        resolved = singular[..., -1] > torch.finfo(singular.dtype).eps * singular[..., 0]
        mirrored = resolved & (torch.linalg.det(frame) < 0)

        binder = prediction.index_select(-2, self.binder)
        target = (binder - origin) @ frame + self.center
        fitted = _rigid_transform(prediction, binder, target)
        return torch.where(mirrored[..., None, None], fitted, prediction)
