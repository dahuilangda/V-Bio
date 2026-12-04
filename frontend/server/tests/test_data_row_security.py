"""Row-level security for signed-in users, run against a real PostgREST and PostgreSQL.
It needs a stack created from init/init.sql: point VBIO_TEST_POSTGREST_URL at it and
VBIO_TEST_JWT_SECRET_FILE at a file holding its PGRST_JWT_SECRET."""

from __future__ import annotations

import os
import sys
import time
import unittest
import uuid
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api import gateway_data
from management_api.postgrest_client import PostgrestClient, _sign_jwt_hs256

BASE_URL = os.environ.get("VBIO_TEST_POSTGREST_URL", "").rstrip("/")
SECRET_FILE = Path(os.environ.get("VBIO_TEST_JWT_SECRET_FILE", ""))
MIGRATION_DATABASE_URL = os.environ.get("VBIO_TEST_MIGRATION_DATABASE_URL", "")


class Stack:
    """PostgREST calls under the identities the policies tell apart: the service role,
    a signed-in user, and no one."""

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.client = PostgrestClient(base_url=BASE_URL, jwt_secret=secret, timeout_seconds=10, session=requests.Session())

    def call(
        self,
        method: str,
        path: str,
        *,
        who: str | None = "service",
        body: Any = None,
        prefer: str = "return=representation",
    ) -> tuple[int, Any]:
        if who == "service":
            headers = self.client.headers()
        elif who:
            headers = self.client.headers(user_id=who)
        else:
            headers = {}
        response = self.client.session.request(
            method, f"{BASE_URL}/{path.lstrip('/')}", headers={**headers, "Prefer": prefer}, json=body, timeout=10
        )
        return response.status_code, response.json() if response.content else None


