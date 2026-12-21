from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from backend.core import config
from backend.services.task_email import render_notification

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DIGEST_QUEUE = "cap.export.default"


def is_valid_notify_email(value: object) -> bool:
    return isinstance(value, str) and bool(_EMAIL_RE.match(value.strip()))


def _smtp_configured() -> bool:
    return bool(getattr(config, "SMTP_HOST", "") and getattr(config, "SMTP_USER", ""))


_DIGEST_MAX_ROWS = 50


def digest_window_seconds() -> int:
    """Batching window for task emails; 0 = one immediate email per task."""
    return int(getattr(config, "NOTIFY_DIGEST_WINDOW_SECONDS", 900) or 0)


def _event(task_id, state, task_kind, project_id, context):
    return {
        **(context or {}), "task_id": task_id, "state": state, "kind": task_kind,
        "project_id": project_id or "",
        "time": datetime.now(timezone.utc).strftime("%d %b %Y, %H:%M"),
    }


def _enqueue_digest_event(
    *,
    to_email: str,
    task_id: str,
    state: str,
    task_kind: str,
    project_id: str | None,
    context: dict | None = None,
) -> None:
    from backend.core.celery_app import celery_app
    from gpu_manager import get_redis_client

    window = digest_window_seconds()
    event = json.dumps(_event(task_id, state, task_kind, project_id, context))
    client = get_redis_client()
    client.rpush(f"vbio:notify:pending:{to_email}", event)
    claimed = client.set(
        f"vbio:notify:window:{to_email}", "1", ex=window, nx=True)
    if claimed:
        celery_app.send_task(
            "backend.worker.tasks.flush_notification_digest",
            args=[to_email],
            countdown=window,
            queue=_DIGEST_QUEUE,
        )


def flush_notification_digest(to_email: str) -> bool:
    from gpu_manager import get_redis_client

    client = get_redis_client()
    key = f"vbio:notify:pending:{to_email}"
    pipe = client.pipeline(transaction=True)
    pipe.lrange(key, 0, -1)
    pipe.delete(key)
    raw = pipe.execute()[0] or []
    if not raw:
        return True
    events = []
    for row in raw:
        try:
            event = json.loads(row)
            if isinstance(event, dict) and event.get("task_id") and isinstance(event.get("state"), str):
                events.append(event)
        except Exception:
            logger.warning("dropping malformed digest event %r", row)
    if not events:
        return True
    subject, body = render_notification(events, _DIGEST_MAX_ROWS)
    return _send_plain(to_email, subject, body)


def _send_plain(to_email: str, subject: str, body: str) -> bool:
    """SMTP send via the shared dependency-free leaf (see smtp_sender)."""
    from backend.services.smtp_sender import send_plain_smtp
    return send_plain_smtp(to_email, subject, body)


def send_task_notification(
    *,
    to_email: str,
    task_id: str,
    state: str,
    task_kind: str = "job",
    project_id: str | None = None,
    detail: str = "",
    context: dict | None = None,
) -> bool:
    """Record a task terminal event for the recipient."""
    if not is_valid_notify_email(to_email):
        logger.warning("notify_email %r for task %s is malformed; dropped",
                       to_email, task_id)
        return False
    if digest_window_seconds() > 0:
        try:
            _enqueue_digest_event(
                to_email=to_email, task_id=task_id, state=state,
                task_kind=task_kind, project_id=project_id, context=context)
            return True
        except Exception:
            logger.error("digest enqueue failed for %s; sending directly",
                         to_email, exc_info=True)
    return _send_task_email_direct(
        to_email=to_email, task_id=task_id, state=state,
        task_kind=task_kind, project_id=project_id, detail=detail, context=context)


def _send_task_email_direct(
    *,
    to_email: str,
    task_id: str,
    state: str,
    task_kind: str = "job",
    project_id: str | None = None,
    detail: str = "",
    context: dict | None = None,
) -> bool:
    """Send one completion/failure notification."""
    if not _smtp_configured():
        logger.warning(
            "notify_email requested for task %s but SMTP is not configured "
            "(SMTP_HOST/SMTP_USER); notification dropped", task_id)
        return False
    if not is_valid_notify_email(to_email):
        logger.warning("notify_email %r for task %s is malformed; dropped",
                       to_email, task_id)
        return False

    event = _event(task_id, state, task_kind, project_id, context)
    event["detail"] = detail
    subject, body = render_notification([event], _DIGEST_MAX_ROWS)
    return _send_plain(to_email, subject, body)
