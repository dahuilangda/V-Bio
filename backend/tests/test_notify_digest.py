"""Digest-batching behavior for task notification emails (mailer)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.services import mailer, task_email


class FakePipeline:
    def __init__(self, client):
        self.client = client
        self._ops = []

    def lrange(self, key, start, end):
        self._ops.append(lambda: self.client.lrange(key, start, end))
        return self

    def delete(self, key):
        self._ops.append(lambda: self.client.delete(key))
        return self

    def rpush(self, key, value):
        self._ops.append(lambda: self.client.rpush(key, value))
        return self

    def execute(self):
        return [op() for op in self._ops]


class FakeRedis:
    def __init__(self):
        self.store: dict[str, str] = {}
        self.lists: dict[str, list[str]] = {}

    def pipeline(self, transaction=True):
        return FakePipeline(self)

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    def set(self, key, value, ex=None, nx=False):
        if nx and key in self.store:
            return None
        self.store[key] = value
        return True

    def lrange(self, key, start, end):
        items = self.lists.get(key, [])
        if end == -1:
            return list(items[start:])
        return list(items[start:end + 1])

    def delete(self, key):
        return self.lists.pop(key, None) is not None


class DigestWindowTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeRedis()
        self.sent: list[tuple[str, str, str]] = []
        send_patch = mock.patch.object(
            mailer, "send_smtp", side_effect=self._capture_send)
        send_patch.start()
        self.addCleanup(send_patch.stop)

    def _capture_send(self, to, subject, body, html):
        self.sent.append((to, subject, body))
        return True

    def _enqueue(self, n):
        sent_tasks = []
        with mock.patch.object(mailer, "digest_window_seconds", return_value=900), \
             mock.patch("backend.core.celery_app.celery_app") as celery_app, \
             mock.patch("gpu_manager.get_redis_client", return_value=self.fake):
            celery_app.send_task.side_effect = (
                lambda name, args, countdown, queue=None: sent_tasks.append((name, args, countdown, queue))
            )
            for i in range(n):
                mailer._enqueue_digest_event(
                    to_email="user@example.com",
                    task_id=f"task-{i}", state="SUCCESS",
                    task_kind="dock", project_id="p1")
        return sent_tasks

    def test_first_event_claims_window_and_schedules_flush(self):
        scheduled = self._enqueue(1)
        self.assertEqual(len(scheduled), 1)
        name, args, countdown, queue = scheduled[0]
        self.assertEqual(name, "backend.worker.tasks.flush_notification_digest")
        self.assertEqual(args, ["user@example.com"])
        self.assertEqual(countdown, 900)
        self.assertEqual(queue, "cap.export.default")
        self.assertEqual(len(self.fake.lists["vbio:notify:pending:user@example.com"]), 1)

    def test_events_within_window_do_not_reschedule(self):
        scheduled = self._enqueue(5)
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(len(self.fake.lists["vbio:notify:pending:user@example.com"]), 5)

    def test_flush_drains_and_batches_into_one_email(self):
        self._enqueue(3)
        with mock.patch("gpu_manager.get_redis_client", return_value=self.fake), \
             mock.patch.object(mailer, "_smtp_configured", return_value=True):
            ok = mailer.flush_notification_digest("user@example.com")
        self.assertTrue(ok)
        self.assertEqual(len(self.sent), 1)
        to, subject, body = self.sent[0]
        self.assertIn("3 tasks", subject)
        self.assertIn("task-0", body)
        self.assertIn("task-2", body)
        self.assertIn("Results ready (3)", body)
        self.assertNotIn("terminal state", body)
        self.assertNotIn("vbio:notify:pending:user@example.com", self.fake.lists)

    @mock.patch.object(mailer.config, "FRONTEND_URL", "https://vbio.example/")
    def test_one_task_in_window_links_to_its_results(self):
        self._enqueue(1)
        with mock.patch("gpu_manager.get_redis_client", return_value=self.fake):
            mailer.flush_notification_digest("user@example.com")
        _, subject, body = self.sent[0]
        self.assertEqual(subject, "[V-Bio] Results ready · Docking #task-0")
        self.assertIn("https://vbio.example/projects/p1?tab=results&task_id=task-0", body)
        self.assertNotIn("batch", body.lower())

    @mock.patch.object(mailer.config, "FRONTEND_URL", "https://vbio.example")
    def test_failures_take_priority_when_digest_is_full(self):
        events = [
            {"task_id": "ok", "state": "SUCCESS", "kind": "prediction"},
            {"task_id": "a&b", "state": "FAILURE", "project_id": "project one", "name": "Run B"},
        ]
        message = task_email.render_notification(events, 1)
        subject, body = message.subject, message.text
        self.assertEqual(subject, "[V-Bio] 2 tasks · 1 completed, 1 failed")
        self.assertIn("Run B", body)
        self.assertIn("/projects/project%20one?tab=components&task_id=a%26b", body)
        self.assertIn("Showing 1 of 2 tasks", body)
        self.assertNotIn("View results", body)

    @mock.patch.object(mailer.config, "FRONTEND_URL", "")
    def test_direct_email_uses_task_and_project_names(self):
        from backend.worker.task_support import notify_task_terminal
        context = task_email.notification_context({
            "notify_task_name": "Run 1\r\nRepeat", "notify_project_name": "Study A",
        })
        args = {
            "notify_email": "user@example.com", "notify_context": context,
            "workflow": "prediction", "backend": "alphafold3",
        }
        with mock.patch.object(mailer, "digest_window_seconds", return_value=0), \
             mock.patch.object(mailer, "_smtp_configured", return_value=True):
            notify_task_terminal(args, "test-task-123", "SUCCESS", "prediction")
        _, subject, body = self.sent[0]
        self.assertEqual(subject, "[V-Bio] Results ready · Run 1 Repeat")
        self.assertIn("Study A · Structure prediction · AlphaFold 3", body)
        self.assertIn("test-task-123", body)
        self.assertNotIn("http", body)

    def test_names_are_bounded_and_legacy_rows_remain_readable(self):
        context = task_email.notification_context({"notify_task_name": "x" * 300})
        self.assertEqual(len(context["name"]), 100)
        body = task_email.render_notification([{
            "kind": "prediction", "task_id": "legacy-id", "state": "FAILURE", "time": "04:30:00"
        }], 50).text
        self.assertIn("04:30:00 UTC", body)
        self.assertIn("legacy-id", body)
        self.assertNotIn("FAILURE", body)

    def test_flush_empty_queue_sends_nothing(self):
        with mock.patch("gpu_manager.get_redis_client", return_value=self.fake):
            ok = mailer.flush_notification_digest("user@example.com")
        self.assertTrue(ok)
        self.assertEqual(self.sent, [])

    def test_digest_overflow_line(self):
        self._enqueue(5)
        with mock.patch.object(mailer, "_DIGEST_MAX_ROWS", 3), \
             mock.patch("gpu_manager.get_redis_client", return_value=self.fake), \
             mock.patch.object(mailer, "_smtp_configured", return_value=True):
            mailer.flush_notification_digest("user@example.com")
        _, subject, body = self.sent[0]
        self.assertIn("5 tasks", subject)
        self.assertIn("5 tasks", body)
        self.assertIn("Showing 3 of 5 tasks", body)

    def test_send_task_notification_uses_digest_when_enabled(self):
        with mock.patch.object(mailer, "digest_window_seconds", return_value=900), \
             mock.patch.object(mailer, "_enqueue_digest_event") as enqueue:
            mailer.send_task_notification(
                to_email="u@x.com", task_id="t", state="SUCCESS", task_kind="dock")
        enqueue.assert_called_once()

    def test_send_task_notification_immediate_when_disabled(self):
        with mock.patch.object(mailer, "digest_window_seconds", return_value=0), \
             mock.patch.object(mailer, "_send_task_email_direct") as direct:
            mailer.send_task_notification(
                to_email="u@x.com", task_id="t", state="SUCCESS", task_kind="dock")
        direct.assert_called_once()


if __name__ == "__main__":
    unittest.main()
