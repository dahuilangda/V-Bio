"""Helpers shared by the Celery task modules: progress tracking, cancellation, GPU leasing, runtime container cleanup"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import redis
import requests
from celery.exceptions import Ignore

from backend.core import config
from backend.core.errors import DomainError, UserInputError
from backend.monitoring.event_transport import publish_task_heartbeat, publish_task_status
from backend.runtime.docker_exec import remove_container
from backend.runtime.storage import task_storage
from backend.scheduling.capability_router import (
    capability_schedule_class,
    normalize_schedule_class,
    parse_capability_queue,
)
from backend.scheduling.dispatch import CLASS_HEADER, OWNER_HEADER
from gpu_manager import acquire_gpu

logger = logging.getLogger(__name__)

TRANSIENT_ERRORS = (ConnectionError, TimeoutError, redis.exceptions.ConnectionError)
TASK_STATUS_TTL_SECONDS = 24 * 3600
HEARTBEAT_INTERVAL = 60
MAX_STATUS_DETAILS_CHARS = 4_000
MAX_EXCEPTION_MESSAGE_CHARS = 20_000
MAX_TRACEBACK_CHARS = 40_000
MAX_STDIO_TAIL_CHARS = 12_000
TASK_CANCELLED_KEY_PREFIX = "task_cancelled:"
TASK_CANCELLED_TTL_SECONDS = 24 * 3600
SUBPROCESS_TIMEOUT = int(getattr(config, "PREDICTION_SUBPROCESS_TIMEOUT_SECONDS", 10800) or 10800)
RESULT_UPLOAD_ATTEMPTS = 3
RESULT_UPLOAD_BACKOFF_SECONDS = 5.0


def task_cancelled_key(task_id: str) -> str:
    return f"{TASK_CANCELLED_KEY_PREFIX}{str(task_id or '').strip()}"


def is_task_cancelled(redis_client: Any, task_id: str) -> bool:
    normalized_task_id = str(task_id or "").strip()
    if not normalized_task_id:
        return False
    try:
        return bool(redis_client.exists(task_cancelled_key(normalized_task_id)))
    except Exception as exc:
        logger.warning("Task %s: Failed to read cancellation marker: %s", normalized_task_id, exc)
        return False


def raise_if_task_cancelled(redis_client: Any, task_id: str) -> None:
    if not is_task_cancelled(redis_client, task_id):
        return
    logger.info("Task %s: Cancellation marker found before execution; acking without GPU work.", task_id)
    raise Ignore()


def mark_task_cancelled(redis_client: Any, task_id: str) -> None:
    redis_client.setex(task_cancelled_key(str(task_id)), TASK_CANCELLED_TTL_SECONDS, "cancelled")


def quarantine_result_archive(task_id: str, archive_path: str) -> str:
    try:
        quarantine_root = task_storage().results.quarantine_dir()
        target = os.path.join(str(quarantine_root), f"{task_id}_{os.path.basename(archive_path)}")
        shutil.move(archive_path, target)
        logger.warning(
            f"Task {task_id}: result archive quarantined at {target} after upload failure.")
        return target
    except Exception as exc:
        logger.error(f"Task {task_id}: failed to quarantine result archive: {exc}")
        return ""


def discard_task_workspace(task_id: str, temp_dir: str, archive_path: str, uploaded: bool) -> None:
    if not temp_dir:
        return
    if not uploaded and archive_path and os.path.exists(archive_path):
        quarantine_result_archive(task_id, archive_path)
    try:
        task_storage().scratch.release(Path(temp_dir))
        logger.info(f"Task {task_id}: Cleaned up temporary directory '{temp_dir}'.")
    except OSError as cleanup_exc:
        logger.warning(f"Task {task_id}: temp dir cleanup failed ({cleanup_exc}).")


def truncate_text(value, limit: int, *, prefer_tail: bool = False) -> str:
    """Return a bounded-length string representation for Redis/Celery metadata."""
    text = "" if value is None else str(value).replace("\x00", "")
    if limit <= 0 or len(text) <= limit:
        return text

    marker = f"\n...[truncated {len(text) - limit} chars]...\n"
    if len(marker) >= limit:
        return text[-limit:] if prefer_tail else text[:limit]

    keep = limit - len(marker)
    if prefer_tail:
        return marker + text[-keep:]
    return text[:keep] + marker


def format_subprocess_failure(task_label: str, task_id: str, returncode: int, stderr: str, stdout: str) -> str:
    """Build bounded subprocess failure message to avoid oversized backend payloads."""
    stderr_tail = truncate_text(stderr, MAX_STDIO_TAIL_CHARS, prefer_tail=True)
    stdout_tail = truncate_text(stdout, MAX_STDIO_TAIL_CHARS, prefer_tail=True)
    return (
        f"Subprocess for {task_label} {task_id} failed with exit code {returncode}.\n"
        f"Stderr (tail):\n{stderr_tail}\n"
        f"Stdout (tail):\n{stdout_tail}"
    )


def build_failure_meta(error: Exception) -> dict:
    """Create bounded Celery FAILURE meta payload."""
    return {
        'exc_type': type(error).__name__,
        'exc_message': truncate_text(error, MAX_EXCEPTION_MESSAGE_CHARS),
        'traceback': truncate_text(traceback.format_exc(), MAX_TRACEBACK_CHARS),
    }


class TaskProgressTracker:
    def __init__(self, task_id, redis_client):
        self.task_id = task_id
        self.redis_client = redis_client
        self.heartbeat_key = f"task_heartbeat:{task_id}"
        self.status_key = f"task_status:{task_id}"
        self.process_key = f"task_process:{task_id}"
        self._stop_event = threading.Event()
        self._heartbeat_thread = None

    def start_heartbeat(self):
        self._stop_event.clear()
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_worker, daemon=True)
        self._heartbeat_thread.start()
        logger.info(f"Task {self.task_id}: Started heartbeat monitoring")

    def stop_heartbeat(self, *, clear_status: bool = False):
        self._stop_event.set()
        if self._heartbeat_thread and self._heartbeat_thread.is_alive():
            self._heartbeat_thread.join(timeout=5)
        try:
            self.redis_client.delete(self.heartbeat_key)
            self.redis_client.delete(self.process_key)
            if clear_status:
                self.redis_client.delete(self.status_key)
        except Exception as e:
            logger.warning(f"Failed to cleanup Redis keys for task {self.task_id}: {e}")

    def _heartbeat_worker(self):
        consecutive_failures = 0
        while not self._stop_event.is_set():
            try:
                current_time = datetime.now(timezone.utc).isoformat()
                self.redis_client.setex(self.heartbeat_key, HEARTBEAT_INTERVAL * 2, current_time)
                publish_task_heartbeat(self.redis_client, task_id=self.task_id)
                consecutive_failures = 0
                self._stop_event.wait(HEARTBEAT_INTERVAL)
            except Exception as e:
                consecutive_failures += 1
                logger.error(
                    f"Heartbeat error for task {self.task_id} (consecutive failures: {consecutive_failures}): {e}"
                )
                if self._stop_event.is_set() or consecutive_failures >= 30:
                    break
                self._stop_event.wait(min(HEARTBEAT_INTERVAL, 5 * consecutive_failures))

    def update_status(self, status, details=None, payload: Optional[dict] = None):
        try:
            status_data = {
                "status": status,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "details": truncate_text(details, MAX_STATUS_DETAILS_CHARS)
            }
            if isinstance(payload, dict) and payload:
                status_data["payload"] = payload
            self.redis_client.setex(self.status_key, TASK_STATUS_TTL_SECONDS, json.dumps(status_data))

            publish_task_status(
                self.redis_client,
                task_id=self.task_id,
                status=status,
                details_text=status_data["details"],
                details=payload,
            )
            logger.info(f"Task {self.task_id}: Status updated to {status}")
        except Exception as e:
            logger.error(f"Failed to update status for task {self.task_id}: {e}")

    def register_process(self, pid):
        try:
            pgid = None
            try:
                pgid = os.getpgid(pid)
            except Exception:
                pgid = None
            process_data = {
                "pid": pid,
                "pgid": pgid,
                "start_time": datetime.now(timezone.utc).isoformat()
            }
            self.redis_client.setex(self.process_key, 3600, json.dumps(process_data))
            logger.info(f"Task {self.task_id}: Registered process {pid}")
        except Exception as e:
            logger.error(f"Failed to register process for task {self.task_id}: {e}")


def terminate_task_containers_by_task_id(task_id: str) -> None:
    """Best-effort cleanup of runtime containers tied to a task (guards
    against orphaned `docker run` containers when upper-level subprocesses
    are killed)."""
    task_token = str(task_id or "").strip()
    if not task_token:
        return
    try:
        query = subprocess.run(
            ["docker", "ps", "-aq", "--filter", f"label=boltz.task_id={task_token}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            check=False, timeout=30,)
        container_ids = [line.strip() for line in str(query.stdout or "").splitlines() if line.strip()]
        for container_id in container_ids:
            remove_container(container_id)
        if container_ids:
            logger.info(
                "Task %s: Force-cleaned runtime containers by label: %s",
                task_token,
                ", ".join(container_ids),
            )
    except Exception as exc:
        logger.debug("Task %s: Failed to cleanup runtime containers by label: %s", task_token, exc)


@dataclass(frozen=True)
class TaskSchedule:
    """Where a running task was routed and how it ranks when a GPU is handed out."""
    capability: str
    priority: str
    schedule_class: str
    owner: str


def task_schedule(task) -> TaskSchedule:
    """Capability and lane from the routing key; scheduling class and owner from the task headers."""
    capability, priority = "", "default"
    try:
        request = getattr(task, "request", None)
        routing_key = str((getattr(request, "delivery_info", None) or {}).get("routing_key") or "")
        parsed = parse_capability_queue(routing_key)
        if parsed:
            capability, priority = parsed[0], (parsed[1] or "default")
    except Exception as exc:
        logger.debug('routing key of the task could not be read: %s', exc)
    headers = getattr(getattr(task, "request", None), "headers", None) or {}
    schedule_class = headers.get(CLASS_HEADER) or capability_schedule_class(capability, priority)
    return TaskSchedule(
        capability=capability,
        priority=priority,
        schedule_class=normalize_schedule_class(schedule_class),
        owner=str(headers.get(OWNER_HEADER) or ""),
    )


def acquire_gpu_for_task(task, *, task_id: str, timeout: int = 0, cancel_check=None) -> int:
    """Lease a pooled GPU for a running task under its scheduling class and owner."""
    schedule = task_schedule(task)
    return acquire_gpu(
        task_id=task_id, timeout=timeout, schedule_class=schedule.schedule_class,
        owner=schedule.owner, cancel_check=cancel_check)


class SubprocessHardTimeout(DomainError, RuntimeError):
    """A subprocess exceeded its deadline: terminal, never retried."""


def kill_process_group(process: subprocess.Popen, grace_seconds: int = 30) -> tuple[str, str]:
    """SIGKILL the whole process group and drain the pipes (grandchildren
    inherit stdio; killing only the direct child leaves communicate hanging)."""
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            process.kill()
        except ProcessLookupError:
            pass
    try:
        return process.communicate(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        return "", ""


def stream_process_output(
    process: subprocess.Popen,
    on_line,
    *,
    timeout_seconds: Optional[int] = None,
    poll_interval: float = 5.0,
    on_poll=None,
) -> None:
    import queue as _queue
    import threading as _threading
    import time as _time

    assert process.stdout is not None
    deadline = (_time.time() + timeout_seconds) if timeout_seconds else None
    lines: "_queue.Queue" = _queue.Queue()

    def _pump() -> None:
        try:
            for raw in process.stdout:
                lines.put(raw)
        finally:
            lines.put(None)

    reader = _threading.Thread(target=_pump, daemon=True)
    reader.start()
    while True:
        try:
            line = lines.get(timeout=poll_interval)
        except _queue.Empty:
            line = None
            if on_poll is not None:
                on_poll()
        if deadline is not None and _time.time() > deadline:
            raise SubprocessHardTimeout(
                f"subprocess exceeded {timeout_seconds}s without completing.")
        if line is None:
            if not reader.is_alive():
                break
            continue
        on_line(line.rstrip())


class ResultUploadError(DomainError):
    """All upload attempts failed."""


def _archive_persisted_on_central_api(task_id: str, filename: str) -> bool:
    response = requests.get(
        f"{config.CENTRAL_API_URL}/status/{task_id}",
        headers={'X-API-Token': config.VBIO_API_TOKEN},
        timeout=(10, 60),
    )
    response.raise_for_status()
    info = response.json().get('info')
    return isinstance(info, dict) and info.get('result_file') == filename


def upload_result_to_central_api(task_id: str, local_file_path: str, filename: str) -> dict:
    """Uploads a local file to the centralized API server — the only delivery path for a finished GPU run's results."""
    upload_url = f"{config.CENTRAL_API_URL}/upload_result/{task_id}"
    headers = {'X-API-Token': config.VBIO_API_TOKEN}
    logger.info(f"Task {task_id}: Starting upload from '{local_file_path}' to '{upload_url}'.")

    last_error: Optional[Exception] = None
    for attempt in range(1, RESULT_UPLOAD_ATTEMPTS + 1):
        try:
            with open(local_file_path, 'rb') as f:
                files = {'file': (filename, f)}
                response = requests.post(
                    upload_url,
                    files=files,
                    headers=headers,
                    timeout=(10, 300)
                )
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError:
                payload = {'status_code': response.status_code, 'text': (response.text or '')[:200]}
            logger.info(
                f"Task {task_id}: Results uploaded successfully (attempt {attempt}). Server response: {payload}"
            )
            return payload
        except requests.exceptions.HTTPError as exc:
            status_code = exc.response.status_code if exc.response is not None else 0
            if 400 <= status_code < 500 and status_code != 429:
                raise ResultUploadError(
                    f"Upload rejected with HTTP {status_code} for task {task_id}: {exc}"
                ) from exc
            last_error = exc
        except requests.exceptions.RequestException as exc:
            last_error = exc
        if attempt < RESULT_UPLOAD_ATTEMPTS:
            delay = RESULT_UPLOAD_BACKOFF_SECONDS * (2 ** (attempt - 1))
            logger.warning(
                f"Task {task_id}: Upload attempt {attempt}/{RESULT_UPLOAD_ATTEMPTS} failed "
                f"({last_error}); retrying in {delay:.0f}s."
            )
            time.sleep(delay)
    try:
        if _archive_persisted_on_central_api(task_id, filename):
            logger.warning(
                f"Task {task_id}: upload went unacknowledged ({last_error}) but the central "
                f"API already holds '{filename}'; treating the result as delivered.")
            return {'status_code': 200, 'result_file': filename, 'confirmed_after_retry': True}
    except (requests.exceptions.RequestException, ValueError) as confirm_exc:
        last_error = confirm_exc
    raise ResultUploadError(
        f"All {RESULT_UPLOAD_ATTEMPTS} upload attempts failed for task {task_id}: {last_error}"
    ) from last_error


