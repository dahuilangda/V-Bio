from __future__ import annotations

import ast
import importlib
import io
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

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


def test_each_request_is_a_design_class_task_of_the_run_owner(monkeypatch):
    sent = []
    monkeypatch.setattr("peplm.integrate.esm3_proposer.dispatch_task", lambda *args, **kwargs: sent.append((args, kwargs)) or SimpleNamespace(id="esm3-7"))
    monkeypatch.setattr("peplm.integrate.esm3_proposer.await_result", lambda result, timeout: {"ok": True, "sequence": "AAAAAAAAAA"})
    proposer = ESM3Proposer(
        receptor_sequence="M" * 30, seed=1, task_queue="cap.esm3.default", owner="user-a",
        parent_task_id="parent-1", log=lambda *a, **k: None)

    response = proposer._post({"mode": "refill", "parent_sequence": "CCCCCCCCCC"})

    assert response == {"ok": True, "sequence": "AAAAAAAAAA"}
    ((name,), options), = sent
    assert name == "backend.worker.tasks.esm3_task"
    assert options["args"] == [{"mode": "refill", "parent_sequence": "CCCCCCCCCC", "parent_task_id": "parent-1"}]
    assert (options["queue"], options["owner"], options["schedule_class"]) == ("cap.esm3.default", "user-a", "design")


def test_a_request_that_times_out_marks_the_task_cancelled(monkeypatch):
    from peplm.integrate import esm3_proposer

    marked = []
    clock = iter([0.0, 1.0, 2.0, 601.0])
    result = SimpleNamespace(id="esm3-8", state="PENDING")
    monkeypatch.setattr(esm3_proposer.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(esm3_proposer.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(esm3_proposer, "get_redis_client", lambda: SimpleNamespace(
        setex=lambda key, ttl, value: marked.append((key, value))))

    with pytest.raises(TimeoutError):
        esm3_proposer.await_result(result, timeout=600)

    assert marked == [("task_cancelled:esm3-8", "cancelled")]


def test_a_finished_task_returns_its_payload_and_a_failed_one_its_error():
    from peplm.integrate.esm3_proposer import await_result

    done = SimpleNamespace(id="esm3-9", state="SUCCESS", result={"ok": True, "sequence": "AAAA"})
    assert await_result(done, timeout=1) == {"ok": True, "sequence": "AAAA"}
    failed = SimpleNamespace(id="esm3-10", state="FAILURE", result="cuda out of memory")
    with pytest.raises(RuntimeError, match="cuda out of memory"):
        await_result(failed, timeout=1)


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


def test_the_policy_reads_sdk_data_from_the_asset_folder(tmp_path, monkeypatch):
    policy_module = importlib.import_module("peplm.models.esm3_policy")
    monkeypatch.setenv("INFRA_PROVIDER", "unset")
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.setattr(policy_module, "esm3_sdk_dir", lambda: tmp_path)

    with pytest.raises(FileNotFoundError, match="Provision esm3_sdk/data"):
        policy_module.use_local_sdk_data()

    (tmp_path / "data").mkdir()
    policy_module.use_local_sdk_data()
    assert os.environ["INFRA_PROVIDER"] == "1"
    assert Path.cwd() == tmp_path


def test_the_engine_binds_sdk_data_before_it_builds_the_policy(monkeypatch):
    worker = importlib.import_module("peplm.integrate._esm3_gpu_worker")
    calls = []
    monkeypatch.setattr(worker, "policy", None)
    monkeypatch.setattr(worker, "use_local_sdk_data", lambda: calls.append("data"))
    monkeypatch.setattr(worker, "ESM3Policy", lambda **kwargs: calls.append("policy") or object())
    monkeypatch.setattr(worker, "_snapshot_initial_adapter", lambda: None)
    monkeypatch.setattr(worker.sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(worker.sys, "stdout", io.StringIO())

    worker.main()

    assert calls == ["data", "policy"]
