# Copyright 2024 ByteDance and/or its affiliates.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Pocket constraint of the JSON `constraint` block as guidance features."""

from typing import Any, Optional

import torch


def pocket_guidance_features(
    input_feature_dict: dict[str, Any], device: torch.device
) -> Optional[dict[str, torch.Tensor]]:
    """Atom pairs of a job's pocket constraint.

    Every pocket residue becomes one soft-min group pairing all of its atoms
    with all binder-chain atoms at the constraint's max_distance, the form the
    PocketPotential reads. Returns None when the job carries no pocket.

    Args:
        input_feature_dict (dict[str, Any]): the featurized job.
        device (torch.device): target device of the returned tensors.

    Returns:
        pocket_pair_index `[2, M]`, pocket_pair_group `[M]`, pocket_pair_upper `[M]`.
    """
    pocket = input_feature_dict.get("constraint_feature", {}).get("pocket")
    if pocket is None or not bool((pocket != 0).any()):
        return None
    binder_token, pocket_token = torch.nonzero(pocket[..., 0], as_tuple=True)
    upper = pocket[binder_token, pocket_token, 0].to(torch.float32)
    atom_to_token = input_feature_dict["atom_to_token_idx"]
    if atom_to_token.dim() >= 2:
        atom_to_token = (
            atom_to_token[0] if atom_to_token.shape[0] == 1 else atom_to_token.argmax(dim=-1)
        )
    atom_to_token = atom_to_token.reshape(-1)

    def _atoms(token: torch.Tensor) -> torch.Tensor:
        return torch.nonzero(atom_to_token == int(token)).reshape(-1)

    group_of = {int(token): group for group, token in enumerate(torch.unique(pocket_token))}
    pair_index, group, pair_upper = [], [], []
    for b_token, p_token, distance in zip(binder_token, pocket_token, upper):
        b_atoms, p_atoms = _atoms(b_token), _atoms(p_token)
        if b_atoms.numel() == 0 or p_atoms.numel() == 0:
            continue
        pair_index.append(
            torch.stack(
                (b_atoms.repeat_interleave(p_atoms.numel()), p_atoms.repeat(b_atoms.numel()))
            )
        )
        count = b_atoms.numel() * p_atoms.numel()
        group.append(torch.full((count,), group_of[int(p_token)], dtype=torch.long))
        pair_upper.append(torch.full((count,), float(distance)))
    if not pair_index:
        return None
    return {
        "pocket_pair_index": torch.cat(pair_index, dim=1).to(device),
        "pocket_pair_group": torch.cat(group).to(device),
        "pocket_pair_upper": torch.cat(pair_upper).to(device),
    }
