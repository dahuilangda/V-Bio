from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("torch")

import torch

from peplm.models.esm3_policy import AA20, ESM3Policy

VOCAB = {token: index + 5 for index, token in enumerate(sorted(AA20))}
VOCAB["|"] = 30
VOCAB.update({"<pad>": 1, "<mask>": 0})
RECEPTOR = "A" * 10
LENGTH = 8


def _policy(seed: int = 0) -> ESM3Policy:
    policy = ESM3Policy.__new__(ESM3Policy)
    generator = torch.Generator().manual_seed(seed)
    policy.toks = SimpleNamespace(sequence=SimpleNamespace(vocab=VOCAB))
    policy.aa_ids = sorted(VOCAB[token] for token in AA20)
    policy.mask_id = VOCAB["<mask>"]
    policy.device = "cpu"
    policy.encode_context = lambda receptor, pep_len, peptide_first=False: torch.zeros(
        (1, len(receptor) + pep_len + 2), dtype=torch.long)
    policy.peptide_start = lambda receptor, pep_len, peptide_first=False: len(receptor)
    policy._forward_sequence_logits = lambda toks, ss8: torch.randn(
        *toks.shape, len(VOCAB) + 8, generator=generator)
    policy._dpp_filter = lambda trajs, keep: trajs[:keep]
    return policy


def _letters(trajectory) -> str:
    inverse = {index: token for token, index in VOCAB.items()}
    return "".join(inverse[token] for token in trajectory.peptide_tokens)


def test_sampling_and_refill_only_draw_the_allowed_residues():
    allowed = set("AVLFIP")
    allowed_ids = {VOCAB[token] for token in allowed}
    for steps in (0, 4):
        trajectories = _policy().sample_batch(
            RECEPTOR, LENGTH, n=32, keep=32, num_steps=steps, strategy="entropy", allowed_aas=allowed)
        assert len(trajectories) == 32
        assert {token for trajectory in trajectories for token in trajectory.peptide_tokens} == allowed_ids
    parent = [VOCAB[token] for token in "AVLFIPAV"]
    refilled = [
        _policy(seed).refill(RECEPTOR, parent, remask_positions=[1, 4, 6], num_steps=3, allowed_aas=allowed)
        for seed in range(8)
    ]
    kept = [0, 2, 3, 5]
    assert any(trajectory is not None for trajectory in refilled)
    for trajectory in filter(None, refilled):
        assert [trajectory.peptide_tokens[index] for index in kept] == [parent[index] for index in kept]
        assert set(_letters(trajectory)) <= allowed


def test_the_full_alphabet_is_used_when_nothing_is_restricted():
    trajectories = _policy().sample_batch(RECEPTOR, LENGTH, n=32, keep=32, num_steps=4, strategy="random")
    sampled = {token for trajectory in trajectories for token in trajectory.peptide_tokens}
    assert sampled == set(_policy().aa_ids)
