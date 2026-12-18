from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from peplm.integrate.esm3_proposer import ESM3Proposer
from peplm.oracle import interchain_pae


def test_extract_boltz_pae_reads_interchain_block(tmp_path, monkeypatch):
    rec = tmp_path / "cand_0"
    rec.mkdir()
    pae = np.full((10, 10), 25.0, dtype=np.float32)
    pae[:7, :3] = 1.0
    pae[:7, 7:] = 4.5
    np.savez(rec / "pae_cand_0_model_0.npz", pae=pae)
    monkeypatch.setattr("peplm.oracle.peptide_boltz.pick_best_model", lambda d: 0)

    out = interchain_pae.extract_boltz_pae(rec, n_binder=3)
    assert out is not None
    assert out.matrix.shape == (7, 3)
    assert out.min_ipae == 4.5
    assert out.mean_ipae == 4.5


def test_esm3_http_manager_releases_gpu_on_broken_pipe():
    path = Path(__file__).resolve().parents[1] / "peplm" / "integrate" / "_esm3_http_service.py"
    spec = importlib.util.spec_from_file_location("_esm3_http_service_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    mgr = mod._GpuSubprocessManager()
    released = []
    fake_gpu_mgr = SimpleNamespace(release_gpu=lambda gpu_id, lease_id: released.append((gpu_id, lease_id)))

    class DeadProc:
        stdin = SimpleNamespace(write=mock.Mock(side_effect=BrokenPipeError("gone")), flush=mock.Mock())
        stdout = SimpleNamespace(readline=mock.Mock(return_value=""))

        def kill(self):
            pass

        def wait(self, timeout=None):
            pass

    mgr._proc = DeadProc()
    mgr._gpu_id = 3
    mgr._pooled = True

    with mock.patch.object(mod, "_import_gpu_manager", return_value=fake_gpu_mgr), \
         mock.patch.object(mod.time, "sleep", lambda *_: None):
        resp = mgr._roundtrip({"mode": "propose"})

    assert resp["ok"] is False
    assert mgr._gpu_id is None
    assert mgr._pooled is False
    assert released == [(3, mod._LEASE_ID)]


def test_mutate_from_elites_uses_score_key_when_composite_score_absent():
    proposer = ESM3Proposer(receptor_sequence="M" * 30, seed=1, log=lambda *a, **k: None)
    seen = []

    def fake_post(payload):
        seen.append(payload["parent_sequence"])
        return {"ok": True, "sequence": "DDDDDDDDDD"}

    proposer._post = fake_post
    elites = [
        {"sequence": "AAAAAAAAAA", "score": 0.1},
        {"sequence": "CCCCCCCCCC", "score": 0.9},
    ]
    proposer._mutate_from_elites(elites, 1)
    assert seen == ["CCCCCCCCCC"]


def test_grpo_k3_kl_formula_uses_subtraction():
    path = Path(__file__).resolve().parents[1] / "peplm" / "integrate" / "_esm3_gpu_worker.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    assert "torch.exp(delta.clamp(-20, 20)) - delta - 1.0" in src
    assert "torch.exp(delta.clamp(-20, 20)) + delta - 1.0" not in src
    assert tree is not None


def test_a_profile_alphabet_reaches_the_service_and_relaxes_the_generic_filters():
    from peplm.integrate.esm3_proposer import _diversity_filter
    proposer = ESM3Proposer(receptor_sequence="M" * 30, seed=1, cyclic=True,
                            allowed_aas=["a", "V", "L", "I", "F", "P", "1"], min_entropy=1.0,
                            log=lambda *a, **k: None)
    plain = ESM3Proposer(receptor_sequence="M" * 30, seed=1, log=lambda *a, **k: None)
    assert proposer._allowed_aas == frozenset("AVLFIP")
    assert proposer._alphabet() == {"allowed_aas": ["A", "F", "I", "L", "P", "V"], "min_entropy": 1.0}
    assert (plain._allowed_aas, plain._alphabet()) == (None, {})

    turn = ("APLVAPLV", [], [], "g")
    assert _diversity_filter([turn], cyclic=True) == []
    assert _diversity_filter([turn], cyclic=True, profile_alphabet=True) == [turn]
    assert _diversity_filter([turn, ("APLVAPLL", [], [], "g")], profile_alphabet=True) == [turn]
    assert _diversity_filter([turn], excluded_aas=frozenset("P"), profile_alphabet=True) == []


def test_mutations_outside_the_profile_alphabet_are_redrawn_from_it():
    proposer = ESM3Proposer(receptor_sequence="M" * 30, seed=1, cyclic=True,
                            allowed_aas=list("AVLFIP"), log=lambda *a, **k: None)
    payloads = []

    def fake_post(payload):
        payloads.append(payload)
        return {"ok": True, "sequence": "DDDDDDDD"}

    proposer._post = fake_post
    parent = "APLVAPLV"
    proposals = proposer._mutate_from_elites([{"sequence": parent, "score": 0.5}], 12)
    assert payloads and all(
        (item["allowed_aas"], item["min_entropy"]) == (["A", "F", "I", "L", "P", "V"], 1.5)
        for item in payloads)
    assert proposals and all(set(seq) <= set("AVLFIP") and seq != parent for seq, _, _, _ in proposals)


def test_the_service_reads_the_request_alphabet_and_the_policy_maps_it_to_tokens():
    import importlib

    worker = importlib.import_module("peplm.integrate._esm3_gpu_worker")
    from peplm.models.esm3_policy import ESM3Policy
    vocab = {"A": 5, "P": 7, "V": 9, "<pad>": 1}
    policy = SimpleNamespace(aa_ids=[5, 7, 9], toks=SimpleNamespace(sequence=SimpleNamespace(vocab=vocab)))
    assert worker._allowed_aas({"allowed_aas": ["a", "p", "z", "PP"]}) == {"A", "P"}
    assert worker._allowed_aas({}) == set()
    assert ESM3Policy._residue_ids(policy, None) == [5, 7, 9]
    assert ESM3Policy._residue_ids(policy, {"P", "A"}) == [5, 7]
    try:
        ESM3Policy._residue_ids(policy, {"Z"})
    except ValueError:
        pass
    else:
        raise AssertionError("an empty alphabet must be refused")
