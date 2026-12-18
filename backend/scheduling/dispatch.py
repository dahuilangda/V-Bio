"""Task dispatch with scheduling metadata shared by every queue."""
from __future__ import annotations

import logging
import time
from typing import Any, Sequence

from backend.scheduling.capability_router import normalize_schedule_class
from backend.scheduling.fair_queue import place_in_turn

logger = logging.getLogger(__name__)
OWNER_HEADER = "vbio_owner"
CLASS_HEADER = "vbio_class"
ENQUEUED_AT_HEADER = "vbio_enqueued_at"


def scheduling_headers(*, owner: str, schedule_class: str) -> dict[str, Any]:
    """Headers that carry the owner and the scheduling class of a task."""
    return {
        OWNER_HEADER: str(owner or ""),
        CLASS_HEADER: normalize_schedule_class(schedule_class),
        ENQUEUED_AT_HEADER: time.time(),
    }


def dispatch_task(
    task: Any,
    *,
    queue: str,
    args: Sequence[Any] | None = None,
    kwargs: dict[str, Any] | None = None,
    task_id: str | None = None,
    owner: str = "",
    schedule_class: str = "prediction",
):
    """Queue one task with its scheduling metadata and place it in turn among the queued tasks."""
    options: dict[str, Any] = {
        "queue": queue,
        "headers": scheduling_headers(owner=owner, schedule_class=schedule_class),
    }
    if task_id:
        options["task_id"] = task_id
    if hasattr(task, "apply_async"):
        result = task.apply_async(args=list(args or ()), kwargs=dict(kwargs or {}), **options)
    else:
        from backend.core.celery_app import celery_app

        result = celery_app.send_task(
            task, args=list(args or ()), kwargs=dict(kwargs or {}), task_id=task_id, **options)
    try:
        place_in_turn(
            queue, class_header=CLASS_HEADER, owner_header=OWNER_HEADER,
            enqueued_header=ENQUEUED_AT_HEADER)
    except Exception as exc:
        logger.error("Task %s is queued on %s but was not placed in turn: %s", result.id, queue, exc)
    return result
