from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api import auth_endpoints, ccd_download, task_files
from tests.gateway_stub import gateway


class FakePostgrest:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls = []

    def request(self, method, table, **kwargs):
        self.calls.append((method, table, kwargs))
        return self.handler(method, table, kwargs)


class FakeServerHelpers:
    def __init__(self) -> None:
        self.issued = []

    def _verify_password(self, password, username, password_hash):
        return password == "correct-old-pass"

    def _hash_password_scrypt(self, password):
        return f"scrypt:{password}"

    def _is_super_admin(self, username, email):
        return username == "root"

    def _require_platform_admin(self):
        return None

    def _session_stale_for_user(self, claims, user):
        epoch = user.get("sessions_valid_after")
        if epoch is None:
            return False
        return float(claims.get("iat") or 0) < float(epoch)

    def _issue_management_session(self, *, user_id, username, email, issued_at=None):
        ts = float(time.time() if issued_at is None else issued_at)
        self.issued.append({"user_id": user_id, "username": username, "email": email, "iat": ts})
        return f"session-token-{ts}"


class AuthEndpointsSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Flask(__name__)
        self.owner_id = str(uuid.uuid4())
        self.other_id = str(uuid.uuid4())
        self.project_id = str(uuid.uuid4())
        self.helpers = FakeServerHelpers()

    def _gateway(self, handler):
        postgrest = FakePostgrest(handler)
        return SimpleNamespace(auth_service=SimpleNamespace(postgrest=postgrest)), postgrest

    def test_create_token_denies_unrelated_user(self) -> None:
        def handler(method, table, kwargs):
            if table == "projects":
                return [{"id": self.project_id, "user_id": self.owner_id}]
            if table == "project_shares":
                return []
            return []

        gateway, postgrest = self._gateway(handler)
        caller = {"id": self.other_id, "username": "bob", "email": "bob@x.io", "is_admin": False}
        with self.app.test_request_context("/vbio-api/tokens", method="POST", json={"project_id": self.project_id}):
            with mock.patch.object(auth_endpoints, "_session_user", return_value=caller), \
                 mock.patch.object(auth_endpoints, "_server_helpers", return_value=self.helpers):
                resp, status = auth_endpoints.handle_create_token(gateway)

        self.assertEqual(status, 403)
        self.assertFalse(any(t == "api_tokens" for _, t, _ in postgrest.calls))

    def test_update_token_keeps_active_flag_in_step_with_revocation(self) -> None:
        for revoked_at, is_active in (("2026-12-13T00:00:00Z", False), (None, True)):
            def handler(method, table, kwargs):
                return [{"id": "token-1", "revoked_at": revoked_at, "is_active": is_active}]

            gateway, postgrest = self._gateway(handler)
            caller = {"id": self.owner_id, "username": "alice", "email": "alice@x.io", "is_admin": False}
            token_id = "token-1"
            with self.app.test_request_context(f"/vbio-api/tokens/{token_id}", method="PATCH", json={"revoked_at": revoked_at}):
                with mock.patch.object(auth_endpoints, "_session_user", return_value=caller):
                    resp, status = auth_endpoints.handle_update_token(gateway, token_id)

            self.assertEqual(status, 200)
            payload = next(kwargs["payload"] for method, table, kwargs in postgrest.calls if table == "api_tokens")
            self.assertEqual(payload, {"revoked_at": revoked_at, "is_active": is_active})

    def test_create_token_allows_project_owner_and_shared_editor(self) -> None:
        for is_owner in (True, False):
            def handler(method, table, kwargs, _is_owner=is_owner):
                if table == "projects":
                    return [{"id": self.project_id, "user_id": self.owner_id}]
                if table == "project_shares":
                    return [] if _is_owner else [{"id": str(uuid.uuid4())}]
                if table == "api_tokens" and method == "POST":
                    return [{"id": str(uuid.uuid4()), **kwargs["payload"]}]
                return []

            gateway, _ = self._gateway(handler)
            caller_id = self.owner_id if is_owner else self.other_id
            caller = {"id": caller_id, "username": "user", "email": None, "is_admin": False}
            with self.app.test_request_context(
                "/vbio-api/tokens", method="POST", json={"project_id": self.project_id, "name": "ci"}
            ):
                with mock.patch.object(auth_endpoints, "_session_user", return_value=caller), \
                     mock.patch.object(auth_endpoints, "_server_helpers", return_value=self.helpers):
                    resp, status = auth_endpoints.handle_create_token(gateway)
            self.assertEqual(status, 201)
            self.assertIn("token_plain", resp.get_json())

    def test_users_by_ids_rejects_malformed_ids(self) -> None:
        gateway, postgrest = self._gateway(lambda m, t, k: [])
        caller = {"id": self.owner_id, "username": "alice"}
        with self.app.test_request_context(
            "/vbio-api/auth/users/by-ids",
            method="POST",
            json={"ids": [self.owner_id, "not-a-uuid),is_admin.eq.true"]},
        ):
            with mock.patch.object(auth_endpoints, "_session_user", return_value=caller):
                _resp, status = auth_endpoints.handle_users_by_ids(gateway)

        self.assertEqual(status, 400)
        self.assertEqual(postgrest.calls, [])

    def test_users_search_quotes_and_escapes_postgrest_metacharacters(self) -> None:
        gateway, postgrest = self._gateway(lambda m, t, k: [])
        caller = {"id": self.owner_id, "username": "alice"}
        injected = 'a),is_admin.eq.true,username.ilike.("%_'
        with self.app.test_request_context(f"/vbio-api/auth/users/search?q={injected}"):
            with mock.patch.object(auth_endpoints, "_session_user", return_value=caller):
                _resp, status = auth_endpoints.handle_users_search(gateway)

        self.assertEqual(status, 200)
        or_clause = postgrest.calls[0][2]["query"]["or"]
        expected_like = '"*a),is\\\\_admin.eq.true,username.ilike.(\\"\\\\%\\\\_*"'
        self.assertEqual(
            or_clause,
            f"(username.ilike.{expected_like},name.ilike.{expected_like},email.ilike.{expected_like})",
        )

    def test_users_search_wildcard_only_returns_empty_without_query(self) -> None:
        gateway, postgrest = self._gateway(lambda m, t, k: [])
        caller = {"id": self.owner_id, "username": "alice"}
        with self.app.test_request_context("/vbio-api/auth/users/search?q=***"):
            with mock.patch.object(auth_endpoints, "_session_user", return_value=caller):
                resp, status = auth_endpoints.handle_users_search(gateway)

        self.assertEqual(status, 200)
        self.assertEqual(resp.get_json(), {"users": []})
        self.assertEqual(postgrest.calls, [])

    def test_profile_password_change_rotates_sessions_valid_after_and_returns_fresh_token(self) -> None:
        user_row = {"id": self.owner_id, "username": "alice", "email": "a@b.io", "password_hash": "h"}

        def handler(method, table, kwargs):
            if method == "PATCH" and table == "app_users":
                return [{**user_row, **kwargs["payload"]}]
            return []

        gateway, postgrest = self._gateway(handler)
        with self.app.test_request_context(
            "/vbio-api/auth/profile",
            method="PATCH",
            json={"current_password": "correct-old-pass", "password": "new-secure-password"},
        ):
            with mock.patch.object(auth_endpoints, "_session_user", return_value=user_row), \
                 mock.patch.object(auth_endpoints, "_server_helpers", return_value=self.helpers):
                resp, status = auth_endpoints.handle_update_profile(gateway)

        self.assertEqual(status, 200)
        patch = postgrest.calls[0][2]["payload"]
        self.assertIn("sessions_valid_after", patch)
        body = resp.get_json()
        self.assertIn("managementToken", body)
        self.assertGreaterEqual(self.helpers.issued[0]["iat"], patch["sessions_valid_after"])
        self.assertTrue(
            self.helpers._session_stale_for_user({"iat": patch["sessions_valid_after"] - 1.0}, patch)
        )
        self.assertFalse(
            self.helpers._session_stale_for_user({"iat": self.helpers.issued[0]["iat"]}, patch)
        )

    def test_admin_password_reset_sets_sessions_valid_after(self) -> None:
        def handler(method, table, kwargs):
            if method == "PATCH" and table == "app_users":
                return [{"id": self.other_id, "username": "bob", **kwargs["payload"]}]
            return []

        gateway, postgrest = self._gateway(handler)
        with self.app.test_request_context(
            f"/vbio-api/admin/users/{self.other_id}",
            method="PATCH",
            json={"password": "new-admin-reset-pass", "is_admin": False},
        ):
            with mock.patch.object(auth_endpoints, "_server_helpers", return_value=self.helpers):
                _resp, status = auth_endpoints.handle_admin_update_user(gateway, self.other_id)

        self.assertEqual(status, 200)
        patch = postgrest.calls[0][2]["payload"]
        self.assertIn("sessions_valid_after", patch)
        self.assertIs(patch["is_admin"], False)

    def test_admin_deactivation_invalidates_sessions_and_revokes_api_tokens(self) -> None:
        def handler(method, table, kwargs):
            if method == "PATCH" and table == "app_users":
                return [{"id": self.other_id, "username": "bob", **kwargs["payload"]}]
            return []

        gateway, postgrest = self._gateway(handler)
        with self.app.test_request_context(
            f"/vbio-api/admin/users/{self.other_id}", method="PATCH", json={"deleted_at": "2026-02-03T04:05:06Z"}
        ):
            with mock.patch.object(auth_endpoints, "_server_helpers", return_value=self.helpers):
                _resp, status = auth_endpoints.handle_admin_update_user(gateway, self.other_id)

        self.assertEqual(status, 200)
        users, tokens = postgrest.calls[0], postgrest.calls[1]
        self.assertEqual(users[:2], ("PATCH", "app_users"))
        self.assertIn("sessions_valid_after", users[2]["payload"])
        self.assertEqual(tokens[:2], ("PATCH", "api_tokens"))
        self.assertEqual((tokens[2]["payload"], tokens[2]["query"]), (
            {"is_active": False, "revoked_at": "2026-02-03T04:05:06Z"},
            {"user_id": f"eq.{self.other_id}", "revoked_at": "is.null"},
        ))


class CcdDownloadSecurityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Flask(__name__)

    def test_rejects_path_traversal_and_header_injection(self) -> None:
        stub = gateway(task_store=None)
        for bad_id in ("../etc", "..", "a/b", 'abc"\r\nX-Injected: 1', ""):
            with self.app.test_request_context("/vbio-api/tasks/x/ccd"):
                _resp, status = ccd_download.build_task_ccd_response(stub, bad_id)
                self.assertEqual(status, 400, msg=f"expected 400 for {bad_id!r}")

    def test_blocks_symlink_escape_outside_results_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results"
            outside = Path(tmp) / "outside"
            (results / "protenix").mkdir(parents=True)
            (outside / "runtime" / "ccd").mkdir(parents=True)
            (outside / "runtime" / "ccd" / ccd_download.CCD_MEMBER).write_text("data_LIG\n", encoding="utf-8")
            os.symlink(outside, results / "protenix" / "escape-task")
            with mock.patch.object(task_files, "RESULTS_ROOT", str(results)):
                self.assertIsNone(ccd_download._recorded_ccd(results, "escape-task"))

if __name__ == "__main__":
    unittest.main()
