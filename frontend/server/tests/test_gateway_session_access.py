"""The frontend carries no shared token."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from flask import Flask, jsonify

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api import auth_endpoints, ccd_download, gateway_data, gateway_runtime_index, task_files, task_templates
from management_api import workspace_service
from management_api.auth_service import AuthService
from management_api.gateway_handlers import GatewayHandlers
from management_api.gateway_quick_forward import validate_tasks_excel_export

PROJECT_TOKEN = "project-token"
FORMER_FRONTEND_TOKEN = "the shared token the frontend bundle used to carry"


def _matches(row: dict, query: dict) -> bool:
    for key, condition in query.items():
        if key in ("select", "order", "limit"):
            continue
        value = row.get(key)
        if condition == "is.null":
            if value is not None:
                return False
        elif condition.startswith("neq."):
            if not str(value or ""):
                return False
        elif condition.startswith("eq."):
            if str(value if value is not None else "") != condition[3:]:
                return False
        elif condition.startswith("in.(") and condition.endswith(")"):
            if str(value) not in condition[4:-1].split(","):
                return False
        else:
            raise AssertionError(f"unsupported filter {key}={condition}")
    return True


class FakePostgrest:
    def __init__(self, model: dict[str, list[dict]]) -> None:
        self.model = model
        self.reads: list[tuple[str, dict]] = []
        self.writes: list[tuple[str, dict]] = []
        self.forwarded: list[dict[str, Any]] = []
        self.forward_response = SimpleNamespace(
            status_code=200,
            ok=True,
            content=b'[{"id": "P1"}]',
            headers={"Content-Type": "application/json; charset=utf-8", "Content-Range": "0-0/1", "Content-Encoding": "gzip"},
            text='[{"id": "P1"}]',
        )

    def forward(self, method, relation, **kwargs):
        self.forwarded.append({"method": method, "relation": relation, **kwargs})
        return self.forward_response

    def request(self, method, table, query=None, payload=None, headers=None, expect_json=True, **_):
        query = dict(query or {})
        if method != "GET":
            self.writes.append((table, query))
            return [{"id": "row-new", **(payload or {})}]
        self.reads.append((table, query))
        rows = [row for row in self.model.get(table, []) if _matches(row, query)]
        select = str(query.get("select") or "*")
        if select != "*":
            keys = [key.strip() for key in select.split(",")]
            rows = [{key: row.get(key) for key in keys} for row in rows]
        limit = query.get("limit")
        return rows[: int(limit)] if isinstance(limit, int) else rows


class Store:
    """The task store over the same model; records the writes the gateway asks for."""

    def __init__(self, db: FakePostgrest) -> None:
        self.db = db
        self.deleted: list[str] = []
        self.cancelled: list[str] = []
        self.snapshots: list[dict] = []

    def get_project_task(self, task_id: str, project_id: str | None = None) -> dict | None:
        for row in self.db.model["project_tasks"]:
            if row["task_id"] == task_id and (not project_id or row["project_id"] == project_id):
                return dict(row)
        return None

    def get_task_scope(self, task_id: str, project_id: str | None = None) -> dict | None:
        row = self.get_project_task(task_id, project_id)
        return {key: row[key] for key in ("id", "project_id", "task_id")} if row else None

    def find_project_task(self, task_id: str, project_id: str) -> dict | None:
        return self.get_task_scope(task_id, project_id)

    def get_tasks_by_ids(self, task_ids: list[str]) -> dict:
        return {task_id: row for task_id in task_ids if (row := self.get_task_scope(task_id))}

    def find_project_tasks(self, task_ids: list[str], project_id: str) -> dict:
        return {task_id: row for task_id in task_ids if (row := self.find_project_task(task_id, project_id))}

    def list_project_task_ids(self, project_id: str) -> list[str]:
        return [row["task_id"] for row in self.db.model["project_tasks"] if row["project_id"] == project_id and row["task_id"]]

    def get_project(self, project_id: str) -> dict | None:
        return next((row for row in self.db.model["projects"] if row["id"] == project_id and not row.get("deleted_at")), None)

    def delete_task_row(self, row_id: str) -> None:
        self.deleted.append(row_id)

    def mark_task_cancelled(self, row_id: str) -> None:
        self.cancelled.append(row_id)

    def remember_task_alias(self, *args: Any) -> None:
        return None

    def insert_snapshot(self, **payload: Any) -> None:
        self.snapshots.append(payload)

    def reconcile_terminal_rows(self, project_id: str, terminal: dict) -> int:
        return 0

    def insert_imported_task(self, payload: dict) -> dict:
        return {"id": "row-imported", **payload}


class FakeRuntime:
    """Stands in for the runtime backend and records every request that reaches it."""

    def __init__(self, body: dict | None = None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.body = body if body is not None else {"ok": True}

    def _upstream(self, method: str, path: str) -> SimpleNamespace:
        self.calls.append((method, path))
        return SimpleNamespace(status_code=200, json=lambda: self.body, headers={}, text=json.dumps(self.body))

    def proxy_get(self, path: str, query: dict | None = None, *, submitter: str | None = None) -> SimpleNamespace:
        self.submitter = submitter
        return self._upstream("GET", path)

    def proxy_delete(self, path: str, query: dict | None = None) -> SimpleNamespace:
        return self._upstream("DELETE", path)

    def proxy_post_json(self, path: str, payload: dict | None = None, *, submitter: str | None = None) -> SimpleNamespace:
        self.submitter = submitter
        return self._upstream("POST", path)

    def proxy_multipart(self, request: Any, path: str, *, submitter: str | None = None) -> SimpleNamespace:
        self.submitter = submitter
        return self._upstream("POST", path)

    def build_flask_response(self, upstream: SimpleNamespace) -> tuple[Any, int]:
        return jsonify(upstream.json()), upstream.status_code


class FakeUsage:
    def record_usage(self, **kwargs: Any) -> None:
        return None

    def forbidden(self, *, message: str, **_: Any) -> tuple[Any, int]:
        return jsonify({"error": message}), 403


def _model() -> dict[str, list[dict]]:
    users = [
        {"id": f"u-{name}", "username": name, "deleted_at": "2026-01-01" if name == "gone" else None}
        for name in ("alice", "bob", "carol", "dave", "erin", "zed", "gone")
    ]
    return {
        "app_users": users,
        "projects": [
            {"id": "P1", "user_id": "u-alice", "deleted_at": None, "task_type": "prediction"},
            {"id": "P2", "user_id": "u-zed", "deleted_at": None, "task_type": "prediction"},
            {"id": "P3", "user_id": "u-alice", "deleted_at": "2026-01-01", "task_type": "prediction"},
        ],
        "project_shares": [
            {"project_id": "P1", "user_id": "u-bob", "access_level": "editor"},
            {"project_id": "P1", "user_id": "u-carol", "access_level": "viewer"},
            {"project_id": "P3", "user_id": "u-dave", "access_level": "editor"},
        ],
        "project_task_shares": [
            {"project_task_id": "row-t2", "user_id": "u-erin", "access_level": "viewer"},
            {"project_task_id": "row-t9", "user_id": "u-erin", "access_level": "editor"},
        ],
        "project_tasks": [
            {"id": "row-t1", "project_id": "P1", "task_id": "t1", "task_state": "SUCCESS", "backend": "protenix", "name": "one"},
            {"id": "row-t2", "project_id": "P1", "task_id": "t2", "task_state": "SUCCESS", "backend": "protenix", "name": "two"},
            {"id": "row-t3", "project_id": "P2", "task_id": "t3", "task_state": "SUCCESS", "backend": "protenix", "name": "three"},
            {"id": "row-t9", "project_id": "P3", "task_id": "t9", "task_state": "SUCCESS", "backend": "protenix", "name": "nine"},
        ],
        "api_tokens": [{
            "id": "tok-1", "user_id": "u-zed", "name": "p1", "project_id": "P1", "allow_submit": True,
            "allow_delete": True, "allow_cancel": True, "is_active": True, "revoked_at": None, "expires_at": None,
            "token_hash": hashlib.sha256(PROJECT_TOKEN.encode()).hexdigest(),
        }],
    }


def _routes(app: Flask, gateway: GatewayHandlers) -> None:
    def route(rule: str, view: Any, **options: Any) -> None:
        endpoint = rule.strip("/").replace("/", "_").replace("<", "").replace(">", "")
        app.add_url_rule(rule, endpoint, view, **options)

    route("/vbio-api/results/<task_id>", lambda task_id: gateway.forward_task_read(task_id, "/results", "read_results"))
    route(
        "/vbio-api/results/<task_id>/view",
        lambda task_id: gateway.forward_task_read(task_id, "/results", "read_results_view", upstream_suffix="/view"),
    )
    route(
        "/vbio-api/results/<task_id>/screening",
        lambda task_id: gateway.forward_task_read(task_id, "/results", "read_screening", upstream_suffix="/screening"),
    )
    route("/vbio-api/status/<task_id>", lambda task_id: gateway.forward_task_read(task_id, "/status", "read_status"))
    route(
        "/vbio-api/api/lead_optimization/halo_status/<task_id>",
        lambda task_id: gateway.forward_task_read(task_id, "/api/lead_optimization/halo_status", "read_halo_status"),
    )
    route("/vbio-api/tasks/<task_id>/templates", lambda task_id: task_templates.build_task_templates_response(gateway, task_id))
    route("/vbio-api/tasks/<task_id>/ccd", lambda task_id: ccd_download.build_task_ccd_response(gateway, task_id))
    route("/vbio-api/tasks/<task_id>/workspace", lambda task_id: workspace_service.export_task_workspace(gateway, task_id))
    route("/vbio-api/workspaces/import", lambda: workspace_service.import_task_workspace(gateway), methods=["POST"])
    route("/vbio-api/tasks/<task_id>", lambda task_id: gateway.cancel_or_delete_task(task_id), methods=["DELETE"])
    route("/vbio-api/status/stubs", lambda: gateway.forward_task_status_stubs(), methods=["POST"])
    route("/vbio-api/status/batch", lambda: gateway.forward_task_status_batch(), methods=["POST"])
    route("/vbio-api/tasks/runtime_index", lambda: gateway_runtime_index.handle_tasks_runtime_index(gateway))
    route(
        "/vbio-api/api/export/tasks_excel",
        lambda: gateway.forward_quick_json(
            "/api/export/tasks_excel", "export_tasks_excel", require_submit=True, validate_payload=validate_tasks_excel_export
        ),
        methods=["POST"],
    )
    route(
        "/vbio-api/api/export/tasks_excel/<export_id>/status",
        lambda export_id: gateway.forward_quick_get(f"/api/export/tasks_excel/{export_id}/status", "export_tasks_excel_status"),
    )
    route(
        "/vbio-api/api/export/tasks_excel/<export_id>/cancel",
        lambda export_id: gateway.forward_quick_json(f"/api/export/tasks_excel/{export_id}/cancel", "export_tasks_excel_cancel", require_submit=True),
        methods=["POST"],
    )
    route(
        "/vbio-api/api/export/tasks_excel/<export_id>/download",
        lambda export_id: gateway.forward_quick_get(f"/api/export/tasks_excel/{export_id}/download", "export_tasks_excel_download"),
    )
    route("/vbio-api/predict", lambda: gateway.forward_submit("/predict", "submit_prediction"), methods=["POST"])
    route(
        "/vbio-api/data/<relation>",
        lambda relation: gateway_data.handle_data_request(gateway, relation, timeout_seconds=5),
        methods=["GET", "POST", "PATCH", "DELETE"],
    )


class _SignedInRequest:
    """A request context carrying the given user's session."""

    def __init__(self, user: str) -> None:
        self._context = Flask(__name__).test_request_context(headers={"X-VBio-Session": f"s-{user}"})

    def __enter__(self) -> None:
        self._context.__enter__()

    def __exit__(self, *exc: Any) -> None:
        self._context.__exit__(*exc)


class GatewayHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakePostgrest(_model())
        self.store = Store(self.db)
        self.runtime = FakeRuntime()
        self.auth = AuthService(self.db, session_resolver=self._session_user)
        self.gateway = GatewayHandlers(
            auth_service=self.auth, usage_tracker=FakeUsage(), runtime_proxy=self.runtime, task_store=self.store,
            lead_opt_overlay_service=None, logger=mock.Mock(),
        )
        app = Flask(__name__)
        _routes(app, self.gateway)
        self.client = app.test_client()

    def _session_user(self, token: str) -> dict | None:
        if token.startswith("bad"):
            raise PermissionError("Invalid management session")
        return next((user for user in self.db.model["app_users"] if f"s-{user['username']}" == token), None)

    def call(self, method: str, path: str, *, session: str | None = None, token: str | None = None, **kwargs: Any):
        headers = {
            **({"X-API-Token": token} if token else {}),
            **({"X-VBio-Session": session} if session else {}),
            **kwargs.pop("headers", {}),
        }
        response = self.client.open(path, method=method, headers=headers, **kwargs)
        self.addCleanup(response.close)
        return response

    EVERY_ROUTE: list[tuple[str, str, dict]] = [
        ("GET", "/vbio-api/results/t1", {}),
        ("GET", "/vbio-api/results/t1/view", {}),
        ("GET", "/vbio-api/results/t1/screening", {}),
        ("GET", "/vbio-api/status/t1", {}),
        ("GET", "/vbio-api/api/lead_optimization/halo_status/t1", {}),
        ("GET", "/vbio-api/tasks/t1/templates", {}),
        ("GET", "/vbio-api/tasks/t1/ccd", {}),
        ("GET", "/vbio-api/tasks/t1/workspace", {}),
        ("DELETE", "/vbio-api/tasks/t1", {}),
        ("POST", "/vbio-api/status/stubs", {"json": {"task_ids": ["t1"]}}),
        ("POST", "/vbio-api/status/batch", {"json": {"task_ids": ["t1"]}}),
        ("GET", "/vbio-api/tasks/runtime_index", {}),
        ("GET", "/vbio-api/data/projects", {}),
        ("POST", "/vbio-api/api/export/tasks_excel", {"json": {"tasks": [{"task_id": "t1"}]}}),
        ("POST", "/vbio-api/predict", {"data": {"project_id": "P1"}}),
        ("POST", "/vbio-api/workspaces/import", {"data": {"project_id": "P1"}}),
    ]