@unittest.skipUnless(BASE_URL and SECRET_FILE.is_file(), "needs a PostgREST stack created from init/init.sql")
class DataRowSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # A stack installed from init.sql, then the migrations run.sh applies on every start.
        if MIGRATION_DATABASE_URL:
            from backend.monitoring.migration_runner import apply_migrations

            apply_migrations(MIGRATION_DATABASE_URL)
        cls.stack = Stack(SECRET_FILE.read_text().strip())
        names = (
            "owner", "editor", "viewer", "outsider", "task_viewer", "task_editor", "other", "retired",
            "pa", "px", "deleted", "a1", "a2", "x1", "x2", "d1", "token", "other_token",
        )
        cls.ids = {name: str(uuid.uuid4()) for name in names}
        cls.users = {name: cls.ids[name] for name in names[:8]}
        cls.projects = {name: cls.ids[name] for name in ("pa", "px", "deleted")}
        cls.tasks = {name: cls.ids[name] for name in ("a1", "a2", "x1", "x2", "d1")}
        tag = uuid.uuid4().hex[:8]
        cls.seed("app_users", [
            {"id": user_id, "username": f"lab-{tag}-{name}", "name": name, "email": f"{tag}-{name}@example.test",
             "deleted_at": "2026-01-01T00:00:00Z" if name == "retired" else None}
            for name, user_id in cls.users.items()
        ])
        cls.seed("projects", [
            {"id": cls.ids["pa"], "user_id": cls.users["owner"], "name": "pa", "deleted_at": None},
            {"id": cls.ids["px"], "user_id": cls.users["other"], "name": "px", "deleted_at": None},
            {"id": cls.ids["deleted"], "user_id": cls.users["owner"], "name": "deleted", "deleted_at": "2026-02-01T00:00:00Z"},
        ])
        cls.seed("project_tasks", [
            {"id": cls.ids["a1"], "project_id": cls.ids["pa"], "task_id": "", "name": "a1", "properties": {}},
            {"id": cls.ids["a2"], "project_id": cls.ids["pa"], "task_id": "", "name": "a2", "properties": {}},
            {"id": cls.ids["x1"], "project_id": cls.ids["px"], "task_id": "", "name": "x1", "properties": {}},
            {"id": cls.ids["x2"], "project_id": cls.ids["px"], "task_id": "", "name": "x2", "properties": {}},
            {"id": cls.ids["d1"], "project_id": cls.ids["deleted"], "task_id": "", "name": "d1", "properties": {}},
        ])
        cls.seed("project_shares", [
            {"project_id": cls.ids["pa"], "user_id": cls.users["editor"], "access_level": "editor"},
            {"project_id": cls.ids["pa"], "user_id": cls.users["viewer"], "access_level": "viewer"},
        ])
        cls.seed("project_task_shares", [
            {"project_id": cls.ids["pa"], "project_task_id": cls.ids["a2"], "user_id": cls.users["task_viewer"], "access_level": "viewer"},
            {"project_id": cls.ids["px"], "project_task_id": cls.ids["x1"], "user_id": cls.users["task_editor"], "access_level": "editor"},
        ])
        for token in ("token", "other_token"):
            owner = cls.users["owner"] if token == "token" else cls.users["other"]
            cls.seed("api_tokens", [{"id": cls.ids[token], "user_id": owner, "name": token, "token_hash": token, "token_prefix": "lab"}])
            cls.seed("api_token_usage", [
                {"token_id": cls.ids[token], "user_id": owner, "method": "POST", "path": "/vbio-api/predict",
                 "action": "predict", "status_code": 200, "succeeded": True},
            ])

    @classmethod
    def seed(cls, table: str, rows: list[dict]) -> None:
        status, body = cls.stack.call("POST", table, body=rows)
        assert status == 201, (table, status, body)

    def call(self, method: str, path: str, **options: Any) -> tuple[int, Any]:
        if "who" in options and options["who"] != "service":
            options["who"] = self.users.get(options["who"], options["who"])
        return self.stack.call(method, path, **options)

    def names(self, who: str, relation: str, query: str = "", column: str = "name") -> list[str]:
        status, rows = self.call("GET", f"{relation}?select={column}{query}", who=who)
        self.assertEqual(status, 200, rows)
        return sorted(row[column] for row in rows)

    def test_each_user_sees_what_is_shared_with_them(self) -> None:
        for who, expected in {
            "owner": ["pa"], "editor": ["pa"], "viewer": ["pa"], "outsider": [],
            "task_viewer": ["pa"], "task_editor": ["px"],
        }.items():
            with self.subTest(user=who, relation="projects"):
                self.assertEqual(self.names(who, "projects"), expected)
        for who, expected in {
            "owner": ["a1", "a2"], "editor": ["a1", "a2"], "viewer": ["a1", "a2"], "outsider": [],
            "task_viewer": ["a2"], "task_editor": ["x1"],
        }.items():
            with self.subTest(user=who, relation="project_tasks"):
                self.assertEqual(self.names(who, "project_tasks"), expected)
        self.assertEqual(self.names("task_viewer", "project_tasks_list"), ["a2"])
        status, counts = self.call(
            "GET", f"project_task_counts?select=total_count&project_id=eq.{self.projects['pa']}", who="task_viewer"
        )
        self.assertEqual((status, counts), (200, [{"total_count": 1}]))

    def test_soft_deleted_projects_stay_invisible(self) -> None:
        self.assertNotIn("deleted", self.names("owner", "projects"))
        self.assertEqual(self.names("owner", "project_tasks", f"&project_id=eq.{self.projects['deleted']}"), [])

    def test_new_rows_are_returned_to_their_creator(self) -> None:
        status, row = self.call("POST", "projects?select=name,user_id", who="owner", body={"user_id": self.users["owner"], "name": "new"})
        self.assertEqual((status, row), (201, [{"name": "new", "user_id": self.users["owner"]}]))
        task = {"project_id": self.projects["pa"], "task_id": "", "name": "by-editor", "task_state": "DRAFT"}
        status, row = self.call("POST", "project_tasks?select=name", who="editor", body=task)
        self.assertEqual((status, row), (201, [{"name": "by-editor"}]))
        for who in ("viewer", "task_viewer"):
            with self.subTest(user=who):
                status, body = self.call("POST", "project_tasks", who=who, body={**task, "name": who})
                self.assertEqual((status, body["code"]), (403, "42501"))
        status, body = self.call("POST", "projects", who="outsider", body={"user_id": self.users["owner"], "name": "stolen"})
        self.assertEqual((status, body["code"]), (403, "42501"))
        status, body = self.call("POST", "project_tasks", who="task_editor", body={**task, "project_id": self.projects["px"]})
        self.assertEqual((status, body["code"]), (403, "42501"))

    def test_project_content_is_written_by_owner_and_editor(self) -> None:
        path = f"projects?id=eq.{self.projects['pa']}&select=name"
        status, row = self.call("PATCH", path, who="editor", body={"name": "renamed"})
        self.assertEqual((status, row), (200, [{"name": "renamed"}]))
        for who in ("viewer", "outsider"):
            with self.subTest(user=who):
                self.assertEqual(self.call("PATCH", path, who=who, body={"name": "nope"}), (200, []))
        for who, new_owner in (("editor", "editor"), ("owner", "viewer")):
            with self.subTest(user=who):
                status, body = self.call("PATCH", path, who=who, body={"user_id": self.users[new_owner]})
                self.assertEqual((status, body["code"], body["message"]), (400, "P0001", "project owner cannot be changed"))
        status, row = self.call("PATCH", path, who="owner", body={"user_id": self.users["owner"], "name": "renamed"})
        self.assertEqual((status, row), (200, [{"name": "renamed"}]))
        status, body = self.call("DELETE", path, who="owner")
        self.assertEqual((status, body["code"]), (403, "42501"))

    def test_tasks_follow_project_and_task_level_write_access(self) -> None:
        x1, x2 = (f"project_tasks?id=eq.{self.tasks[name]}&select=name" for name in ("x1", "x2"))
        status, row = self.call("PATCH", x1, who="task_editor", body={"name": "edited"})
        self.assertEqual((status, row), (200, [{"name": "edited"}]))
        self.assertEqual(self.call("PATCH", x2, who="task_editor", body={"name": "nope"}), (200, []))
        self.assertEqual(self.call("PATCH", f"project_tasks?id=eq.{self.tasks['a2']}&select=name", who="task_viewer", body={"name": "nope"}), (200, []))
        status, body = self.call("PATCH", x1, who="task_editor", body={"project_id": self.projects["pa"]})
        self.assertEqual((status, body["code"]), (400, "P0001"))
        status, row = self.call(
            "POST", "project_tasks?select=id", who="owner",
            body={"project_id": self.projects["pa"], "task_id": "", "name": "short-lived", "task_state": "DRAFT"},
        )
        self.assertEqual(status, 201)
        doomed = row[0]["id"]
        status, row = self.call("DELETE", f"project_tasks?id=eq.{doomed}", who="editor")
        self.assertEqual((status, [r["id"] for r in row]), (200, [doomed]))
        self.assertEqual(self.call("DELETE", f"project_tasks?id=eq.{self.tasks['a1']}", who="outsider"), (200, []))

    def test_shares_are_managed_by_the_owner_only(self) -> None:
        shares = f"project_shares?select=user_id&project_id=eq.{self.projects['pa']}"
        self.assertEqual(len(self.call("GET", shares, who="owner")[1]), 2)
        self.assertEqual(self.call("GET", shares, who="viewer")[1], [{"user_id": self.users["viewer"]}])
        self.assertEqual(self.call("GET", shares, who="outsider"), (200, []))
        for who, share in (
            ("editor", {"project_id": self.projects["pa"], "user_id": self.users["outsider"]}),
            ("owner", {"project_id": self.projects["px"], "user_id": self.users["outsider"]}),
        ):
            with self.subTest(user=who):
                status, body = self.call("POST", "project_shares", who=who, body={**share, "access_level": "editor"})
                self.assertEqual((status, body["code"]), (403, "42501"))
        status, row = self.call(
            "POST", "project_shares?on_conflict=project_id,user_id&select=access_level", who="owner",
            body={"project_id": self.projects["pa"], "user_id": self.users["viewer"], "access_level": "viewer"},
            prefer="resolution=merge-duplicates,return=representation",
        )
        self.assertEqual((status, row), (200, [{"access_level": "viewer"}]))
        for share in (
            {"project_id": self.projects["pa"], "project_task_id": self.tasks["x1"]},
            {"project_id": self.projects["px"], "project_task_id": self.tasks["a1"]},
        ):
            with self.subTest(share=share):
                status, body = self.call(
                    "POST", "project_task_shares", who="owner", body={**share, "user_id": self.users["outsider"]}
                )
                self.assertEqual((status, body["code"]), (403, "42501"))
        self.assertEqual(self.call("PATCH", "project_shares?select=access_level", who="viewer", body={"access_level": "editor"}), (200, []))

    def test_copilot_conversations_are_isolated(self) -> None:
        state = {"state_key": "k", "data": {"turn": 1}}
        path = "project_copilot_states?on_conflict=user_id,state_key&select=user_id"
        options = {"prefer": "resolution=merge-duplicates,return=representation"}
        status, row = self.call("POST", path, who="owner", body={"user_id": self.users["owner"], **state}, **options)
        self.assertEqual((status, row), (201, [{"user_id": self.users["owner"]}]))
        status, body = self.call("POST", path, who="owner", body={"user_id": self.users["editor"], **state}, **options)
        self.assertEqual((status, body["code"]), (403, "42501"))
        self.assertEqual(self.call("DELETE", f"project_copilot_states?user_id=eq.{self.users['editor']}", who="owner"), (200, []))

        owner, editor = self.users["owner"], self.users["editor"]
        message = {"context_type": "task_list", "project_id": self.projects["pa"], "role": "user", "content": "hello"}
        status, row = self.call("POST", "project_copilot_messages?select=id", who="owner", body={**message, "user_id": owner, "metadata": {"owner_user_id": owner}})
        self.assertEqual(status, 201)
        status, row = self.call(
            "POST", "project_copilot_messages?select=id", who="owner",
            body={**message, "role": "assistant", "user_id": None, "metadata": {"owner_user_id": owner}},
        )
        self.assertEqual(status, 201)
        assistant = row[0]["id"]
        for forged in (
            {**message, "user_id": editor, "metadata": {"owner_user_id": editor}},
            {**message, "user_id": owner, "metadata": {"owner_user_id": editor}},
        ):
            with self.subTest(forged=forged["metadata"]):
                status, body = self.call("POST", "project_copilot_messages", who="owner", body=forged)
                self.assertEqual((status, body["code"]), (403, "42501"))
        self.assertEqual(self.call("GET", f"project_copilot_messages?select=content&metadata->>owner_user_id=eq.{editor}", who="editor"), (200, []))
        self.assertEqual(self.call("GET", f"project_copilot_messages?select=content&id=eq.{assistant}", who="editor"), (200, []))
        self.assertEqual(self.call("DELETE", f"project_copilot_messages?id=eq.{assistant}", who="editor"), (200, []))
        status, body = self.call("PATCH", f"project_copilot_messages?id=eq.{assistant}", who="owner", body={"content": "rewritten"})
        self.assertEqual((status, body["code"]), (403, "42501"))

    def test_sensitive_columns_and_relations_stay_closed(self) -> None:
        status, rows = self.call("GET", "app_users?select=username&order=username", who="outsider")
        self.assertEqual((status, [row["username"].rsplit("-", 1)[1] for row in rows]),
                         (200, ["editor", "other", "outsider", "owner", "task_editor", "task_viewer", "viewer"]))
        for query in ("select=*", "select=email", "select=id,api_tokens(*)"):
            with self.subTest(query=query):
                status, body = self.call("GET", f"app_users?{query}", who="outsider")
                self.assertEqual((status, body["code"]), (403, "42501"))
        status, rows = self.call("GET", "app_users?select=id,projects(name)", who="outsider")
        self.assertEqual((status, all(row["projects"] == [] for row in rows)), (200, True))

    def test_usage_belongs_to_the_token_owner(self) -> None:
        self.assertEqual(self.names("owner", "api_token_usage", column="action"), ["predict"])
        self.assertEqual(self.names("outsider", "api_token_usage", column="action"), [])
        status, rows = self.call("GET", "api_token_usage_daily?select=total_count", who="owner")
        self.assertEqual((status, rows), (200, [{"total_count": 1}]))
        self.assertEqual(self.call("GET", "api_token_usage_daily?select=total_count", who="outsider"), (200, []))

    @unittest.skipUnless(MIGRATION_DATABASE_URL, "needs VBIO_TEST_MIGRATION_DATABASE_URL")
    def test_a_second_start_applies_nothing(self) -> None:
        from backend.monitoring.migration_runner import apply_migrations

        self.assertEqual(apply_migrations(MIGRATION_DATABASE_URL), [])

    def test_every_gateway_relation_answers_a_signed_in_user(self) -> None:
        for relation in sorted(gateway_data.DATA_RELATIONS):
            with self.subTest(relation=relation):
                query = "select=username" if relation == "app_users" else "limit=1"
                status, body = self.call("GET", f"{relation}?{query}", who="owner")
                self.assertEqual(status, 200, body)

    def test_anonymous_requests_are_refused(self) -> None:
        for method, path in (
            ("GET", "projects?select=id&limit=1"),
            ("GET", "project_tasks_list?select=id&limit=1"),
            ("GET", "app_users?select=id&limit=1"),
            ("POST", "projects"),
        ):
            with self.subTest(request=f"{method} {path}"):
                status, body = self.call(method, path, who=None, body={"name": "x"} if method == "POST" else None)
                self.assertEqual((status, body.get("code")), (401, "PGRST302"), "anonymous access is disabled")

    def test_a_signed_in_role_without_a_user_sees_nothing(self) -> None:
        now = int(time.time())
        token = _sign_jwt_hs256(self.stack.secret, {"role": "authenticated", "iat": now, "exp": now + 60})
        response = self.stack.client.session.get(
            f"{BASE_URL}/projects?select=name", headers={"Authorization": f"Bearer {token}"}, timeout=10
        )
        self.assertEqual((response.status_code, response.json()), (200, []))


if __name__ == "__main__":
    unittest.main()
