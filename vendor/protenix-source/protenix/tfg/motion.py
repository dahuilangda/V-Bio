"""Rigid-body and torsion motion of the unpinned atoms."""
from __future__ import annotations

from typing import Any, NamedTuple

import torch

_ACTIVE_PAIRS = 8192
_MAX_ATOM_STEP = 1.0
_BLOCK = 256
_DAMPING = 1e-3


class ReflectionLevel(NamedTuple):
    """Chiral centres whose mirrors leave each other alone."""

    index: torch.Tensor
    orientation: torch.Tensor
    plane: torch.Tensor
    branch: torch.Tensor
    rows: torch.Tensor
    turn: torch.Tensor
    slot: torch.Tensor


def _rotate(vectors: torch.Tensor, omega: torch.Tensor) -> torch.Tensor:
    """``vectors`` turned by the rotation vector ``omega`` of their leading dimension."""
    angle = omega.norm(dim=-1)
    axis = omega / torch.where(angle < 1e-12, torch.ones_like(angle), angle).unsqueeze(-1)
    cos, sin = angle.cos()[..., None, None], angle.sin()[..., None, None]
    return (vectors * cos
            + torch.linalg.cross(axis[..., None, :].expand_as(vectors), vectors, dim=-1) * sin
            + (vectors @ axis[..., None]).mul(1.0 - cos) * axis[..., None, :])