def _failure_reason(error: Exception | None) -> str:
    if isinstance(error, ResultUploadError):
        return "upload"
    if isinstance(error, UserInputError):
        return "input"
    if isinstance(error, (SubprocessHardTimeout, subprocess.TimeoutExpired)) or isinstance(
        error.__cause__ if error else None, subprocess.TimeoutExpired
    ):
        return "timeout"
    if isinstance(error, TRANSIENT_ERRORS):
        return "connection"
    return ""


def notify_task_terminal(
    args: dict, task_id: str, state: str, kind: str, *,
    started: float | None = None, error: Exception | None = None,
) -> None:
    """Optional completion email (notify_email at submit)."""
    email = str(args.get("notify_email") or "").strip()
    if not email:
        return
    try:
        from backend.services.mailer import send_task_notification
        from backend.services.task_email import describe_run
        context = {**(args.get("notify_context") or {}), **describe_run(args, kind)}
        if started is not None:
            context["elapsed"] = max(1, round(time.monotonic() - started))
        if isinstance(args.get("seed"), int):
            context["seed"] = args["seed"]
        if error is not None:
            context["reason"] = _failure_reason(error)
        send_task_notification(
            to_email=email,
            task_id=task_id,
            state=state,
            task_kind=kind,
            context=context,
            project_id=str(args.get("project_id") or "") or None,
        )
    except Exception:
        logger.error("notification dispatch failed for task %s", task_id,
                     exc_info=True)
