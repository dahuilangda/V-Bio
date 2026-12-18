"""Task dispatch carries the owner and the scheduling class and places the task in turn."""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.core import celery_app as celery_module  # noqa: E402
from backend.scheduling import dispatch  # noqa: E402
from backend.scheduling.capability_router import (  # noqa: E402
    build_capability_queue,
    capability_schedule_class,
    list_known_queues,
)

QUEUE = "cap.protenix.default"
PLACEMENT_HEADERS = {
    "class_header": dispatch.CLASS_HEADER,
    "owner_header": dispatch.OWNER_HEADER,
    "enqueued_header": dispatch.ENQUEUED_AT_HEADER,
}


def _dispatch(monkeypatch, **overrides):
    sent = SimpleNamespace(id="task-1")
    task = mock.Mock(**{"apply_async.return_value": sent})
    placed = mock.Mock(return_value=1)
    monkeypatch.setattr(dispatch, "place_in_turn", placed)
    options = {"args": [{"a": 1}], "queue": QUEUE, "owner": "user-a", "schedule_class": "design", **overrides}
    result = dispatch.dispatch_task(task, **options)
    return task, sent, placed, result


def test_a_registered_task_is_sent_with_scheduling_headers_and_then_placed(monkeypatch):
    task, sent, placed, result = _dispatch(monkeypatch)
    assert result is sent
    options = task.apply_async.call_args.kwargs
    assert (options["queue"], options["args"], options["kwargs"]) == (QUEUE, [{"a": 1}], {})
    headers = options["headers"]
    assert (headers[dispatch.OWNER_HEADER], headers[dispatch.CLASS_HEADER]) == ("user-a", "design")
    assert isinstance(headers[dispatch.ENQUEUED_AT_HEADER], float)
    assert placed.call_args.args == (QUEUE,)
    assert placed.call_args.kwargs == PLACEMENT_HEADERS


def test_a_given_task_id_is_kept(monkeypatch):
    task, _sent, _placed, _result = _dispatch(monkeypatch, task_id="export-1")
    assert task.apply_async.call_args.kwargs["task_id"] == "export-1"


def test_an_unknown_scheduling_class_is_sent_as_prediction(monkeypatch):
    task, _sent, _placed, _result = _dispatch(monkeypatch, schedule_class="whatever")
    assert task.apply_async.call_args.kwargs["headers"][dispatch.CLASS_HEADER] == "prediction"


def test_a_task_known_by_name_is_sent_through_the_app(monkeypatch):
    send_task = mock.Mock(return_value=SimpleNamespace(id="task-2"))
    monkeypatch.setattr(celery_module.celery_app, "send_task", send_task)
    placed = mock.Mock(return_value=1)
    monkeypatch.setattr(dispatch, "place_in_turn", placed)

    result = dispatch.dispatch_task(
        "backend.worker.tasks.esm3_task", args=[{"mode": "propose"}], queue="cap.esm3.default",
        owner="user-a", schedule_class="design")

    assert result.id == "task-2"
    assert send_task.call_args.args[0] == "backend.worker.tasks.esm3_task"
    options = send_task.call_args.kwargs
    assert (options["args"], options["kwargs"], options["queue"]) == ([{"mode": "propose"}], {}, "cap.esm3.default")
    assert options["headers"][dispatch.CLASS_HEADER] == "design"
    assert placed.call_args.args == ("cap.esm3.default",)
    assert placed.call_args.kwargs == PLACEMENT_HEADERS


def test_a_task_stays_queued_when_it_cannot_be_placed(monkeypatch, caplog):
    task = mock.Mock(**{"apply_async.return_value": SimpleNamespace(id="task-3")})
    monkeypatch.setattr(dispatch, "place_in_turn", mock.Mock(side_effect=RuntimeError("queue kept changing")))
    with caplog.at_level(logging.ERROR, logger="backend.scheduling.dispatch"):
        result = dispatch.dispatch_task(task, queue=QUEUE, owner="user-a")
    assert result.id == "task-3"
    task.apply_async.assert_called_once()
    assert "task-3" in caplog.text and QUEUE in caplog.text


def test_design_capabilities_take_the_design_class_unless_asked_higher():
    for capability in ("esm3", "rfd4", "peptide_design", "lead_opt"):
        assert capability_schedule_class(capability, "default") == "design"
        assert capability_schedule_class(capability, "high") == "high"
    for capability in ("boltz2", "protenix", "boltz2score", "alphafold3", "nesso", "esmfold2", "mol1", "export"):
        assert capability_schedule_class(capability, "default") == "prediction"
        assert capability_schedule_class(capability, "high") == "high"
    assert capability_schedule_class(None, None) == "prediction"


def test_esm3_is_a_gpu_capability_with_its_own_queues():
    queues = list_known_queues()
    assert {"cap.esm3.default", "cap.esm3.high"} <= set(queues)
    assert build_capability_queue("esm3", "default") == "cap.esm3.default"
