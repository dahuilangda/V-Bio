from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask, request

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api.auth_service import SESSION_TOKEN_CONTEXT, TokenContext
from management_api.gateway_capabilities import handle_capabilities
from management_api.gateway_task import forward_task_status_stubs
from management_api.runtime_proxy import RuntimeProxy, RuntimeProxyBusyError
from management_api.task_status_janitor import TaskStatusJanitor
from management_api.usage_tracker import UsageTracker


class UsageTrackerShutdownTests(unittest.TestCase):
    def test_shutdown_fallback_releases_semaphore_once(self) -> None:
        app = Flask(__name__)
        postgrest = mock.Mock()
        tracker = UsageTracker(postgrest, mock.Mock())
        tracker._executor.shutdown(wait=True)
        token = TokenContext("tok-1", "u-1", "test", "p-1", True, False, False)
        with app.test_request_context("/vbio-api/predict", method="POST"):
            tracker.record_usage(
                token,
                action="predict",
                status_code=200,
                succeeded=True,
                started_at=0.0,
                project_id="p-1",
                task_id="t-1",
            )
        self.assertEqual(tracker._queue_slots._value, UsageTracker._QUEUE_MAX_ENTRIES)
        self.assertEqual(postgrest.request.call_count, 2)

    def test_signed_in_session_is_not_recorded(self) -> None:
        app = Flask(__name__)
        postgrest = mock.Mock()
        tracker = UsageTracker(postgrest, mock.Mock())
        with app.test_request_context("/vbio-api/status/t-1"):
            tracker.record_usage(
                SESSION_TOKEN_CONTEXT,
                action="read_status",
                status_code=200,
                succeeded=True,
                started_at=0.0,
                project_id="p-1",
                task_id="t-1",
            )
        self.assertEqual(postgrest.request.call_count, 0)
        self.assertEqual(tracker._queue_slots._value, UsageTracker._QUEUE_MAX_ENTRIES)


class RuntimeProxyMultipartTests(unittest.TestCase):
    def test_predict_forwards_msa_mode_once(self) -> None:
        app = Flask(__name__)
        session = mock.Mock()
        session.post.return_value = SimpleNamespace(status_code=202)
        proxy = RuntimeProxy(
            runtime_api_base_url="http://127.0.0.1:5000",
            runtime_api_token="tok",
            runtime_timeout_seconds=10,
            session=session,
            logger=mock.Mock(),
            form_fields_internal={"project_id", "task_name", "task_summary", "operation_mode"},
            default_protenix_predict_seed=42,
        )
        with app.test_request_context(
            "/vbio-api/predict",
            method="POST",
            data={
                "backend": "protenix",
                "msa_mode": " mmseqs2 ",
                "use_msa_server": "true",
                "yaml_file": (io.BytesIO(b"sequences:\n  - protein: {id: A, sequence: ACDE}\n"), "in.yaml"),
            },
            content_type="multipart/form-data",
        ):
            proxy.proxy_multipart(request, "/predict")
        forwarded = session.post.call_args.kwargs["data"]
        msa_entries = [item for item in forwarded if item[0] == "msa_mode"]
        self.assertEqual(msa_entries, [("msa_mode", "mmseqs2")])

    def test_the_submitter_travels_in_a_header_the_client_cannot_set(self) -> None:
        app = Flask(__name__)
        session = mock.Mock()
        session.post.return_value = SimpleNamespace(status_code=202)
        session.get.return_value = SimpleNamespace(status_code=200)
        proxy = RuntimeProxy(
            runtime_api_base_url="http://127.0.0.1:5000",
            runtime_api_token="tok",
            runtime_timeout_seconds=10,
            session=session,
            logger=mock.Mock(),
            form_fields_internal=set(),
            default_protenix_predict_seed=42,
        )
        with app.test_request_context(
            "/vbio-api/predict",
            method="POST",
            data={
                "backend": "protenix",
                "yaml_file": (io.BytesIO(b"sequences:\n  - protein: {id: A, sequence: ACDE}\n"), "in.yaml"),
            },
            content_type="multipart/form-data",
            headers={"X-VBio-Submitter": "someone-else"},
        ):
            proxy.proxy_multipart(request, "/predict", submitter="u-1")
            proxy.proxy_post_json("/predict", {}, submitter="u-1")
            proxy.proxy_get("/status/t-1", {}, submitter="u-1")
            sent = [call.kwargs["headers"] for call in session.post.call_args_list] + [session.get.call_args.kwargs["headers"]]
            self.assertEqual([headers.get("X-VBio-Submitter") for headers in sent], ["u-1"] * 3)
            session.post.reset_mock()
            proxy.proxy_multipart(request, "/predict")
            self.assertNotIn("X-VBio-Submitter", session.post.call_args.kwargs["headers"], "a client's own header is not passed on")


class GatewayErrorHandlingTests(unittest.TestCase):
    def _gateway(self, exc: Exception):
        gw = mock.Mock()
        gw._read_project_id_from_query.return_value = "p-1"
        caller = TokenContext("tok-1", "user-1", "project token", "project-1", True, True, True)
        gw._authorize_project_read.return_value = caller
        gw.auth_service.validate_token.return_value = caller
        gw.task_store.find_project_tasks.return_value = {"t1": {"id": "row-1", "project_id": "project-1", "task_id": "t1"}}
        gw._proxy_post_json.side_effect = exc
        gw._proxy_get.side_effect = exc
        return gw

    def test_status_stubs_handles_busy_and_unexpected_errors(self) -> None:
        app = Flask(__name__)
        for exc, expected in ((RuntimeProxyBusyError("busy"), 429), (RuntimeError("boom"), 500)):
            gw = self._gateway(exc)
            with app.test_request_context("/vbio-api/status/stubs", method="POST", json={"task_ids": ["t1"]}):
                _resp, status = forward_task_status_stubs(gw)
            self.assertEqual(status, expected)
            gw._record_usage.assert_called_once()

    def test_capabilities_handles_unexpected_errors(self) -> None:
        app = Flask(__name__)
        gw = self._gateway(RuntimeError("boom"))
        with app.test_request_context("/vbio-api/capabilities", method="GET"):
            _resp, status = handle_capabilities(gw)
        self.assertEqual(status, 500)
        gw._record_usage.assert_called_once()


class JanitorSessionTests(unittest.TestCase):
    def test_uses_injected_session_and_logs_once_per_sweep(self) -> None:
        session = mock.Mock()
        response = mock.Mock()
        response.json.return_value = {"statuses": [{"task_id": "t1", "state": "SUCCESS", "info": {}}]}
        session.post.return_value = response
        postgrest = mock.Mock()
        postgrest.request.return_value = [
            {"id": "r1", "project_id": "p1", "task_id": "t1", "backend": "protenix", "created_at": "2026-01-01T00:00:00Z"},
            {"id": "r2", "project_id": "p2", "task_id": "t2", "backend": "protenix", "created_at": "2026-01-01T00:00:00Z"},
        ]
        store = mock.Mock()
        store.reconcile_terminal_rows.return_value = 1
        store.fail_lost_rows.return_value = 0
        logger = mock.Mock()
        janitor = TaskStatusJanitor(
            postgrest=postgrest,
            task_store=store,
            runtime_api_base_url="http://127.0.0.1:5000",
            runtime_api_token="tok",
            lock_path="/tmp/vbio-janitor-session-test.lock",
            logger=logger,
            session=session,
        )
        janitor._sweep_once()
        self.assertEqual(session.post.call_count, 2)
        self.assertEqual(logger.info.call_count, 1)


if __name__ == "__main__":
    unittest.main()
