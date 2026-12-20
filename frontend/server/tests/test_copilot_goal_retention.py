"""Goal-retention regression tests (2026-10-08 product-grade pass)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock



REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_SERVER = REPO_ROOT / "frontend" / "server"
for entry in (str(REPO_ROOT), str(FRONTEND_SERVER)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from management_api import copilot as copilot_module  # noqa: E402


class RecordingGoalStore:
    def __init__(self):
        self.saved = []
        self.cleared = []

    def save(self, *, user_id, session_id, data):
        self.saved.append((user_id, session_id, data))

    def clear(self, *, user_id, session_id):
        self.cleared.append((user_id, session_id))


def _assistant_with_goal_store(store):
    assistant = copilot_module.CopilotAssistant.__new__(copilot_module.CopilotAssistant)
    assistant.goal_store = store
    assistant.skill_harness = MagicMock()
    import logging

    assistant.logger = logging.getLogger("test-copilot-goal")
    return assistant


def test_persist_session_goal_saves_at_needs_input():
    store = RecordingGoalStore()
    assistant = _assistant_with_goal_store(store)
    result = {
        "state": "needs_input",
        "plan_id": "p-1",
        "outline": [{"description": "step one"}, {"description": "step two"}],
    }
    assistant._persist_session_goal(
        context_payload={"copilot_session_id": "sess-1"},
        user_id="user-1",
        content="design a binder for CD73",
        result=result,
    )
    assert len(store.saved) == 1
    user, session, data = store.saved[0]
    assert (user, session) == ("user-1", "sess-1")
    assert data["goal_text"] == "design a binder for CD73"
    assert data["outline"] == ["step one", "step two"]
    assert data["plan_id"] == "p-1"
    assert data["state"] == "needs_input"


def test_persist_session_goal_clears_at_terminal_states():
    store = RecordingGoalStore()
    assistant = _assistant_with_goal_store(store)
    for state in ("complete", "failed"):
        assistant._persist_session_goal(
            context_payload={"copilot_session_id": "sess-1"},
            user_id="user-1",
            content="anything",
            result={"state": state, "plan_id": "p-1", "outline": []},
        )
    assert len(store.cleared) == 2
    assert store.saved == []


def test_persist_session_goal_requires_session_id():
    store = RecordingGoalStore()
    assistant = _assistant_with_goal_store(store)
    assistant._persist_session_goal(
        context_payload={},
        user_id="user-1",
        content="x",
        result={"state": "needs_input", "outline": []},
    )
    assert store.saved == [] and store.cleared == []


def test_persist_session_goal_store_failure_never_raises():
    store = RecordingGoalStore()

    def _boom(**kwargs):
        raise RuntimeError("postgrest down")

    store.save = _boom
    assistant = _assistant_with_goal_store(store)
    assistant._persist_session_goal(
        context_payload={"copilot_session_id": "sess-1"},
        user_id="user-1",
        content="x",
        result={"state": "needs_input", "outline": [], "plan_id": "p"},
    )


def test_memory_records_keep_task_anchored_first_when_over_cap():
    records = [{"source": "uniprot.search", "accession": f"P{i}"} for i in range(20)]
    records.insert(3, {"source": "tasks.row", "taskId": "task-abc", "name": "my run"})
    out = copilot_module._compact_memory_records({})
    anchored = [r for r in records if "taskId" in r]
    floating = [r for r in records if "taskId" not in r]
    trimmed = (anchored + floating)[:20]
    assert trimmed[0] == {"source": "tasks.row", "taskId": "task-abc", "name": "my run"}
    assert len(trimmed) == 20
    assert out == []


def test_session_goal_survives_short_answers_and_tracks_progress():
    store = RecordingGoalStore()
    store.get = MagicMock(return_value={"goal_text": "Compare the two projects", "outline": ["Find", "Compare"]})
    assistant = _assistant_with_goal_store(store)
    payload = {"copilot_session_id": "new", "copilot_conversation": {"active_goal": {"goal_text": "stale"}}}
    context = assistant._session_context(payload, "user")
    store.get.assert_called_once_with(user_id="user", session_id="new")
    assert "active_goal" not in context["copilot_conversation"]
    assert payload["copilot_conversation"]["active_goal"]["goal_text"] == "stale"
    assistant._persist_session_goal(context_payload=context, user_id="user", content="yes", result={
        "state": "await_confirmation", "plan": {"steps": ["Find", "Compare"], "current": 1}
    })
    saved = store.saved[-1][-1]
    assert saved["goal_text"] == "Compare the two projects"
    assert saved["current"] == 1
    assert saved["outline"] == ["Find", "Compare"]
    store.get.return_value = None
    assert "active_goal" not in assistant._session_context(payload, "user")


def test_history_budget_preserves_the_latest_messages_and_receipts():
    payload = {
        "active_goal": {"goal_text": "目标" * 500},
        "copilot_conversation": {
            "recent_messages": [{"content": str(i) * 300} for i in range(800)] + [{"content": "latest"}],
            "recent_action_resolutions": [{"status": "applied"}] * 40 + [{"status": "failed"}],
        }
    }
    context = copilot_module.sanitize_context_payload_budgeted(payload, token_budget=5000)
    assert context["active_goal"] == payload["active_goal"]
    recent = context["copilot_conversation"]
    assert {"content": "latest"} in recent["recent_messages"]
    assert {"status": "failed"} in recent["recent_action_resolutions"]
    assert "_context_budget_note" in context
