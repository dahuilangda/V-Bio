"""SSE streaming for the Copilot planner — live progress for a single turn."""

from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from typing import List, Any, Callable, Dict, Iterator

from management_api.copilot_error import safe_error_message

LOGGER = logging.getLogger(__name__)

_STREAM_SENTINEL = object()


def sse_frame(event: str, data: Any) -> str:
    """One SSE frame, following the project's monitor-stream wire convention."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
    return f"event: {event}\ndata: {payload}\n\n"


_STEERING_MAX_ENTRIES = 5
_steering_lock = threading.Lock()
_steering_queues: Dict[str, "queue.Queue[str]"] = {}


def submit_follow_up(turn_key: str, text: str) -> bool:
    """Queue work for AFTER the in-flight turn would otherwise stop (pi follow-ups)."""
    key = str(turn_key or "").strip() + _FOLLOWUP_SUFFIX
    payload = str(text or "").strip()
    if not turn_key or not payload:
        return False
    with _steering_lock:
        q = _steering_queues.get(key)
        if q is None:
            return False
        if q.qsize() >= _STEERING_MAX_ENTRIES:
            return False
        q.put(payload)
        return True


def _register_steering(turn_key: str) -> "queue.Queue[str]":
    return register_steering(turn_key)


_abort_lock = threading.Lock()
_abort_events: Dict[str, threading.Event] = {}


def register_abort_event(turn_key: str, event: threading.Event) -> None:
    key = str(turn_key or "").strip()
    if not key:
        return
    with _abort_lock:
        _abort_events[key] = event


def request_abort(turn_key: str) -> bool:
    """Signal the named in-flight turn to stop."""
    key = str(turn_key or "").strip()
    with _abort_lock:
        event = _abort_events.get(key)
    if event is None:
        return False
    event.set()
    return True


def _unregister_abort_event(turn_key: str) -> None:
    with _abort_lock:
        _abort_events.pop(str(turn_key or "").strip(), None)


_FOLLOWUP_SUFFIX = "::followup"


def submit_steering(turn_key: str, text: str) -> bool:
    """Queue one interjection for the named in-flight turn."""
    key = str(turn_key or "").strip()
    if key.endswith(_FOLLOWUP_SUFFIX):
        return False
    payload = str(text or "").strip()
    if not key or not payload:
        return False
    with _steering_lock:
        q = _steering_queues.get(key)
        if q is None:
            return False
        if q.qsize() >= _STEERING_MAX_ENTRIES:
            return False
        q.put(payload)
        return True


def register_steering(turn_key: str) -> "queue.Queue[str]":
    """Idempotent: the endpoint registers eagerly, the generator re-registers on first run —
    both must land on the SAME queue or early steers would be lost."""
    with _steering_lock:
        q = _steering_queues.get(turn_key)
        if q is None:
            q = queue.Queue()
            _steering_queues[turn_key] = q
        return q


def registry_key_for(user_id: str, turn_key: str) -> str:
    """steering/abort 注册键唯一命名规则（两侧必须一致）。"""
    user = str(user_id or "").strip()
    key = str(turn_key or "").strip()
    return f"{user}::{key}" if user else key


def _unregister_steering(turn_key: str) -> None:
    with _steering_lock:
        _steering_queues.pop(turn_key, None)


def copilot_event_stream(
    plan: Callable[[Callable[[Dict[str, Any]], None], threading.Event], Dict[str, Any]],
    *,
    keepalive_seconds: float = 15.0,
    turn_key: str = "",
    user_id: str = "",
) -> Iterator[str]:
    """Run a blocking planner call in a worker thread, streaming its trace steps as SSE frames."""
    event_queue: "queue.Queue[Any]" = queue.Queue()
    abort = threading.Event()
    server_signed_key = not str(turn_key or "").strip()
    if server_signed_key:
        turn_key = f"turn-{uuid.uuid4().hex}"
    registry_key = registry_key_for(user_id, turn_key)
    if turn_key:
        register_abort_event(registry_key, abort)
    steering_queue = register_steering(registry_key) if turn_key else None
    followup_registry_key = f"{registry_key}{_FOLLOWUP_SUFFIX}"
    followup_queue = register_steering(followup_registry_key) if turn_key else None

    def on_step(step: Dict[str, Any]) -> None:
        event_queue.put(("trace", step))

    def drain_steering() -> List[str]:
        if steering_queue is None:
            return []
        drained: List[str] = []
        while True:
            try:
                drained.append(steering_queue.get_nowait())
            except queue.Empty:
                return drained


    def drain_follow_ups() -> List[str]:
        if followup_queue is None:
            return []
        drained: List[str] = []
        while True:
            try:
                drained.append(followup_queue.get_nowait())
            except queue.Empty:
                return drained

    def worker() -> None:
        try:
            result = plan(on_step, abort, drain_steering, drain_follow_ups)
            event_queue.put(("result", result))
        except Exception as exc:
            LOGGER.exception("Copilot stream planner failed")
            event_queue.put((
                "error",
                {"error": safe_error_message(exc, default_msg="Copilot turn failed.")},
            ))
        finally:
            event_queue.put(_STREAM_SENTINEL)

    thread = threading.Thread(target=worker, name="vbio-copilot-stream", daemon=True)
    thread.start()

    try:
        if server_signed_key:
            yield sse_frame("control", {"turn_key": turn_key})
        while True:
            try:
                item = event_queue.get(timeout=keepalive_seconds)
            except queue.Empty:
                yield ": keepalive\n\n"
                continue
            if item is _STREAM_SENTINEL:
                return
            kind, data = item
            yield sse_frame(kind, data)
    finally:
        abort.set()
        if turn_key:
            _unregister_steering(registry_key)
            _unregister_steering(followup_registry_key)
            _unregister_abort_event(registry_key)
