from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import gpu_manager
from backend.tests.test_gpu_msa_reservation import _FakeRedis


def test_read_gpu_pool_state_ignores_corrupt_entries():
    class _Stub:
        def smembers(self, key):
            return {"0", "bad", "2"}

        def lrange(self, key, start, end):
            return ["0", "oops", "2"]

        def hgetall(self, key):
            return {}

    valid, available, in_use = gpu_manager._read_gpu_pool_state(_Stub())
    assert valid == {0, 2}
    assert available == [0, 2]
    assert in_use == {}


def test_peptide_acquire_retries_transient_redis_error(monkeypatch):
    fake = _FakeRedis()
    fake.rpush(gpu_manager.config.GPU_POOL_KEY, 1)
    attempts = {"n": 0}
    real_blpop = fake.blpop

    def flaky_blpop(key, timeout=0):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise redis.exceptions.TimeoutError("transient")
        return real_blpop(key, timeout=timeout)

    fake.blpop = flaky_blpop
    monkeypatch.setattr(gpu_manager, "get_redis_client", lambda: fake)
    monkeypatch.setattr(gpu_manager, "_yield_reason", lambda *a, **k: None)
    monkeypatch.setattr(gpu_manager, "_gpu_admission_check", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(gpu_manager.time, "sleep", lambda *_: None)

    gpu_id = gpu_manager.acquire_gpu_for_peptide_worker("pep-1", timeout=5)
    assert gpu_id == 1
    assert attempts["n"] == 2


def test_docker_smi_probe_disables_after_all_candidates_fail(monkeypatch):
    calls = []

    def fake_run(argv, *args, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 125, "", "no such image")

    monkeypatch.setattr(gpu_manager.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(gpu_manager.subprocess, "run", fake_run)
    monkeypatch.setitem(gpu_manager._DOCKER_SMI_PROBE_STATE, "image", None)
    monkeypatch.setitem(gpu_manager._DOCKER_SMI_PROBE_STATE, "disabled", False)

    assert gpu_manager._nvidia_smi_query_via_docker(0, "--query-compute-apps=used_memory") is None
    assert gpu_manager._DOCKER_SMI_PROBE_STATE["disabled"] is True
    first_count = len(calls)
    assert gpu_manager._nvidia_smi_query_via_docker(0, "--query-compute-apps=used_memory") is None
    assert len(calls) == first_count
