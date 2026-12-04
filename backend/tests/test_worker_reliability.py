from __future__ import annotations

import subprocess
import sys
import time
from unittest import mock

import pytest

from backend.worker import task_support
from backend.worker import tasks as worker_tasks


def test_stream_process_output_times_out_silent_subprocess():
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        started = time.monotonic()
        with pytest.raises(task_support.SubprocessHardTimeout):
            task_support.stream_process_output(
                proc,
                on_line=lambda line: None,
                timeout_seconds=0.3,
                poll_interval=0.05,
            )
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
    finally:
        proc.kill()
        proc.wait(timeout=5)


def test_task_progress_tracker_stops_immediately_and_writes_utc_timestamps():
    saved = {}

    class FakeRedis:
        def setex(self, key, ttl, value):
            saved[key] = value

        def delete(self, key):
            saved.pop(key, None)

        def xadd(self, *a, **k):
            return b"1-0"

    tracker = task_support.TaskProgressTracker("t-hb", FakeRedis())
    tracker.start_heartbeat()
    time.sleep(0.05)
    started = time.monotonic()
    tracker.stop_heartbeat()
    assert time.monotonic() - started < 1.0
    assert not tracker._heartbeat_thread.is_alive()

    tracker.update_status("completed", "ok")
    assert "+00:00" in saved["task_status:t-hb"]


def test_predict_task_early_exception_does_not_raise_unbound_local(monkeypatch):
    monkeypatch.setattr(worker_tasks, "get_redis_client", mock.Mock(side_effect=RuntimeError("redis down")))
    monkeypatch.setattr(worker_tasks, "terminate_task_containers_by_task_id", lambda *a, **k: None)
    monkeypatch.setattr(worker_tasks, "notify_task_terminal", lambda *a, **k: None)
    monkeypatch.setattr(worker_tasks.predict_task, "update_state", lambda *a, **k: None)

    with pytest.raises(RuntimeError, match="redis down"):
        worker_tasks.predict_task.run({"yaml_content": "sequences: []"})