class CredentialTests(GatewayHarness):
    def assert_every_route_refuses(self, *, status: int, message: str, **credentials: Any) -> None:
        for method, path, kwargs in self.EVERY_ROUTE:
            with self.subTest(route=f"{method} {path}"):
                self.runtime.calls.clear()
                response = self.call(method, path, **credentials, **kwargs)
                self.assertEqual(response.status_code, status, response.get_json())
                self.assertEqual(response.get_json()["error"], message)
                self.assertEqual(self.runtime.calls, [])
        self.assertEqual(self.db.writes, [])

    def test_every_route_rejects_a_request_without_credentials(self) -> None:
        self.assert_every_route_refuses(status=401, message="Missing X-API-Token header")

    def test_the_shared_token_the_frontend_used_to_carry_grants_nothing(self) -> None:
        self.assert_every_route_refuses(status=403, message="Invalid API token", token=FORMER_FRONTEND_TOKEN)

    def test_an_open_tab_still_sending_the_old_token_is_authorized_by_its_session(self) -> None:
        owner = self.call("GET", "/vbio-api/results/t1", session="s-alice", token=FORMER_FRONTEND_TOKEN)
        self.assertEqual(owner.status_code, 200)
        stranger = self.call("GET", "/vbio-api/results/t1", session="s-dave", token=FORMER_FRONTEND_TOKEN)
        self.assertEqual(stranger.status_code, 404)

    def test_a_session_outranks_an_api_token_sent_alongside_it(self) -> None:
        both = self.call("GET", "/vbio-api/results/t1?project_id=P1", session="s-dave", token=PROJECT_TOKEN)
        self.assertEqual(both.status_code, 404, "the signed-in user has no access to the project the token covers")

    def test_invalid_and_retired_sessions_are_rejected(self) -> None:
        rejected = self.call("GET", "/vbio-api/results/t1", session="bad-token")
        self.assertEqual(rejected.status_code, 401)
        self.assertEqual(rejected.get_json()["error"], "Invalid management session")
        retired = self.call("GET", "/vbio-api/results/t1", session="s-gone")
        self.assertEqual(retired.status_code, 401)
        self.assertEqual(retired.get_json()["error"], "This account is no longer active")
        self.assertEqual(self.runtime.calls, [])

    def test_credentials_are_checked_before_the_request_body(self) -> None:
        bodyless = self.call("POST", "/vbio-api/predict")
        self.assertEqual(bodyless.status_code, 401)
        self.assertEqual(bodyless.get_json()["error"], "Missing X-API-Token header")
        signed_in = self.call("POST", "/vbio-api/predict", session="s-alice")
        self.assertEqual(signed_in.status_code, 403, "a signed-in caller without a project_id is told the form is incomplete")
        self.assertEqual(signed_in.get_json()["error"], "project_id is required")
        self.assertEqual(self.runtime.calls, [])

    def test_the_session_is_resolved_once_and_reused(self) -> None:
        for _ in range(3):
            self.assertEqual(self.call("GET", "/vbio-api/results/t1", session="s-alice").status_code, 200)
        tables = [table for table, _ in self.db.reads]
        self.assertEqual(tables.count("projects"), 1, "the owner lookup is cached across requests")


