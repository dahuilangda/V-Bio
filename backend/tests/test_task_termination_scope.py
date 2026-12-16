import logging
from unittest import mock

from flask import Flask

from backend.monitoring import result_cleanup
from backend.monitoring import task_monitor as monitor_module
from backend.monitoring.task_monitor import TaskMonitor
from backend.routes import task as task_routes
from backend.services.common_utils import is_uuid_text

TASK = "8f14e45f-ceea-467f-a8f0-9b2c1b9e1c3c"
OTHER = "c9f0f895-fb98-4b91-8f60-ee7f2d1c1c3c"


class Process:
    def __init__(self, pid, tokens):
        self.info = {"pid": pid, "name": "python", "cmdline": tokens, "create_time": 0.0}

    def cpu_percent(self):
        return 0.0


def _monitor():
    redis = mock.Mock()
    redis.get.return_value = None
    with mock.patch.object(monitor_module, "get_redis_client", return_value=redis):
        return TaskMonitor(logging.getLogger("test"))


def test_uuid_text_accepts_only_a_canonical_id():
    assert is_uuid_text(TASK)
    assert result_cleanup.is_uuid_text is is_uuid_text
    assert not any(is_uuid_text(value) for value in (TASK.upper(), TASK.replace("-", ""), "e", "", None, 7))


def test_processes_are_matched_by_the_whole_task_id_only():
    processes = [
        Process(11, ["python", "-m", "backend.runtime.run_single_prediction", "/work/args.json"]),
        Process(12, ["docker", "exec", f"boltz_task_{OTHER}", "true"]),
        Process(13, ["python", "run.py", f"/data/{TASK}_results.zip"]),
    ]
    with mock.patch.object(monitor_module.psutil, "process_iter", return_value=processes):
        assert [proc["pid"] for proc in _monitor()._find_task_processes(TASK)] == [13]
        assert _monitor()._find_task_processes("e") == []
        assert _monitor()._find_task_processes(TASK[:8]) == []


def test_containers_are_matched_by_label_or_whole_name():
    listing = "\n".join([
        f"aaa\tboltz_task_{TASK}\trunning\t{TASK}",
        f"bbb\tboltz_task_{OTHER}\trunning\t{OTHER}",
        "ccc\tvbio-central-api\trunning\t",
    ])
    with mock.patch.object(TaskMonitor, "_docker_available", return_value=True), \
            mock.patch.object(TaskMonitor, "_run_docker_command", return_value=listing):
        assert [c["id"] for c in _monitor()._discover_task_containers(TASK)["containers"]] == ["aaa"]
        assert _monitor()._discover_task_containers("e")["containers"] == []
        assert _monitor()._discover_task_containers("api")["containers"] == []


def test_termination_refuses_anything_that_is_not_a_task_id():
    app = Flask(__name__)
    monitor = mock.Mock()
    task_routes.register_task_routes(
        app, require_api_token=lambda handler: handler, celery_app=mock.Mock(), task_monitor=monitor,
        predict_task=mock.Mock(), logger=logging.getLogger("test"), find_result_archive=lambda task_id: None,
        resolve_result_archive_path=lambda task_id: ("", ""), build_or_get_view_archive=lambda *a, **k: "",
        get_tracker_status=lambda task_id: (None, None), fail_task_if_worker_lost=lambda task_id, state: None,
        get_compact_prediction_metrics=lambda *a, **k: None, list_known_queues=lambda: [],
        get_worker_capability_snapshot=lambda: {},
    )
    monitor.terminate_task_runtime.return_value = {"ok": True}
    client = app.test_client()
    for task_id in ("e", TASK[:8], TASK.upper(), "boltz"):
        response = client.delete(f"/tasks/{task_id}")
        assert response.status_code == 400, task_id
    monitor.terminate_task_runtime.assert_not_called()
    assert client.delete(f"/tasks/{TASK}").status_code == 200
    monitor.terminate_task_runtime.assert_called_once_with(TASK, force=True)
