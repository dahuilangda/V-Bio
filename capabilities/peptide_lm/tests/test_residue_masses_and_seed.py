from __future__ import annotations

import random

from peplm import residues
from peplm.integrate import esm3_proposer


def test_a_residue_registered_after_the_first_mass_lookup_is_seen(monkeypatch):
    monkeypatch.setattr(residues, "USER_RESIDUES", {})
    residues.residue_masses.cache_clear()
    assert "[VBIO_X]" not in residues.residue_masses()

    added = residues.register_user_residues([{"ccd": "VBIO_X", "smiles": "N[C@@H](CC(C)C)C(=O)O", "base": "L"}])

    assert added == ["VBIO_X"]
    assert residues.residue_masses()["[VBIO_X]"] > 110.0


def test_registering_nothing_keeps_the_mass_table(monkeypatch):
    monkeypatch.setattr(residues, "USER_RESIDUES", {})
    residues.residue_masses.cache_clear()
    before = residues.residue_masses()
    assert residues.register_user_residues([]) == []
    assert residues.residue_masses() is before


def test_the_proposer_draws_from_its_own_seeded_generator():
    def proposer(seed):
        return esm3_proposer.ESM3Proposer(receptor_sequence="M" * 30, seed=seed, log=lambda *args, **kwargs: None)

    def draws(instance):
        return [instance._rng.random() for _ in range(5)]

    assert draws(proposer(7)) == draws(proposer(7))
    assert draws(proposer(7)) != draws(proposer(8))
    state = random.getstate()
    draws(proposer(7))
    assert random.getstate() == state


def test_the_learning_gate_follows_the_chirality_of_the_proposer(monkeypatch):
    from backend.runtime import design_constants
    from peplm.integrate import esm3_proposer

    monkeypatch.setattr(design_constants, "DPEPTIDE_PLDDT_GATE_D_DEFAULT", 50.0)
    monkeypatch.setattr(design_constants, "DPEPTIDE_PLDDT_GATE_DEFAULT", 55.0)
    monkeypatch.delenv("DPEPTIDE_PLDDT_GATE_D", raising=False)
    monkeypatch.delenv("DPEPTIDE_PLDDT_GATE", raising=False)
    rows = [{"sequence": "ACDEFGHIK", "composite_score": 1.0, "plddts": [0.52] * 9},
            {"sequence": "ACDEFGHIL", "composite_score": 1.0, "plddts": [0.52] * 9}]
    rewards = {}
    for chirality in ("l", "d"):
        proposer = esm3_proposer.ESM3Proposer(receptor_sequence="M" * 30, chirality=chirality,
                                              log=lambda *args, **kwargs: None)
        captured = {}
        monkeypatch.setattr(proposer, "_post", lambda payload: captured.setdefault("payload", payload) and {"ok": True})
        proposer.learn(list(rows), list(rows))
        rewards[chirality] = captured["payload"]["rollouts"][0]["reward"]
    assert rewards["l"] < 1.0
    assert rewards["d"] == 1.0
