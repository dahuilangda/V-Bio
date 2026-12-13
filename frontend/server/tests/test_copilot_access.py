from __future__ import annotations

import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import vbio_management_api
from management_api.copilot import CopilotAssistant
from management_api.copilot_skill_harness import CopilotSkillHarness, PreparedSkillCall
from management_api.copilot_skills.online_databases import OnlineDatabaseSkills, OnlineSkillDefinition
from tests.helpers import NullLogger

STATUS_RESULT = {"source": "test", "operation": "tasks.status", "query": "t-1", "count": 0, "results": []}


def reachable(caller: str, skill: str, arguments: dict) -> bool:
    return caller == "u-a" and arguments.get("task_id") == "t-1"


def registry(access_check=reachable) -> OnlineDatabaseSkills:
    skills = OnlineDatabaseSkills(session=SimpleNamespace(), access_check=access_check)
    skills.register(
        OnlineSkillDefinition(name="tasks.status", description="", input_schema={}, scoped=True),
        lambda arguments: STATUS_RESULT,
    )
    return skills


def assistant(**overrides) -> CopilotAssistant:
    return CopilotAssistant(
        chat_api_url="http://model.invalid/v1",
        chat_api_key="key",
        chat_model="model",
        timeout_seconds=5,
        session=SimpleNamespace(),
        logger=NullLogger(),
        **overrides,
    )


