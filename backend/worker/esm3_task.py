"""ESM3 requests as a pooled GPU capability."""
from __future__ import annotations

import atexit
import json
import os
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from backend.core import config
from backend.core.celery_app import celery_app
from backend.worker.task_support import (
    TaskSchedule,
    raise_if_task_cancelled,
    task_schedule,
)
from gpu_manager import acquire_gpu, get_redis_client, gpu_waiters_present, release_gpu

ESM3_TASK_NAME = "backend.worker.tasks.esm3_task"
REPO_ROOT = Path(__file__).resolve().parents[2]
ENGINE_SCRIPT = REPO_ROOT / "capabilities/peptide_lm/peplm/integrate/_esm3_gpu_worker.py"
HEARTBEAT_INTERVAL_SECONDS = 30.0
HEARTBEAT_TTL_SECONDS = 60
HOLD_CHECK_INTERVAL_SECONDS = 2.0
STDERR_TAIL_LINES = 40
STDERR_TAIL_CHARS = 600
PUMP_DRAIN_SECONDS = 5.0
GPU_DEVICE = Path("/dev/nvidiactl")
WORKER_RESTART = "bash backend/run.sh restart esm3"


def _read_line(stream, timeout: float) -> str:
    """The next line of a stream, or an empty string when nothing arrives within the timeout."""
    with selectors.DefaultSelector() as selector:
        selector.register(stream, selectors.EVENT_READ)
        if not selector.select(timeout):
            return ""
    return stream.readline()


def _pump_stderr(stream, tail: deque[str]) -> None:
    for line in iter(stream.readline, ""):
        tail.append(line)
        sys.stderr.write(line)
        sys.stderr.flush()


def _stop(process: subprocess.Popen) -> None:
    try:
        process.kill()
        process.wait(timeout=10)
    except Exception:
        pass


def _gpu_access_error() -> str | None:
    try:
        descriptor = os.open(GPU_DEVICE, os.O_RDWR)
    except OSError as exc:
        os.kill(os.getpid(), signal.SIGTERM)
        return (f"ESM3 worker 容器无法访问 GPU 设备 {GPU_DEVICE}（{exc.strerror}），"
                f"通常发生在宿主机 Docker 守护进程重启之后。worker 将自动重启；"
                f"未恢复时执行 {WORKER_RESTART}。")
    os.close(descriptor)
    return None