def _gram(matrix: torch.Tensor) -> torch.Tensor:
    """``matrix @ matrix.T`` of every sample, summed over blocks of its rows."""
    blocks = -(-matrix.shape[1] // _BLOCK)
    padded = torch.nn.functional.pad(matrix, (0, 0, 0, blocks * _BLOCK - matrix.shape[1]))
    parts = padded.reshape(matrix.shape[0], blocks, _BLOCK, matrix.shape[2])
    return (parts.transpose(-1, -2) @ parts).sum(dim=1)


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
    """Degrees of freedom of the free atoms: the rigid motion of every free chain, a rotation about each rotatable bond"""

    def __init__(
        self,
        free: torch.Tensor,
        bonds: torch.Tensor,
        rotatable: torch.Tensor,
        chiral: torch.Tensor | None,
        backbone: torch.Tensor | None = None,
        chiral_orientation: torch.Tensor | None = None,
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
        self.reflections: list[tuple[int, tuple[int, int, int], torch.Tensor]] = []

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
        self._pack(chiral, chiral_orientation)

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
        """A rotation about ``bond`` turning its smaller free side."""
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
        """The smallest off-backbone branch whose mirror image inverts the centre."""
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
                best = ((centre, *(other for other in neighbours if other != root)), moving)
        if best is not None:
            self.reflections.append((row, *best))
            self.reflections.sort(key=lambda item: -int(item[2].numel()))

    def _pack(self, chiral: torch.Tensor | None, chiral_orientation: torch.Tensor | None) -> None:
        """Flat index tensors of the rigid groups, the torsion levels and the reflection levels."""
        device = self.index.device
        width = max((atoms.numel() for atoms in self.groups), default=0)
        self.group_atoms = torch.zeros(len(self.groups), width, dtype=torch.long, device=device)
        self.group_mask = torch.zeros(len(self.groups), width, dtype=torch.bool, device=device)
        for group, atoms in enumerate(self.groups):
            self.group_atoms[group, :atoms.numel()] = atoms
            self.group_mask[group, :atoms.numel()] = True
        self.group_slots = self.group_mask.nonzero(as_tuple=True)
        self.group_rows = self.group_atoms[self.group_mask]
        columns = 6 * torch.arange(len(self.groups), device=device)[:, None] + torch.arange(6, device=device)
        self.group_columns = columns[:, None, :].expand(-1, width, -1)[self.group_mask]

        turns = self.torsions
        width = max((moved.numel() for _, _, moved in turns), default=0)
        self.pivot = torch.tensor([int(pivot) for pivot, _, _ in turns], dtype=torch.long, device=device)
        self.end = torch.tensor([int(end) for _, end, _ in turns], dtype=torch.long, device=device)
        self.turn_atoms = torch.zeros(len(turns), width, dtype=torch.long, device=device)
        self.turn_pivot = self.pivot[:, None].expand(-1, width).contiguous()
        self.turn_mask = torch.zeros(len(turns), width, dtype=torch.bool, device=device)
        for turn, (_, _, moved) in enumerate(turns):
            self.turn_atoms[turn, :moved.numel()] = moved
            self.turn_mask[turn, :moved.numel()] = True
        self.turn_slots = self.turn_mask.nonzero(as_tuple=True)
        self.turn_rows = self.turn_atoms[self.turn_mask]
        owners = 6 * len(self.groups) + torch.arange(len(turns), device=device)[:, None].expand(-1, width)
        self.turn_owners = owners[self.turn_mask]
        self._pack_reflections(chiral, chiral_orientation)
        self.levels = []
        for members in self._levels():
            selected = self.turn_mask[members].nonzero(as_tuple=True)
            self.levels.append((members, self.turn_atoms[members][selected], self.turn_pivot[members][selected], selected))

    def _pack_reflections(
        self, chiral: torch.Tensor | None, chiral_orientation: torch.Tensor | None
    ) -> None:
        """Chiral centres grouped into levels whose mirrors leave each other alone."""
        if not self.reflections:
            self.reflection_levels = []
            return
        device = self.index.device
        depth = []
        for _, plane, branch in self.reflections:
            plane = torch.tensor(plane, device=device)
            depends = [
                depth[earlier]
                for earlier, (_, _, outer) in enumerate(self.reflections[:len(depth)])
                if bool(torch.isin(branch, outer).any()) or bool(torch.isin(plane, outer).any())
            ]
            depth.append(1 + max(depends, default=0))
        orientation = (
            torch.ones(chiral.shape[1], device=device) if chiral_orientation is None
            else chiral_orientation.to(device)
        )
        self.reflection_levels = []
        for layer in sorted(set(depth)):
            members = [position for position, value in enumerate(depth) if value == layer]
            rows = [self.reflections[position][0] for position in members]
            branch = torch.nn.utils.rnn.pad_sequence(
                [self.reflections[position][2] for position in members], batch_first=True
            )
            held = torch.arange(branch.shape[1], device=device) < torch.tensor(
                [self.reflections[position][2].numel() for position in members], device=device
            )[:, None]
            turn, slot = held.nonzero(as_tuple=True)
            self.reflection_levels.append(ReflectionLevel(
                chiral[:, rows], orientation[rows],
                torch.tensor([self.reflections[position][1] for position in members],
                             dtype=torch.long, device=device),
                branch, branch[held], turn, slot))

    def _levels(self) -> list[torch.Tensor]:
        """Torsion indices grouped so that the members of a group turn independently of each other."""
        if not self.torsions:
            return []
        device = self.index.device
        size = self.index.numel()
        moving = torch.zeros(len(self.torsions), size + 1, dtype=torch.bool, device=device)
        for turn, (_, _, moved) in enumerate(self.torsions):
            moving[turn, torch.searchsorted(self.index, moved.contiguous())] = True
        ends = torch.cat([self.pivot, self.end])
        column = torch.searchsorted(self.index, ends)
        axis = torch.where(self.index[column.clamp(max=size - 1)] == ends, column, size).reshape(2, -1)
        level = []
        for turn in range(len(self.torsions)):
            earlier = moving[:turn].float()
            depends = (earlier @ moving[turn].float() > 0.5) | earlier[:, axis[:, turn]].any(dim=-1)
            level.append(max((int(value) + 1 for value, depends in zip(level, depends) if bool(depends)), default=0))
        return [torch.tensor([turn for turn in range(len(self.torsions)) if level[turn] == depth],
                             dtype=torch.long, device=device) for depth in range(max(level) + 1)]

    def _rigid_frames(self, coords: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Centre and radius of every rigid group; ``coords`` is ``[batch, atoms, 3]``."""
        count = self.group_mask.sum(dim=-1, keepdim=True).to(coords.dtype)
        points = coords[:, self.group_atoms]
        centre = (points * self.group_mask[..., None]).sum(dim=2) / count[:, 0]
        centred = (points - centre[:, :, None]) * self.group_mask[..., None]
        radius = centred.pow(2).sum(dim=(2, 3)) / count[:, 0]
        return centre, radius.sqrt().clamp(min=1.0)

    def _axes(self, coords: torch.Tensor) -> torch.Tensor:
        """Unit vector of every rotatable bond; ``coords`` is ``[batch, atoms, 3]``."""
        span = coords[:, self.end] - coords[:, self.pivot]
        return span / span.norm(dim=-1, keepdim=True).clamp(min=1e-6)

    def basis(self, coords: torch.Tensor) -> torch.Tensor:
        """Per-atom motion directions: a step ``theta`` displaces by ``basis @ theta``."""
        shape = coords.shape
        flat = coords.reshape(-1, shape[-2], 3)
        batch = flat.shape[0]
        out = flat.new_zeros(batch, shape[-2], 3, 6 * len(self.groups) + len(self.torsions))
        coordinates = torch.arange(3, device=coords.device)
        samples = torch.arange(batch, device=coords.device)
        if self.groups:
            unit = torch.eye(3, dtype=coords.dtype, device=coords.device)
            centre, radius = self._rigid_frames(flat)
            turn = torch.linalg.cross(
                unit[:, None, None, None, :], (flat[:, self.group_atoms] - centre[:, :, None])[None], dim=-1
            ) / radius[None, :, :, None, None]
            block = torch.cat(
                [unit[None, None, None].expand(batch, len(self.groups), self.group_atoms.shape[1], -1, -1),
                 turn.permute(1, 2, 3, 4, 0)], dim=-1
            )[:, self.group_slots[0], self.group_slots[1]]
            out.index_put_((samples[:, None, None, None], self.group_rows[None, :, None, None].expand(batch, -1, 3, 6),
                            coordinates[None, None, :, None],
                            self.group_columns[None, :, None, :].expand(batch, -1, 3, -1)), block)
        if self.torsions:
            arms = flat[:, self.turn_atoms] - flat[:, self.pivot][:, :, None]
            turn = torch.linalg.cross(self._axes(flat)[:, :, None, :], arms, dim=-1)[:, self.turn_slots[0], self.turn_slots[1]]
            out.index_put_((samples[:, None, None], self.turn_rows[None, :, None].expand(batch, -1, 3),
                            coordinates[None, None, :], self.turn_owners[None, :, None].expand(batch, -1, 3)), turn)
        return out.reshape(*shape, out.shape[-1])

    def displace(self, coords: torch.Tensor, theta: torch.Tensor) -> torch.Tensor:
        """``coords`` after every degree of freedom takes its step in ``theta``, as exact rotations."""
        shape = coords.shape
        flat = coords.reshape(-1, shape[-2], 3).clone()
        steps = theta.reshape(flat.shape[0], -1)
        column = 0
        if self.groups:
            step = steps[:, :6 * len(self.groups)].reshape(flat.shape[0], len(self.groups), 6)
            centre, radius = self._rigid_frames(flat)
            turned = _rotate(flat[:, self.group_atoms] - centre[:, :, None], step[:, :, 3:] / radius[:, :, None])
            moved = centre[:, :, None] + turned + step[:, :, None, :3]
            flat[:, self.group_rows] = moved[:, self.group_slots[0], self.group_slots[1]]
            column = 6 * len(self.groups)
        for member, atoms, pivots, (turn, slot) in self.levels:
            turned = _rotate(flat[:, self.turn_atoms[member]] - flat[:, self.turn_pivot[member]],
                             self._axes(flat)[:, member] * steps[:, column + member][:, :, None])
            flat[:, atoms] = flat[:, pivots] + turned[:, turn, slot]
        return flat.reshape(shape)

    @property
    def degrees(self) -> int:
        return 6 * len(self.groups) + len(self.torsions)

    def supports_graph(self, batch: int) -> bool:
        return self.degrees <= 16 or (self.degrees <= 128 and batch <= 16)

    def project(
        self,
        coords: torch.Tensor,
        index: torch.Tensor,
        violation: torch.Tensor,
        grad_value: torch.Tensor,
        mask: torch.Tensor,
    ) -> torch.Tensor:
        """Step towards the violated distance bounds, applied as a rigid rotation."""
        n_atom = coords.shape[-2]
        flat = coords.reshape(-1, n_atom, 3)
        batch = flat.shape[0]
        degrees = self.degrees
        if degrees == 0:
            return torch.zeros_like(flat).reshape(coords.shape)
        live = mask.reshape(batch, index.shape[1])
        violation = violation.reshape(batch, index.shape[1])
        worst = (violation + ~live * 1e6).amin(dim=0)
        rows = torch.topk(worst, min(_ACTIVE_PAIRS, index.shape[1]), largest=False).indices
        live = live[:, rows]
        grads = grad_value.reshape(batch, 2, -1, 3)[:, :, rows] * live[:, None, :, None]
        basis = self.basis(flat)
        jac = torch.einsum("bkmc,bkmcd->bmd", grads, basis[:, index[:, rows]])
        live = live & (jac.norm(dim=-1) > 1e-6)
        jac = jac * live[..., None]
        normal = _gram(jac)
        damping = normal.diagonal(dim1=1, dim2=2).mean(dim=-1) * _DAMPING + 1e-12
        eye = torch.eye(degrees, device=coords.device, dtype=coords.dtype)
        normal = normal + damping[:, None, None] * eye
        rhs = (jac.transpose(1, 2) @ (violation[:, rows] * live)[..., None])
        theta = torch.nan_to_num(-torch.linalg.solve_ex(normal, rhs, check_errors=False).result[..., 0])
        longest = (basis @ theta[:, None, :, None])[..., 0].norm(dim=-1).amax(dim=-1)
        scale = torch.where(longest > _MAX_ATOM_STEP, _MAX_ATOM_STEP / longest.clamp(min=1e-12),
                            torch.ones_like(longest))
        delta = (self.displace(flat, theta * scale[:, None]) - flat) * live.any(dim=-1)[:, None, None]
        return delta.reshape(coords.shape)

    def mirror(
        self, coords: torch.Tensor, level: ReflectionLevel, inverted: torch.Tensor
    ) -> torch.Tensor:
        """The branches of the centres of ``level`` flagged in ``inverted`` mirrored across their planes."""
        points = coords[:, level.plane]
        centre = points[:, :, 0]
        normal = torch.linalg.cross(points[:, :, 1] - centre, points[:, :, 2] - centre)
        length = normal.norm(dim=-1, keepdim=True)
        normal = torch.where(length < 1e-6, torch.zeros_like(normal), normal / length.clamp(min=1e-6))
        moved = coords[:, level.branch]
        mirrored = moved - 2.0 * ((moved - centre[..., None, :]) @ normal[..., None]) * normal[..., None, :]
        out = coords.clone()
        out[:, level.rows] = torch.where(inverted[:, :, None, None], mirrored, moved)[:, level.turn, level.slot]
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
        feats.get("chiral_orientation"),
    )
    if any(tensors[k] is None for k in (0, 1, 2)) or tensors[0].numel() == 0:
        return None
    if _cache is None or any(held is not new for held, new in zip(_cache[0], tensors)):
        _cache = (tensors, MotionSpace(tensors[1], tensors[0], *tensors[2:]))
    return _cache[1]