def answering(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(ok=True, status_code=200, json=lambda: payload)


class ScopedSkillTests(unittest.TestCase):
    def test_a_scoped_skill_runs_only_for_a_caller_with_access(self) -> None:
        skills = registry()
        self.assertEqual(skills.execute("tasks.status", {"task_id": "t-1"}, "u-a"), STATUS_RESULT)
        for caller in ("u-b", ""):
            with self.subTest(caller=caller), self.assertRaisesRegex(PermissionError, "cannot reach the requested record"):
                skills.execute("tasks.status", {"task_id": "t-1"}, caller)
        with self.assertRaises(PermissionError):
            skills.execute("tasks.status", {"task_id": "t-2"}, "u-a")

    def test_access_is_checked_before_the_result_cache(self) -> None:
        skills = registry()
        skills.execute("tasks.status", {"task_id": "t-1"}, "u-a")
        self.assertEqual(len(skills._cache), 1)
        with self.assertRaises(PermissionError):
            skills.execute("tasks.status", {"task_id": "t-1"}, "u-b")

    def test_a_scoped_skill_never_runs_without_an_access_rule(self) -> None:
        with self.assertRaises(PermissionError):
            registry(access_check=None).execute("tasks.status", {"task_id": "t-1"}, "u-a")

    def test_an_unscoped_skill_ignores_the_caller(self) -> None:
        skills = registry(access_check=None)
        skills.register(OnlineSkillDefinition(name="public.read", description="", input_schema={}), lambda arguments: {"source": "test"})
        self.assertEqual(skills.execute("public.read", {}, ""), {"source": "test"})


class HarnessCallerTests(unittest.TestCase):
    def test_the_caller_reaches_the_skill_registry(self) -> None:
        seen = []

        def execute(name, arguments, caller=""):
            seen.append(caller)
            return STATUS_RESULT

        harness = CopilotSkillHarness(skills=SimpleNamespace(execute=execute))
        call = PreparedSkillCall(observation_id="o-1", skill="tasks.status", arguments={"task_id": "t-1"}, metadata={}, index=0)
        observations = harness.execute([call], caller="u-a")
        self.assertEqual(seen, ["u-a"])
        self.assertEqual((observations["o-1"]["ok"], observations["o-1"]["successCount"]), (True, 1))


class TaskStatusSkillTests(unittest.TestCase):
    def setUp(self) -> None:
        self.urls = []
        response = answering({"state": "SUCCESS", "info": {"status": "done", "result_file": "r.zip"}})
        self.assistant = assistant(task_access=lambda user, task: (user, task) == ("u-a", "t-1"))
        self.assistant.session = SimpleNamespace(get=lambda url, headers, timeout: self.urls.append(url) or response)
        self.skills = self.assistant.skill_harness.skills

    def test_the_task_is_read_for_a_caller_who_can_reach_it(self) -> None:
        result = self.skills.execute("tasks.status", {"task_id": "t-1"}, "u-a")
        self.assertEqual((result["ok"], result["state"], result["result_ready"]), (True, "SUCCESS", True))

    def test_another_users_task_is_refused_before_the_runtime_is_asked(self) -> None:
        with self.assertRaises(PermissionError):
            self.skills.execute("tasks.status", {"task_id": "t-1"}, "u-b")
        self.assertEqual(self.urls, [])

    def test_no_task_is_read_without_an_access_rule(self) -> None:
        self.assistant = assistant()
        self.assistant.session = SimpleNamespace(get=lambda *args, **kwargs: self.fail("the runtime must not be asked"))
        with self.assertRaises(PermissionError):
            self.assistant.skill_harness.skills.execute("tasks.status", {"task_id": "t-1"}, "u-a")


class WorkerSnapshotTests(unittest.TestCase):
    def test_the_snapshot_carries_load_but_not_task_identities(self) -> None:
        response = answering({
            "capabilities": {"boltz": {"online": True, "active_tasks": ["task-of-another-user"], "active_tasks_count": 1,
                                       "reserved_tasks": ["reserved-of-another-user"], "reserved_tasks_count": 1, "gpu_slots_total": 8}},
            "workers": [{"worker_id": "gpu@host", "task_id": "task-of-another-user"}],
            "servers": [{"id": "gpu@host"}],
        })
        subject = assistant()
        subject.session = SimpleNamespace(get=lambda url, headers, timeout: response)
        result = subject._worker_status_handler({})
        self.assertEqual(result["capabilities"]["boltz"], {
            "online": True, "active_tasks_count": 1, "reserved_tasks_count": 1, "gpu_slots_total": 8,
        })
        self.assertNotIn("another-user", json.dumps(result))

    def test_a_snapshot_without_capabilities_is_empty(self) -> None:
        subject = assistant()
        subject.session = SimpleNamespace(get=lambda url, headers, timeout: answering({"capabilities": []}))
        self.assertEqual(subject._worker_status_handler({}), {"ok": True, "capabilities": {}})


class CopilotSessionTests(unittest.TestCase):
    ROUTES = (
        ("post", "/vbio-api/copilot/turn", {}),
        ("post", "/vbio-api/copilot/stream", {}),
        ("post", "/vbio-api/copilot/steer", {"turn_key": "k", "text": "t"}),
        ("post", "/vbio-api/copilot/stop", {"turn_key": "k"}),
        ("post", "/vbio-api/copilot/complete", {"content": "x"}),
    )

    def test_every_copilot_route_needs_a_session(self) -> None:
        client = vbio_management_api.app.test_client()
        for method, path, body in self.ROUTES:
            with self.subTest(route=path):
                response = getattr(client, method)(path, json={**body, "user_id": "someone-else"})
                self.assertEqual(response.status_code, 401)
                self.assertIn("signed-in session", response.get_json()["error"])

    def test_a_turn_acts_as_the_signed_in_user(self) -> None:
        with patch.object(vbio_management_api.copilot_assistant, "plan_turn", return_value={"content": "ok", "actions": [], "state": "done"}) as plan, \
                patch.object(vbio_management_api, "_require_copilot_session", return_value=(None, "u-a")), \
                patch.object(vbio_management_api, "_copilot_is_configured", return_value=True):
            response = vbio_management_api.app.test_client().post("/vbio-api/copilot/turn", json={"user_id": "someone-else", "content": "hi"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(plan.call_args.kwargs["user_id"], "u-a")

    def test_the_image_route_needs_a_session(self) -> None:
        response = vbio_management_api.app.test_client().post(
            "/vbio-api/copilot/images", data={"file": (BytesIO(b"\x89PNG\r\n\x1a\n"), "a.png")})
        self.assertEqual(response.status_code, 401)

    def test_a_turn_carries_its_attached_and_earlier_images_to_the_planner(self) -> None:
        root = Path(tempfile.mkdtemp())
        png = b"\x89PNG\r\n\x1a\n" + bytes(32)
        client = vbio_management_api.app.test_client()
        with patch.object(vbio_management_api, "_require_copilot_session", return_value=(None, "u-a")), \
                patch.object(vbio_management_api, "_copilot_is_configured", return_value=True), \
                patch.object(vbio_management_api.copilot_images, "_root", root), \
                patch.object(vbio_management_api.copilot_assistant, "plan_turn", return_value={"content": "ok", "actions": [], "state": "done"}) as plan:
            uploaded = client.post("/vbio-api/copilot/images", data={"file": (BytesIO(png), "gel.png")})
            self.assertEqual(uploaded.status_code, 201)
            image = uploaded.get_json()
            self.assertEqual((image["type"], image["size"]), ("image/png", len(png)))
            refused = client.post("/vbio-api/copilot/images", data={"file": (BytesIO(b"<svg/>"), "s.svg")})
            self.assertEqual(refused.status_code, 400)
            older = b"\xff\xd8\xff\xe0" + bytes(16)
            earlier = client.post("/vbio-api/copilot/images", data={"file": (BytesIO(older), "old.jpg")}).get_json()
            gone = client.post("/vbio-api/copilot/turn", json={
                "content": "hi", "copilot_attachments": [{"id": "expired", "type": "image/png"}]})
            self.assertEqual(gone.status_code, 400)
            self.assertIn("no longer available", gone.get_json()["error"])
            client.post("/vbio-api/copilot/turn", json={"content": "hi", "copilot_attachments": [image],
                                                        "copilot_prior_images": [earlier["id"]]})
        self.assertEqual(plan.call_args.kwargs["images"], [
            "data:image/png;base64," + base64.b64encode(png).decode(),
            "data:image/jpeg;base64," + base64.b64encode(older).decode(),
        ])
        shutil.rmtree(root)

    def test_task_reachability_follows_the_gateway_access_model(self) -> None:
        row = {"id": "row-1", "project_id": "p-1"}
        with patch.object(vbio_management_api.task_store, "get_task_scope", return_value=row), \
                patch.object(vbio_management_api.auth_service, "task_access", side_effect=lambda user, task, write=False: "owner" if user == "u-a" else None):
            self.assertTrue(vbio_management_api._task_reachable("u-a", "t-1"))
            self.assertFalse(vbio_management_api._task_reachable("u-b", "t-1"))
        with patch.object(vbio_management_api.task_store, "get_task_scope", return_value=None):
            self.assertFalse(vbio_management_api._task_reachable("u-a", "missing"))


if __name__ == "__main__":
    unittest.main()
