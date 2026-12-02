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