class Esm3Engine:
    """One leased GPU and one warm model process, held between the requests of a design run."""

    def __init__(self, lease_id: str, *, idle_release_seconds: float, timeout_seconds: float) -> None:
        self._lease_id = lease_id
        self._idle_release_seconds = idle_release_seconds
        self._timeout_seconds = timeout_seconds
        self._heartbeat_key = f"task_heartbeat:{lease_id}"
        self._lock = threading.RLock()
        self._process: subprocess.Popen | None = None
        self._gpu_id: int | None = None
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._pump: threading.Thread | None = None
        self._last_request_at = 0.0
        self._hold_stop = threading.Event()

    @property
    def gpu_id(self) -> int | None:
        return self._gpu_id

    def request(
        self, payload: dict, schedule: TaskSchedule, *, cancel_check: Callable[[], None],
    ) -> dict:
        """Serve one request on the leased GPU, leasing it first when the engine is cold."""
        with self._lock:
            self._ensure_process(schedule, cancel_check)
            try:
                response = self._roundtrip(payload)
            except Exception:
                self._release()
                raise
            self._last_request_at = time.time()
            return response

    def release_if_due(self) -> None:
        """Give the GPU back once a design task waits for it or the engine has been idle long enough."""
        with self._lock:
            if self._gpu_id is None:
                return
            design_waiting = gpu_waiters_present(
                get_redis_client(), schedule_class="design", exclude=self._lease_id)
            idle_for = time.time() - self._last_request_at
            if design_waiting or idle_for >= self._idle_release_seconds:
                self._release()

    def shutdown(self) -> None:
        with self._lock:
            self._release()

    def _ensure_process(
        self, schedule: TaskSchedule, cancel_check: Callable[[], None],
    ) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        self._release()
        gpu_id = acquire_gpu(
            task_id=self._lease_id, schedule_class=schedule.schedule_class,
            owner=schedule.owner, cancel_check=cancel_check)
        self._gpu_id = gpu_id
        try:
            self._process = self._start_process(gpu_id)
            self._last_request_at = time.time()
            self._beat()
            self._hold_stop = threading.Event()
            self._start_hold_loop(self._hold_stop)
        except Exception:
            self._release()
            raise

    def _start_process(self, gpu_id: int) -> subprocess.Popen:
        inaccessible = _gpu_access_error()
        if inaccessible:
            raise RuntimeError(inaccessible)
        env = dict(
            os.environ,
            CUDA_VISIBLE_DEVICES=str(gpu_id),
            PYTHONUNBUFFERED="1",
            PYTHONPATH=os.pathsep.join(
                part for part in (str(REPO_ROOT), os.environ.get("PYTHONPATH")) if part),
        )
        process = subprocess.Popen(
            [sys.executable, str(ENGINE_SCRIPT)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env)
        self._stderr_tail = deque(maxlen=STDERR_TAIL_LINES)
        self._pump = threading.Thread(
            target=_pump_stderr, args=(process.stderr, self._stderr_tail), daemon=True)
        self._pump.start()
        ready = _read_line(process.stdout, self._timeout_seconds)
        try:
            greeted = json.loads(ready).get("event") == "ready"
        except (json.JSONDecodeError, AttributeError):
            greeted = False
        if not greeted:
            _stop(process)
            raise RuntimeError(f"ESM3 engine failed to start: {self._diagnosis(ready)}")
        return process

    def _roundtrip(self, payload: dict) -> dict:
        process = self._process
        try:
            process.stdin.write(json.dumps(payload) + "\n")
            process.stdin.flush()
            line = _read_line(process.stdout, self._timeout_seconds)
        except (BrokenPipeError, ValueError) as exc:
            raise RuntimeError(f"ESM3 engine process is gone: {exc}") from exc
        if not line:
            exit_code = process.poll()
            if exit_code is None:
                raise RuntimeError(
                    f"ESM3 engine gave no answer within {int(self._timeout_seconds)}s")
            raise RuntimeError(f"ESM3 engine exited with code {exit_code}: {self._diagnosis()}")
        return json.loads(line)

    def _diagnosis(self, output: str = "") -> str:
        self._pump.join(timeout=PUMP_DRAIN_SECONDS)
        return self._stderr_tail_text() or output.strip() or "no output"

    def _stderr_tail_text(self) -> str:
        return " ".join("".join(self._stderr_tail).split())[-STDERR_TAIL_CHARS:]

    def _release(self) -> None:
        process, gpu_id = self._process, self._gpu_id
        self._process, self._gpu_id = None, None
        self._hold_stop.set()
        if process is not None:
            _stop(process)
        if gpu_id is None:
            return
        try:
            release_gpu(gpu_id, self._lease_id)
        finally:
            try:
                get_redis_client().delete(self._heartbeat_key)
            except Exception:
                pass

    def _beat(self) -> None:
        try:
            get_redis_client().set(self._heartbeat_key, "alive", ex=HEARTBEAT_TTL_SECONDS)
        except Exception:
            pass

    def _start_hold_loop(self, stop: threading.Event) -> None:
        threading.Thread(target=self._hold_loop, args=(stop,), daemon=True).start()

    def _hold_loop(self, stop: threading.Event) -> None:
        next_beat = time.monotonic() + HEARTBEAT_INTERVAL_SECONDS
        while not stop.wait(HOLD_CHECK_INTERVAL_SECONDS):
            if self._gpu_id is None:
                return
            if time.monotonic() >= next_beat:
                self._beat()
                next_beat = time.monotonic() + HEARTBEAT_INTERVAL_SECONDS
            self.release_if_due()


_ENGINE: Esm3Engine | None = None
_ENGINE_LOCK = threading.Lock()


def engine() -> Esm3Engine:
    """The engine of this worker process, created on first use."""
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None:
            _ENGINE = Esm3Engine(
                f"esm3@{socket.gethostname()}-{os.getpid()}",
                idle_release_seconds=float(config.ESM3_IDLE_RELEASE_SECONDS),
                timeout_seconds=float(config.ESM3_TASK_TIMEOUT_SECONDS))
            atexit.register(_ENGINE.shutdown)
        return _ENGINE


@celery_app.task(bind=True, name=ESM3_TASK_NAME, acks_late=False)
def esm3_task(self, payload: dict) -> dict:
    """Run one ESM3 request on the leased GPU of this worker."""
    redis_client = get_redis_client()
    task_id = str(self.request.id)
    parent_id = str(payload.get("parent_task_id") or "")

    def _cancel_check() -> None:
        raise_if_task_cancelled(redis_client, task_id)
        if parent_id:
            raise_if_task_cancelled(redis_client, parent_id)

    _cancel_check()
    response = engine().request(payload, task_schedule(self), cancel_check=_cancel_check)
    if not response.get("ok"):
        raise RuntimeError(str(response.get("error") or "ESM3 request failed"))
    return response
