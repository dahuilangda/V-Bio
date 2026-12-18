"""Queue placement by scheduling class and owner turn."""
from __future__ import annotations

import json

from redis.exceptions import WatchError

from backend.scheduling.capability_router import SCHEDULE_CLASSES
from gpu_manager import get_redis_client

PLACE_ATTEMPTS = 50


def _headers(message: str) -> dict:
    try:
        decoded = json.loads(message)
    except (TypeError, ValueError):
        return {}
    headers = decoded.get("headers") if isinstance(decoded, dict) else None
    return headers if isinstance(headers, dict) else {}


def _lane(message: str, *, class_header: str, owner_header: str) -> tuple[int, str]:
    headers = _headers(message)
    schedule_class = str(headers.get(class_header) or "")
    rank = SCHEDULE_CLASSES.index(schedule_class) if schedule_class in SCHEDULE_CLASSES else len(SCHEDULE_CLASSES) - 1
    return rank, str(headers.get(owner_header) or "")


def fair_order(
    messages: list[str], *, class_header: str, owner_header: str, enqueued_header: str,
) -> list[str]:
    """Messages in the order they should run: class first, then owners take turns, then arrival inside a turn."""
    turns: dict[tuple[int, str], int] = {}
    ranked = []
    for position, message in enumerate(messages):
        lane = _lane(message, class_header=class_header, owner_header=owner_header)
        turns[lane] = turns.get(lane, 0) + 1
        enqueued = float(_headers(message).get(enqueued_header) or position)
        ranked.append((lane[0], turns[lane], enqueued, position, message))
    ranked.sort(key=lambda item: item[:4])
    return [item[4] for item in ranked]


def place_in_turn(
    queue_name: str, *, class_header: str, owner_header: str, enqueued_header: str,
) -> int:
    """Rewrite a queue so that it runs in fair order; returns how many tasks were placed."""
    client = get_redis_client()
    with client.pipeline() as pipe:
        for attempt in range(PLACE_ATTEMPTS):
            try:
                pipe.watch(queue_name)
                stored = list(pipe.lrange(queue_name, 0, -1))
                ordered = fair_order(
                    stored[::-1], class_header=class_header, owner_header=owner_header,
                    enqueued_header=enqueued_header)
                pipe.multi()
                pipe.delete(queue_name)
                if ordered:
                    pipe.rpush(queue_name, *ordered[::-1])
                pipe.execute()
                return len(ordered)
            except WatchError:
                continue
    raise RuntimeError(f"queue {queue_name} kept changing; its tasks stay in arrival order after {PLACE_ATTEMPTS} attempts")
