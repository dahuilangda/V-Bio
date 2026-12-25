"""ESM3 requests as a pooled GPU capability with a warm engine."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.exceptions import Ignore

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.worker import esm3_task as module  # noqa: E402

GPU = r"ESM3 worker 容器无法访问 GPU 设备"


class FakeProcess:
    def __init__(self, greeting: str, replies: list[str], stderr: list[str] | None = None) -> None:
        self.lines = [greeting, *replies]
        self.errors = list(stderr or [])
        self.written: list[str] = []
        self.killed = False
        self.exit = None
        self.stdin = SimpleNamespace(write=self.written.append, flush=lambda: None)
        self.stdout = SimpleNamespace(readline=lambda: self.lines.pop(0) if self.lines else "")
        self.stderr = SimpleNamespace(readline=lambda: self.errors.pop(0) if self.errors else "")

    def poll(self):
        return self.exit

    def kill(self) -> None:
        self.killed = True
        self.exit = -9

    def wait(self, timeout=None) -> int:
        return -9


@pytest.fixture()
def rig(monkeypatch, tmp_path):
    device = tmp_path / "nvidiactl"
    device.write_bytes(b"")
    monkeypatch.setattr(module, "GPU_DEVICE", device)
    state = SimpleNamespace(acquired=[], released=[], design_waiting=False, launches=[], processes=[])
    state.redis = SimpleNamespace(set=lambda *args, **kwargs: True, delete=lambda key: None)
    monkeypatch.setattr(module, "acquire_gpu", lambda **kwargs: state.acquired.append(kwargs) or 2)
    monkeypatch.setattr(module, "release_gpu", lambda gpu_id, lease_id: state.released.append((gpu_id, lease_id)))
    monkeypatch.setattr(
        module, "gpu_waiters_present",
        lambda client, **kwargs: state.design_waiting and kwargs == {"schedule_class": "design", "exclude": "lease-1"})
    monkeypatch.setattr(module, "get_redis_client", lambda: state.redis)
    monkeypatch.setattr(module, "_read_line", lambda stream, timeout: stream.readline())

    def _popen(argv, **kwargs):
        state.launches.append((argv, kwargs["env"]))
        return state.processes.pop(0)

    monkeypatch.setattr(module.subprocess, "Popen", _popen)
    monkeypatch.setattr(module.Esm3Engine, "_start_hold_loop", lambda self, stop: None)
    return state


def _ready(*replies: dict) -> FakeProcess:
    greeting = json.dumps({"event": "ready", "device": "cuda:0"})
    return FakeProcess(greeting, [json.dumps(reply) for reply in replies])


def _dying(stderr: list[str]) -> FakeProcess:
    """An engine that greets and exits with code 1 instead of answering."""
    process = _ready()

    def _read() -> str:
        if not process.lines:
            process.exit = 1
        return process.lines.pop(0) if process.lines else ""

    process.stderr = SimpleNamespace(readline=lambda: stderr.pop(0) if stderr else "")
    process.stdout = SimpleNamespace(readline=_read)
    return process


def _not_cancelled(monkeypatch):
    monkeypatch.setattr(module, "get_redis_client", lambda: SimpleNamespace(exists=lambda key: False))


def _unit() -> module.Esm3Engine:
    return module.Esm3Engine("lease-1", idle_release_seconds=600, timeout_seconds=60)


def _run(task_id: str, payload: dict):
    """Run the task body under a request that carries the scheduling headers."""
    task = module.esm3_task
    request = dict(
        args=[payload], id=task_id,
        headers={"vbio_class": "design", "vbio_owner": "user-a"},
        delivery_info={"routing_key": "cap.esm3.default"})
    task.push_request(**request)
    try:
        return task.run(payload)
    finally:
        task.pop_request()


def test_the_task_returns_the_engine_response(rig, monkeypatch):
    rig.processes.append(_ready({"ok": True, "sequences": [{"sequence": "AAAA"}]}))
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    checked = []
    monkeypatch.setattr(
        module, "get_redis_client",
        lambda: SimpleNamespace(exists=lambda key: checked.append(key) or False))

    response = _run("esm3-1", {"mode": "propose", "parent_task_id": "parent-1"})

    assert response == {"ok": True, "sequences": [{"sequence": "AAAA"}]}
    assert checked[:2] == ["task_cancelled:esm3-1", "task_cancelled:parent-1"]


def test_a_cancelled_parent_stops_the_request_before_the_engine_is_used(rig, monkeypatch):
    monkeypatch.setattr(module, "engine", lambda: pytest.fail("the engine must not be touched"))
    cancelled = {"task_cancelled:parent-1"}
    monkeypatch.setattr(
        module, "get_redis_client",
        lambda: SimpleNamespace(exists=lambda key: key in cancelled))

    with pytest.raises(Ignore):
        _run("esm3-2", {"mode": "propose", "parent_task_id": "parent-1"})
    assert rig.acquired == []


def test_an_engine_failure_fails_the_task(rig, monkeypatch):
    rig.processes.append(_ready({"ok": False, "error": "cuda out of memory"}))
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    _not_cancelled(monkeypatch)

    with pytest.raises(RuntimeError, match="cuda out of memory"):
        _run("esm3-3", {"mode": "propose"})


def test_a_failed_start_reports_the_engine_stderr(rig, monkeypatch):
    rig.processes.append(FakeProcess("", [], stderr=[
        "Traceback (most recent call last):\n", "LocalEntryNotFoundError: no snapshot on disk\n"]))
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    _not_cancelled(monkeypatch)

    with pytest.raises(
        RuntimeError,
        match=r"failed to start: Traceback \(most recent call last\): "
              r"LocalEntryNotFoundError: no snapshot on disk$"):
        _run("esm3-4", {"mode": "perplexity"})
    assert rig.released == [(2, "lease-1")]


def test_an_engine_that_exits_mid_request_reports_its_exit(rig, monkeypatch):
    process = _dying(["torch.cuda.OutOfMemoryError: CUDA out of memory\n"])
    rig.processes.append(process)
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    _not_cancelled(monkeypatch)

    with pytest.raises(
        RuntimeError, match=r"exited with code 1: torch\.cuda\.OutOfMemoryError: CUDA out of memory$"):
        _run("esm3-5", {"mode": "perplexity"})
    assert process.killed and rig.released == [(2, "lease-1")]


def test_a_silent_engine_still_reports_the_timeout(rig, monkeypatch):
    rig.processes.append(_ready())
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    _not_cancelled(monkeypatch)

    with pytest.raises(RuntimeError, match="gave no answer within 60s"):
        _run("esm3-6", {"mode": "perplexity"})


def test_an_accessible_gpu_device_raises_no_objection(rig, monkeypatch):
    signals = []
    monkeypatch.setattr(module.os, "kill", lambda pid, sig: signals.append((pid, sig)))
    assert module._gpu_access_error() is None
    assert signals == []


@pytest.mark.parametrize("error", [PermissionError(1, "Operation not permitted"), FileNotFoundError(2, "No such file or directory")])
def test_an_inaccessible_gpu_device_stops_the_engine_and_restarts_the_worker(rig, monkeypatch, error):
    def _denied(path, flags):
        raise error

    signals = []
    monkeypatch.setattr(module.os, "open", _denied)
    monkeypatch.setattr(module.os, "kill", lambda pid, sig: signals.append((pid, sig)))
    rig.processes.append(_ready({"ok": True}))
    unit = _unit()
    monkeypatch.setattr(module, "engine", lambda: unit)
    _not_cancelled(monkeypatch)

    with pytest.raises(RuntimeError, match=rf"{GPU}.*{error.strerror}.*自动重启.*{module.WORKER_RESTART}"):
        _run("esm3-7", {"mode": "propose"})
    assert rig.launches == []
    assert rig.released == [(2, "lease-1")]
    assert signals == [(module.os.getpid(), module.signal.SIGTERM)]
