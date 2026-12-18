"""Queue placement by scheduling class and owner turn."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from redis.exceptions import WatchError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.scheduling import fair_queue  # noqa: E402
from backend.scheduling.dispatch import CLASS_HEADER, ENQUEUED_AT_HEADER, OWNER_HEADER  # noqa: E402
from backend.tests.fake_redis import FakePipeline, FakeRedis  # noqa: E402

QUEUE = "cap.protenix.default"
HEADERS = dict(class_header=CLASS_HEADER, owner_header=OWNER_HEADER, enqueued_header=ENQUEUED_AT_HEADER)


def _message(task: str, owner: str = "", schedule_class: str = "prediction", enqueued: float = 0.0) -> str:
    return json.dumps({
        "body": task,
        "headers": {OWNER_HEADER: owner, CLASS_HEADER: schedule_class, ENQUEUED_AT_HEADER: enqueued},
    })


def _task(message: str) -> str:
    return json.loads(message)["body"] if message.startswith("{") else message


@pytest.fixture()
def queue(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(fair_queue, "get_redis_client", lambda: fake)
    return fake


def test_design_runs_first_and_owners_take_turns_inside_a_class():
    arrival = [
        _message("a1", "user-a", enqueued=1), _message("a2", "user-a", enqueued=2),
        _message("b1", "user-b", enqueued=3), _message("a3", "user-a", enqueued=4),
        _message("d1", "user-c", "design", 5), _message("b2", "user-b", enqueued=6),
    ]
    ordered = fair_queue.fair_order(arrival, **HEADERS)
    assert [_task(item) for item in ordered] == ["d1", "a1", "b1", "a2", "b2", "a3"]


def test_an_explicit_high_class_task_runs_before_design():
    arrival = [_message("p1", "user-a", enqueued=1), _message("d1", "user-b", "design", 2),
               _message("h1", "user-c", "high", 3)]
    ordered = fair_queue.fair_order(arrival, **HEADERS)
    assert [_task(item) for item in ordered] == ["h1", "d1", "p1"]


def test_messages_without_scheduling_headers_keep_their_order_after_the_others():
    arrival = [_message("p1", "user-a", enqueued=1), "legacy-1", "legacy-2"]
    ordered = fair_queue.fair_order(arrival, **HEADERS)
    assert ordered == [arrival[0], "legacy-1", "legacy-2"]


def test_placement_makes_the_next_consumed_message_the_first_of_the_fair_order(queue):
    for task, owner, enqueued in (("a1", "user-a", 1), ("a2", "user-a", 2), ("a3", "user-a", 3), ("b1", "user-b", 4)):
        queue.lpush(QUEUE, _message(task, owner, enqueued=enqueued))

    assert fair_queue.place_in_turn(QUEUE, **HEADERS) == 4

    consumed = []
    while (item := queue.blpop(QUEUE)) is not None:
        consumed.append(_task(item[1]))
    assert consumed == ["a1", "b1", "a2", "a3"]


def test_placement_retries_when_a_worker_takes_a_task_meanwhile(queue, monkeypatch):
    for task, owner in (("a1", "user-a"), ("a2", "user-a"), ("b1", "user-b")):
        queue.lpush(QUEUE, _message(task, owner))
    attempts = {"n": 0}
    execute = FakePipeline.execute

    def _contended_execute(self):
        attempts["n"] += 1
        if attempts["n"] == 1:
            queue.blpop(QUEUE)
        return execute(self)

    monkeypatch.setattr(FakePipeline, "execute", _contended_execute)

    assert fair_queue.place_in_turn(QUEUE, **HEADERS) == 2
    assert attempts["n"] == 2
    consumed = []
    while (item := queue.blpop(QUEUE)) is not None:
        consumed.append(_task(item[1]))
    assert consumed == ["a2", "b1"]


def test_placement_reports_when_the_queue_never_stops_changing(queue, monkeypatch):
    message = _message("a1", "user-a")
    queue.lpush(QUEUE, message)
    monkeypatch.setattr(fair_queue, "PLACE_ATTEMPTS", 3)

    def _execute(self):
        raise WatchError()

    monkeypatch.setattr(FakePipeline, "execute", _execute)
    with pytest.raises(RuntimeError, match="arrival order"):
        fair_queue.place_in_turn(QUEUE, **HEADERS)
    assert queue.lrange(QUEUE, 0, -1) == [message]
