from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask

from backend.routes.export import register_export_routes
from backend.services.export_job_store import export_job_key
from backend.worker.export_tasks_excel import normalize_export_payload

TASKS = [{"task_id": "t-1", "name": "one"}]


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str):
        return self.values.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.values[key] = value


def sent_by(user: str | None, **headers: str) -> dict[str, str]:
    return {"X-API-Token": "runtime-token", **({"X-VBio-Submitter": user} if user else {}), **headers}


class ExportOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self.redis = FakeRedis()
        exports = Path(tempfile.mkdtemp(prefix="vbio-export-test-"))
        self.addCleanup(shutil.rmtree, exports, True)
        self.exports = exports
        self.celery = mock.Mock()
        self.export_task = mock.Mock(**{"apply_async.return_value": SimpleNamespace(id="celery-1")})
        app = Flask(__name__)
        register_export_routes(
            app,
            require_api_token=lambda handler: handler,
            celery_app=self.celery,
            logger=mock.Mock(),
            config_module=SimpleNamespace(EXPORTS_BASE_DIR=str(exports), EXPORT_JOB_TTL_SECONDS=48 * 3600),
            export_tasks_excel_task=self.export_task,
            select_queue_for_capability=lambda capability, priority: {"online": True, "queue": "cap.export.default"},
            get_redis_client_fn=lambda: self.redis,
        )
        self.client = app.test_client()
        self.base = "/api/export/tasks_excel"

    def create(self, user: str | None) -> tuple[str, dict]:
        response = self.client.post(self.base, json={"project_name": "p", "tasks": TASKS}, headers=sent_by(user))
        return response.get_json()["export_id"], response.get_json()

    def finish(self, export_id: str, **fields) -> None:
        """Marks the job finished and places its workbook, as the export worker would."""
        record = json.loads(self.redis.values[export_job_key(export_id)])
        record.update(status="success", file_name="tasks.xlsx", **fields)
        self.redis.values[export_job_key(export_id)] = json.dumps(record)
        (self.exports / f"{export_id}.xlsx").write_bytes(b"PK\x05\x06 workbook")

    def call(self, method: str, export_id: str, action: str, user: str | None, **headers: str):
        return getattr(self.client, method)(f"{self.base}/{export_id}/{action}", headers=sent_by(user, **headers))

    def test_an_export_is_recorded_for_the_user_the_gateway_names(self) -> None:
        export_id, _ = self.create("user-a")
        self.assertEqual(json.loads(self.redis.values[export_job_key(export_id)])["owner"], "user-a")
        dispatched = self.export_task.apply_async.call_args.kwargs["args"][0]
        self.assertEqual(dispatched["owner"], "user-a", "the worker receives the owner with the job")
        self.assertEqual(self.call("get", export_id, "status", "user-a").status_code, 200)

    def test_another_user_cannot_follow_cancel_or_download_it(self) -> None:
        export_id, _ = self.create("user-a")
        self.finish(export_id)
        for user in ("user-b", None):
            with self.subTest(user=user):
                refused = {"error": "This export belongs to another user."}
                for method, action in (("get", "status"), ("post", "cancel"), ("get", "download")):
                    response = self.call(method, export_id, action, user)
                    self.assertEqual((response.status_code, response.get_json()), (403, refused), f"{method} {action}")
        self.celery.control.revoke.assert_not_called()
        self.assertTrue((self.exports / f"{export_id}.xlsx").is_file(), "a refused cancel leaves the workbook in place")

    def test_the_owner_follows_cancels_and_downloads_their_own_export(self) -> None:
        export_id, _ = self.create("user-a")
        cancelled = self.call("post", export_id, "cancel", "user-a")
        self.assertEqual((cancelled.status_code, cancelled.get_json()["cancelled"]), (200, True))
        self.celery.control.revoke.assert_called_once()

        export_id, _ = self.create("user-a")
        self.finish(export_id)
        self.assertEqual(self.call("get", export_id, "status", "user-a").get_json()["file_ready"], True)
        downloaded = self.call("get", export_id, "download", "user-a")
        self.assertEqual((downloaded.status_code, downloaded.data), (200, b"PK\x05\x06 workbook"))

    def test_an_export_without_a_recorded_owner_stays_reachable(self) -> None:
        self.redis.values[export_job_key("a" * 32)] = json.dumps({"export_id": "a" * 32, "status": "queued", "total": 1})
        self.assertEqual(self.call("get", "a" * 32, "status", "user-b").status_code, 200)

    def test_a_malformed_submitter_header_is_refused(self) -> None:
        malformed = {"X-VBio-Submitter": "not a user id"}
        created = self.client.post(self.base, json={"tasks": TASKS}, headers=sent_by(None, **malformed))
        self.assertEqual((created.status_code, created.get_json()), (400, {"error": "Invalid X-VBio-Submitter header."}))
        self.assertEqual(self.call("get", "a" * 32, "status", None, **malformed).status_code, 400)
        self.assertEqual(self.redis.values, {})
        self.export_task.apply_async.assert_not_called()


class ExportPayloadOwnerTests(unittest.TestCase):
    def test_the_worker_carries_the_owner_with_the_job(self) -> None:
        normalized = normalize_export_payload({"export_id": "a" * 32, "tasks": TASKS, "owner": "user-a"})
        self.assertEqual(normalized["owner"], "user-a")
        self.assertEqual(normalize_export_payload({"export_id": "a" * 32, "tasks": TASKS})["owner"], "")


if __name__ == "__main__":
    unittest.main()