class AccessRuleTests(GatewayHarness):
    def test_project_standing_follows_ownership_and_shares(self) -> None:
        self.assertEqual(self.auth.project_access("u-alice", "P1"), "owner")
        self.assertEqual(self.auth.project_access("u-bob", "P1"), "editor")
        self.assertEqual(self.auth.project_access("u-carol", "P1"), "viewer")
        self.assertIsNone(self.auth.project_access("u-dave", "P1"))
        self.assertIsNone(self.auth.project_access("u-dave", "P3"), "a share on a deleted project grants nothing")

    def test_task_standing_comes_from_the_project_or_a_share_on_the_task(self) -> None:
        rows = {row["task_id"]: row for row in self.db.model["project_tasks"]}
        self.assertEqual(self.auth.task_access("u-bob", rows["t1"]), "editor")
        self.assertEqual(self.auth.task_access("u-erin", rows["t2"]), "viewer")
        self.assertIsNone(self.auth.task_access("u-erin", rows["t1"]))
        self.assertIsNone(self.auth.task_access("u-dave", rows["t1"]))
        self.assertIsNone(self.auth.task_access("u-dave", None))

    def test_submitting_needs_edit_standing(self) -> None:
        for user in ("alice", "bob"):
            with self.subTest(user=user), _SignedInRequest(user):
                self.auth.authorize_submit("P1", "")
        for user in ("carol", "dave", "erin"):
            with self.subTest(user=user), _SignedInRequest(user), self.assertRaises(PermissionError):
                self.auth.authorize_submit("P1", "")

    def test_a_share_on_the_task_grants_nothing_once_its_project_is_deleted(self) -> None:
        task = self.store.get_project_task("t9")
        self.assertIsNone(self.auth.task_access("u-erin", task), "a task share in a deleted project grants nothing")
        self.assertIsNone(self.auth.task_access("u-erin", task, write=True))
        self.assertEqual(self.call("GET", "/vbio-api/results/t9", session="s-erin").status_code, 404)

    def test_readable_tasks_cover_owned_shared_and_task_shared_work(self) -> None:
        self.assertEqual(self.auth.accessible_task_ids("u-alice"), {"t1", "t2"})
        self.assertEqual(self.auth.accessible_task_ids("u-bob"), {"t1", "t2"})
        self.assertEqual(self.auth.accessible_task_ids("u-erin"), {"t2"})
        self.assertEqual(self.auth.accessible_task_ids("u-dave"), set())

    def test_a_project_viewer_is_settled_by_the_project_when_reading(self) -> None:
        task = self.store.get_project_task("t2")
        self.assertEqual(self.auth.task_access("u-carol", task), "viewer")
        self.assertEqual([table for table, _ in self.db.reads], ["projects", "project_shares"])
        self.assertEqual(self.auth.task_access("u-carol", task, write=True), "viewer")
        self.assertEqual(self.db.reads[-1][0], "project_task_shares", "a change consults a share on the task")

    def test_a_share_on_the_task_can_grant_edit_on_that_task(self) -> None:
        self.db.model["project_task_shares"][0]["access_level"] = "editor"
        task = self.store.get_project_task("t2")
        self.assertEqual(self.auth.task_access("u-erin", task, write=True), "editor")
        self.assertEqual(self.call("DELETE", "/vbio-api/tasks/t2", session="s-erin").status_code, 200)
        self.assertEqual(self.store.cancelled, ["row-t2"])

    def test_a_denied_lookup_is_not_repeated_within_the_cache_lifetime(self) -> None:
        task = self.store.get_project_task("t1")
        for _ in range(3):
            self.assertIsNone(self.auth.task_access("u-dave", task))
        tables = [table for table, _ in self.db.reads]
        self.assertEqual((tables.count("projects"), tables.count("project_task_shares")), (1, 1))

    def test_a_readable_set_covers_a_task_shared_without_its_project(self) -> None:
        self.gateway.runtime_proxy = self.runtime = FakeRuntime({"active_task_ids": ["t1", "t2", "t3"]})
        self.gateway.task_store.list_project_task_ids = lambda project_id: self.fail("not scoped to a project")
        index = self.call("GET", "/vbio-api/tasks/runtime_index", session="s-erin").get_json()
        self.assertEqual(index["active_task_ids"], ["t2"])

    def test_an_invalid_workspace_archive_is_a_client_error(self) -> None:
        response = self.call(
            "POST", "/vbio-api/workspaces/import", session="s-alice",
            data={"project_id": "P1", "file": (io.BytesIO(b"not a zip"), "x.vbio")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 400, response.get_json())
        self.assertIn("error", response.get_json())
        self.gateway.logger.exception.assert_not_called()

    def test_every_forwarded_request_names_the_authenticated_user(self) -> None:
        requests = [
            ("POST", "/vbio-api/predict", {"data": {"project_id": "P1"}}),
            ("POST", "/vbio-api/api/export/tasks_excel", {"json": {"tasks": [{"task_id": "t1"}]}}),
            ("GET", "/vbio-api/api/export/tasks_excel/" + "a" * 32 + "/status", {}),
            ("POST", "/vbio-api/api/export/tasks_excel/" + "a" * 32 + "/cancel", {}),
            ("GET", "/vbio-api/api/export/tasks_excel/" + "a" * 32 + "/download", {}),
        ]
        for method, path, kwargs in requests:
            with self.subTest(route=f"{method} {path.rsplit('/', 1)[0]}"):
                self.call(method, path, session="s-alice", **kwargs)
                self.assertEqual(self.runtime.submitter, "u-alice")
                self.call(method, path, token=PROJECT_TOKEN, **kwargs)
                self.assertEqual(self.runtime.submitter, "u-zed", "an API token acts as its owner")

    def test_api_tokens_stay_bound_to_their_project(self) -> None:
        self.auth.authorize_project_read("P1", PROJECT_TOKEN)
        with self.assertRaises(PermissionError):
            self.auth.authorize_project_read("P2", PROJECT_TOKEN)
        with self.assertRaises(PermissionError):
            self.auth.authorize_project_read("P1", "unknown-token")


class RouteAccessTests(GatewayHarness):
    def test_the_owner_reaches_their_task(self) -> None:
        response = self.call("GET", "/vbio-api/results/t1", session="s-alice")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.runtime.calls, [("GET", "/results/t1")])

    def test_tasks_outside_a_users_reach_are_not_found(self) -> None:
        for session, task_id in (("s-alice", "t3"), ("s-dave", "t1"), ("s-erin", "t1")):
            with self.subTest(session=session, task_id=task_id):
                self.runtime.calls.clear()
                response = self.call("GET", f"/vbio-api/results/{task_id}", session=session)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.get_json()["error"], "Task not found")
                self.assertEqual(self.runtime.calls, [])

    def test_every_task_scoped_route_is_closed_to_users_without_access(self) -> None:
        for path in ("/vbio-api/results/t1", "/vbio-api/results/t1/view", "/vbio-api/results/t1/screening",
                     "/vbio-api/status/t1", "/vbio-api/api/lead_optimization/halo_status/t1",
                     "/vbio-api/tasks/t1/templates", "/vbio-api/tasks/t1/ccd", "/vbio-api/tasks/t1/workspace"):
            with self.subTest(path=path):
                self.runtime.calls.clear()
                self.assertEqual(self.call("GET", path, session="s-dave").status_code, 404)
                self.assertEqual(self.call("GET", path, session="s-erin").status_code, 404)
                self.assertEqual(self.runtime.calls, [])
        self.assertEqual(self.call("GET", "/vbio-api/results/t2", session="s-erin").status_code, 200)

    def test_a_viewer_reads_but_cannot_stop_or_delete(self) -> None:
        self.assertEqual(self.call("GET", "/vbio-api/results/t1", session="s-carol").status_code, 200)
        for query in ("", "?operation_mode=delete"):
            with self.subTest(query=query):
                self.runtime.calls.clear()
                response = self.call("DELETE", f"/vbio-api/tasks/t1{query}", session="s-carol")
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.get_json()["error"], "You do not have permission to edit this task")
                self.assertEqual(self.runtime.calls, [])
        self.assertEqual(self.store.deleted, [])
        self.assertEqual(self.store.cancelled, [])

    def test_an_editor_stops_and_deletes(self) -> None:
        self.assertEqual(self.call("DELETE", "/vbio-api/tasks/t1", session="s-bob").status_code, 200)
        self.assertEqual(self.store.cancelled, ["row-t1"])
        deleted = self.call("DELETE", "/vbio-api/tasks/t1?operation_mode=delete", session="s-alice")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.store.deleted, ["row-t1"])

    def test_nobody_reaches_another_projects_task(self) -> None:
        response = self.call("DELETE", "/vbio-api/tasks/t3", session="s-alice")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.runtime.calls, [])

    def test_status_polling_rejects_a_batch_with_a_foreign_task(self) -> None:
        for path in ("/vbio-api/status/stubs", "/vbio-api/status/batch"):
            with self.subTest(path=path):
                self.runtime.calls.clear()
                mixed = self.call("POST", path, session="s-alice", json={"task_ids": ["t1", "t3"]})
                self.assertEqual(mixed.status_code, 404)
                self.assertEqual(self.runtime.calls, [])
                own = self.call("POST", path, session="s-alice", json={"task_ids": ["t1", "t2"]})
                self.assertEqual(own.status_code, 200)

    def test_the_runtime_index_lists_only_reachable_tasks(self) -> None:
        self.gateway.runtime_proxy = self.runtime = FakeRuntime(
            {"active_task_ids": ["t1", "t2", "t3"], "reserved_task_ids": ["t3"], "scheduled_task_ids": []}
        )
        owner = self.call("GET", "/vbio-api/tasks/runtime_index", session="s-alice").get_json()
        self.assertEqual(owner, {"active_task_ids": ["t1", "t2"], "reserved_task_ids": [], "scheduled_task_ids": []})
        shared = self.call("GET", "/vbio-api/tasks/runtime_index", session="s-erin").get_json()
        self.assertEqual(shared["active_task_ids"], ["t2"])
        outsider = self.call("GET", "/vbio-api/tasks/runtime_index", session="s-dave").get_json()
        self.assertEqual(outsider, {"active_task_ids": [], "reserved_task_ids": [], "scheduled_task_ids": []})

    def test_the_runtime_index_can_be_scoped_to_a_readable_project(self) -> None:
        self.gateway.runtime_proxy = self.runtime = FakeRuntime({"active_task_ids": ["t1", "t2", "t3"]})
        scoped = self.call("GET", "/vbio-api/tasks/runtime_index?project_id=P1", session="s-carol")
        self.assertEqual(scoped.get_json()["active_task_ids"], ["t1", "t2"])
        self.assertEqual(self.call("GET", "/vbio-api/tasks/runtime_index?project_id=P2", session="s-carol").status_code, 403)

    def test_excel_export_rejects_rows_for_foreign_tasks(self) -> None:
        foreign = self.call("POST", "/vbio-api/api/export/tasks_excel", session="s-alice",
                            json={"tasks": [{"task_id": "t3", "row_id": "row-t3"}]})
        self.assertEqual(foreign.status_code, 404)
        self.assertEqual(self.runtime.calls, [])
        own = [{"task_id": "t1", "row_id": "row-t1"}, {"task_id": "", "row_id": "row-draft"}]
        exported = self.call("POST", "/vbio-api/api/export/tasks_excel", session="s-carol", json={"tasks": own})
        self.assertEqual(exported.status_code, 200)
        self.assertEqual(self.runtime.calls, [("POST", "/api/export/tasks_excel")])

    def test_importing_a_workspace_needs_edit_standing(self) -> None:
        viewer = self.call("POST", "/vbio-api/workspaces/import", session="s-carol", data={"project_id": "P1"})
        self.assertEqual(viewer.status_code, 403)
        self.assertEqual(viewer.get_json()["error"], "You do not have permission to edit this project")
        editor = self.call("POST", "/vbio-api/workspaces/import", session="s-bob", data={"project_id": "P1"})
        self.assertEqual(editor.status_code, 400, "an editor passes the permission gate and is asked for the file")
        self.assertEqual(editor.get_json()["error"], "Workspace file is required.")

    def test_submitting_needs_edit_standing(self) -> None:
        viewer = self.call("POST", "/vbio-api/predict", session="s-carol", data={"project_id": "P1"})
        self.assertEqual(viewer.status_code, 403)
        self.assertEqual(self.runtime.calls, [])
        editor = self.call("POST", "/vbio-api/predict", session="s-bob", data={"project_id": "P1"})
        self.assertNotIn(editor.status_code, (401, 403))

    def test_downloads_follow_task_access(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with zipfile.ZipFile(Path(tmp) / "t1_results.zip", "w") as archive:
                archive.writestr("model.cif", "data_model\n")
            with mock.patch.object(task_files, "RESULTS_ROOT", tmp):
                for path in ("/vbio-api/results/t1/view", "/vbio-api/tasks/t1/workspace",
                             "/vbio-api/tasks/t1/templates", "/vbio-api/tasks/t1/ccd"):
                    with self.subTest(path=path):
                        self.assertEqual(self.call("GET", path, session="s-dave").status_code, 404)
                        self.assertEqual(self.call("GET", path, session="s-erin").status_code, 404)
                self.assertEqual(self.call("GET", "/vbio-api/results/t1/view", session="s-alice").status_code, 200)
                self.assertEqual(self.call("GET", "/vbio-api/tasks/t1/workspace", session="s-alice").status_code, 200)
                templates = self.call("GET", "/vbio-api/tasks/t1/templates", session="s-alice")
                self.assertEqual(templates.get_json(), {"templates": {}})
                self.assertEqual(self.call("GET", "/vbio-api/tasks/t1/ccd", session="s-alice").status_code, 404)

    def test_project_tokens_keep_their_project_scope(self) -> None:
        self.assertEqual(self.call("GET", "/vbio-api/results/t1?project_id=P1", token=PROJECT_TOKEN).status_code, 200)
        self.runtime.calls.clear()
        self.assertEqual(self.call("GET", "/vbio-api/results/t3?project_id=P1", token=PROJECT_TOKEN).status_code, 403)
        self.assertEqual(self.call("GET", "/vbio-api/results/t1", token=PROJECT_TOKEN).status_code, 403)
        self.assertEqual(self.runtime.calls, [])


class SessionResolverTests(unittest.TestCase):
    def _server(self, *, verify=None, user=None, stale=False) -> Any:
        server = SimpleNamespace(
            _verify_management_session=verify or (lambda token, **_: {"sub": "u-alice"}),
            _find_user_by_id=lambda user_id: user,
            _session_stale_for_user=lambda claims, row: stale,
        )
        return mock.patch.object(auth_endpoints, "_server_helpers", lambda: server)

    def test_returns_the_active_user(self) -> None:
        alice = {"id": "u-alice", "deleted_at": None}
        with self._server(user=alice):
            self.assertEqual(auth_endpoints.resolve_session_user("session"), alice)

    def test_a_deleted_user_a_stale_session_or_an_unknown_user_may_not_be_used(self) -> None:
        with self._server(user={"id": "u-gone", "deleted_at": "2026-01-01"}):
            self.assertIsNone(auth_endpoints.resolve_session_user("session"))
        with self._server(user={"id": "u-alice", "deleted_at": None}, stale=True):
            self.assertIsNone(auth_endpoints.resolve_session_user("session"))
        with self._server(user=None):
            self.assertIsNone(auth_endpoints.resolve_session_user("session"))

    def test_a_rejected_session_propagates(self) -> None:
        def reject(token: str, **_: Any) -> dict:
            raise PermissionError("Management session expired")

        with self._server(verify=reject), self.assertRaises(PermissionError):
            auth_endpoints.resolve_session_user("session")


class SubmitSnapshotTests(GatewayHarness):
    def _submit(self, runtime_body: dict) -> dict:
        self.runtime.body = runtime_body
        response = self.call("POST", "/vbio-api/predict", session="s-alice",
                             data={"project_id": "P1", "backend": "boltz"})
        self.assertEqual(response.status_code, 200)
        deadline = time.monotonic() + 5
        while not self.store.snapshots and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.store.snapshots[0]

    def test_the_snapshot_keeps_the_seed_and_msa_mode_the_runtime_resolved(self) -> None:
        snapshot = self._submit({"task_id": "t-seeded", "seed": 101, "msa_mode": "provided"})
        self.assertEqual((snapshot["task_id"], snapshot["seed"]), ("t-seeded", 101))
        self.assertEqual(snapshot["extra_payload"]["properties"]["__vbio_input_options_v1"],
                         {"msaMode": "provided"})

    def test_a_runtime_without_a_seed_leaves_the_column_empty(self) -> None:
        snapshot = self._submit({"task_id": "t-unseeded"})
        self.assertIsNone(snapshot["seed"])
        self.assertEqual(snapshot["extra_payload"], {})


if __name__ == "__main__":
    unittest.main()
