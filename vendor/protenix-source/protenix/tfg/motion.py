"""Rigid-body and torsion motion of the unpinned atoms.

The feature dict carries the bond graph of the free atoms: ``p2d_free`` marks
the atoms that may move, ``p2d_bonds`` the covalent bonds with at least one
free end, ``p2d_rotatable`` the single bonds outside every ring and
``p2d_backbone`` the backbone atoms. Each degree of freedom derived here is
an isometry of that graph, so a projection onto it leaves every bond length
and bond angle untouched.
"""
from __future__ import annotations

from typing import Any

import torch

_MAX_ATOM_STEP = 1.0
_DAMPING = 1e-6


def _rotate(vectors: torch.Tensor, omega: torch.Tensor) -> torch.Tensor:
    """``vectors`` turned by the rotation vector ``omega``."""
    angle = omega.norm()
    if float(angle) < 1e-12:
        return vectors
    axis = omega / angle
    return (vectors * torch.cos(angle)
            + torch.linalg.cross(axis.expand_as(vectors), vectors, dim=-1) * torch.sin(angle)
            + (vectors @ axis)[:, None] * axis * (1.0 - torch.cos(angle)))


def _reachable(
    src: torch.Tensor, dst: torch.Tensor, size: int, seed: int, blocked: int = -1
) -> torch.Tensor:
    """Mask of the atoms connected to ``seed`` without passing through ``blocked``."""
    seen = torch.zeros(size, dtype=torch.bool, device=src.device)
    if seed != blocked:
        seen[seed] = True
    for _ in range(size):
        spread = torch.zeros_like(seen)
        spread[dst[seen[src]]] = True
        if blocked >= 0:
            spread[blocked] = False
        if not bool((spread & ~seen).any()):
            break
        seen |= spread
    return seen


