from typing import NamedTuple

import torch


class ReceptorFrame(NamedTuple):
    receptor: torch.Tensor
    binder: torch.Tensor
    center: torch.Tensor
    anchors: torch.Tensor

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
        return cls(receptor, binder, center, target - center)

    def align_binder(self, prediction):
        receptor = prediction.index_select(-2, self.receptor)
        origin = receptor.mean(dim=-2, keepdim=True)
        covariance = (receptor - origin).transpose(-2, -1) @ self.anchors
        u, singular, vh = torch.linalg.svd(covariance)
        frame = u @ vh
        resolved = singular[..., -1] > torch.finfo(singular.dtype).eps * singular[..., 0]
        mirrored = resolved & (torch.linalg.det(frame) < 0)

        binder = prediction.index_select(-2, self.binder)
        target = (binder - origin) @ frame + self.center
        start = binder.mean(dim=-2, keepdim=True)
        end = target.mean(dim=-2, keepdim=True)
        delta = prediction - start
        if self.binder.numel() >= 3:
            covariance = (binder - start).transpose(-2, -1) @ (target - end)
            u, singular, vh = torch.linalg.svd(covariance)
            signs = torch.ones_like(singular)
            signs[..., -1] = torch.linalg.det(u @ vh).sign()
            rotation = (u * signs.unsqueeze(-2)) @ vh
            resolved = singular[..., 1] > torch.finfo(singular.dtype).eps * singular[..., 0]
            delta = torch.where(resolved[..., None, None], delta @ rotation, delta)
        return torch.where(mirrored[..., None, None], delta + end, prediction)