class MotionSpace:
    """Degrees of freedom of the free atoms: the rigid motion of every free
    chain, a rotation about each rotatable bond, and for each chiral centre
    the off-backbone branch whose mirror image inverts it.

    Local indices count the free atoms only and ``index`` maps them back to
    the atom table. A free atom bonded to a pinned one anchors its chain,
    which then turns only about that bond.
    """

    def __init__(
        self,
        free: torch.Tensor,
        bonds: torch.Tensor,
        rotatable: torch.Tensor,
        chiral: torch.Tensor | None,
        backbone: torch.Tensor | None = None,
    ) -> None:
        device = free.device
        self.backbone = None if backbone is None else backbone.reshape(-1)
        free = free.reshape(-1)
        bonds = bonds.reshape(2, -1)
        self.index = torch.nonzero(free > 0.5).reshape(-1)
        size = self.index.numel()
        where = torch.full((free.numel(),), -1, dtype=torch.long, device=device)
        where[self.index] = torch.arange(size, device=device)
        first, second = bonds[0], bonds[1]
        inside = (where[first] >= 0) & (where[second] >= 0)
        self.src = torch.cat([where[first[inside]], where[second[inside]]])
        self.dst = torch.cat([where[second[inside]], where[first[inside]]])
        self.anchored = torch.zeros(size, dtype=torch.bool, device=device)
        crossing = ~inside & ((where[first] >= 0) | (where[second] >= 0))
        ends = torch.cat([where[first[crossing]], where[second[crossing]]])
        self.anchored[ends[ends >= 0]] = True
        self.groups: list[torch.Tensor] = []
        self.torsions: list[tuple[torch.Tensor, torch.Tensor, torch.Tensor]] = []
        self.reflections: list[tuple[int, torch.Tensor, torch.Tensor]] = []

        taken = torch.zeros(size, dtype=torch.bool, device=device)
        for atom in range(size):
            if bool(taken[atom]):
                continue
            component = self._connected(atom)
            taken |= component
            if not bool(self.anchored[component].any()):
                self.groups.append(self.index[component])
        for bond in range(bonds.shape[1]):
            if bool(rotatable.reshape(-1)[bond]):
                self._add_torsion(
                    bonds[:, bond], int(where[first[bond]]), int(where[second[bond]])
                )
        if chiral is not None and chiral.numel() > 0:
            for row in range(chiral.shape[1]):
                self._add_reflection(row, chiral[:, row], where)

    def _connected(self, seed: int, blocked: int = -1) -> torch.Tensor:
        return _reachable(
            self.src, self.dst, self.index.numel(), seed, blocked
        )

    def _turns_freely(self, side: torch.Tensor, pivot: int) -> bool:
        """Whether ``side`` may rotate about ``pivot`` without tearing a bond."""
        stuck = self.anchored & side
        stuck[pivot] = False
        return not bool(stuck.any())

    def _add_torsion(self, bond: torch.Tensor, first: int, second: int) -> None:
        """A rotation about ``bond`` turning its smaller free side; ``first``
        and ``second`` are the local indices of its ends."""
        if first < 0 or second < 0:
            near = second if first < 0 else first
            moved = self._connected(near)
            if not self._turns_freely(moved, near):
                return
            pivot, end = self.index[near], bond[0] if first < 0 else bond[1]
            moving = self.index[moved]
            moving = moving[moving != pivot]
        else:
            sides = []
            for own, other in ((first, second), (second, first)):
                side = self._connected(own, blocked=other)
                if self._turns_freely(side, own):
                    sides.append(side)
            if not sides:
                return
            moved = min(sides, key=lambda side: int(side.sum()))
            pivot, end = bond[0], bond[1]
            moving = self.index[moved]
            moving = moving[(moving != pivot) & (moving != end)]
        if moving.numel() > 0:
            self.torsions.append((pivot, end, moving))

    def _add_reflection(
        self, row: int, atoms: torch.Tensor, where: torch.Tensor
    ) -> None:
        """The smallest off-backbone branch whose mirror image inverts the
        chiral centre."""
        *neighbours, centre = atoms.tolist()
        local_centre = int(where[centre])
        if local_centre < 0:
            return
        best: tuple[torch.Tensor, torch.Tensor] | None = None
        for root in neighbours:
            local = int(where[root])
            if local < 0:
                continue
            branch = self._connected(local, blocked=local_centre)
            shared = sum(
                1
                for other in neighbours
                if int(where[other]) >= 0 and bool(branch[int(where[other])])
            )
            moving = self.index[branch]
            if (shared != 1 or bool((self.anchored & branch).any())
                    or (self.backbone is not None
                        and bool(self.backbone[moving].any()))):
                continue
            if best is None or moving.numel() < best[1].numel():
                plane = [centre, *(other for other in neighbours if other != root)]
                best = (torch.tensor(plane, device=where.device), moving)
        if best is not None:
            self.reflections.append((row, *best))
            self.reflections.sort(key=lambda item: -int(item[2].numel()))

    def _rigid_frame(self, coords: torch.Tensor, atoms: torch.Tensor):
        centre = coords[atoms].mean(dim=0)
        radius = (coords[atoms] - centre).pow(2).sum(dim=-1).mean().sqrt().clamp(min=1.0)
        return centre, radius

    def _axis(self, coords: torch.Tensor, pivot: torch.Tensor, end: torch.Tensor):
        return (coords[end] - coords[pivot]) / (coords[end] - coords[pivot]).norm().clamp(min=1e-6)

    def basis(self, coords: torch.Tensor) -> torch.Tensor:
        """Per-atom first-order motion directions ``[n_atom, 3, n_dof]`` of one
        sample: a small step ``theta`` displaces the atoms by ``basis @ theta``."""
        unit = torch.eye(3, dtype=coords.dtype, device=coords.device)
        rows: list[torch.Tensor] = []
        blocks: list[torch.Tensor] = []
        for atoms in self.groups:
            centre, radius = self._rigid_frame(coords, atoms)
            turn = torch.linalg.cross(
                unit[:, None, :], (coords[atoms] - centre)[None, :, :], dim=-1
            ) / radius
            rows.append(atoms)
            blocks.append(
                torch.cat([unit.expand(atoms.numel(), 3, 3), turn.permute(1, 2, 0)], dim=-1)
            )
        for pivot, end, moving in self.torsions:
            axis = self._axis(coords, pivot, end)
            rows.append(moving)
            blocks.append(
                torch.linalg.cross(
                    axis.expand(moving.numel(), 3), coords[moving] - coords[pivot], dim=-1
                ).unsqueeze(-1)
            )
        if not blocks:
            return coords.new_zeros(coords.shape[0], 3, 0)
        out = coords.new_zeros(
            coords.shape[0], 3, sum(block.shape[-1] for block in blocks)
        )
        column = 0
        for atoms, block in zip(rows, blocks):
            out[atoms, :, column:column + block.shape[-1]] = block
            column += block.shape[-1]
        return out

    def displace(self, coords: torch.Tensor, theta: torch.Tensor) -> torch.Tensor:
        """``coords`` after every degree of freedom takes the step ``theta``,
        applied as exact rigid rotations."""
        out = coords.clone()
        column = 0
        for atoms in self.groups:
            step = theta[column:column + 6]
            column += 6
            centre, radius = self._rigid_frame(out, atoms)
            out[atoms] = centre + _rotate(out[atoms] - centre, step[3:] / radius) + step[:3]
        for pivot, end, moving in self.torsions:
            out[moving] = out[pivot] + _rotate(
                out[moving] - out[pivot], self._axis(out, pivot, end) * theta[column]
            )
            column += 1
        return out

    def project(
        self,
        coords: torch.Tensor,
        index: torch.Tensor,
        violation: torch.Tensor,
        grad_value: torch.Tensor,
        mask: torch.Tensor,
    ) -> torch.Tensor:
        """Step of the degrees of freedom towards the violated distance
        bounds; ``violation`` is the distance below the bound of each ``index``
        pair and ``grad_value`` its coordinate gradient. The step solves the
        linearized bounds and is applied as a rigid rotation."""
        n_atom = coords.shape[-2]
        pairs = index.shape[1]
        flat = coords.reshape(-1, n_atom, 3)
        violations = violation.reshape(-1, pairs)
        grads = grad_value.reshape(-1, 2, pairs, 3)
        masks = mask.reshape(-1, pairs)
        delta = torch.zeros_like(flat)
        for sample in range(flat.shape[0]):
            active = masks[sample]
            if not bool(active.any()):
                continue
            basis = self.basis(flat[sample])
            jac = torch.einsum(
                "kmc,kmcd->md", grads[sample][:, active], basis[index[:, active]]
            )
            live = jac.norm(dim=-1) > 1e-6
            if not bool(live.any()):
                continue
            jac = jac[live]
            normal = jac.transpose(0, 1) @ jac
            damping = normal.diagonal().mean() * _DAMPING + 1e-12
            eye = torch.eye(normal.shape[0], device=coords.device, dtype=coords.dtype)
            theta = torch.linalg.solve(
                normal + damping * eye, -(jac.transpose(0, 1) @ violations[sample][active][live])
            )
            moved = self.displace(flat[sample], theta)
            longest = (moved - flat[sample]).norm(dim=-1).max()
            if float(longest) > _MAX_ATOM_STEP:
                moved = self.displace(flat[sample], theta * (_MAX_ATOM_STEP / longest))
            delta[sample] = moved - flat[sample]
        return delta.reshape(coords.shape)

    def mirror(
        self, coords: torch.Tensor, plane: torch.Tensor, branch: torch.Tensor
    ) -> torch.Tensor:
        """``branch`` mirrored across the plane through the first atom of
        ``plane`` spanned by the other two."""
        centre = coords[plane[0]]
        normal = torch.linalg.cross(coords[plane[1]] - centre, coords[plane[2]] - centre)
        length = normal.norm()
        if float(length) < 1e-6:
            return coords
        normal = normal / length
        shift = coords[branch] - centre
        out = coords.clone()
        out[branch] = coords[branch] - 2.0 * (shift @ normal).unsqueeze(-1) * normal
        return out


_cache: tuple[tuple, MotionSpace] | None = None


def motion_space(feats: dict[str, Any]) -> MotionSpace | None:
    """The motion space of a feature dict, None when it carries no bond graph."""
    global _cache
    tensors = (
        feats.get("p2d_bonds"),
        feats.get("p2d_free"),
        feats.get("p2d_rotatable"),
        feats.get("chiral_index"),
        feats.get("p2d_backbone"),
    )
    if any(tensors[k] is None for k in (0, 1, 2)) or tensors[0].numel() == 0:
        return None
    if _cache is None or any(held is not new for held, new in zip(_cache[0], tensors)):
        _cache = (tensors, MotionSpace(tensors[1], tensors[0], *tensors[2:]))
    return _cache[1]
