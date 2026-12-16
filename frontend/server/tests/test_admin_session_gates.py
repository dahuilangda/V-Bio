import unittest
from types import SimpleNamespace
from unittest import mock

from flask import Flask

import vbio_management_api
from management_api import auth_endpoints


class SessionGateTests(unittest.TestCase):
    def test_a_deactivated_user_is_rejected_by_every_management_session_route(self) -> None:
        server = SimpleNamespace(_session_stale_for_user=lambda claims, row: False)
        with mock.patch.object(auth_endpoints, "_server_helpers", return_value=server):
            self.assertIsNone(auth_endpoints._reject_stale_session({"id": "u-1", "deleted_at": "2026-01-01"}, {}))
            self.assertEqual(auth_endpoints._reject_stale_session({"id": "u-1", "deleted_at": None}, {}), {"id": "u-1", "deleted_at": None})

    def _jwt_admin_gate(self, user):
        claims = {"sub": "u-1", "iat": 1}
        app = Flask(__name__)
        with app.test_request_context("/vbio-api/admin/jwt-clients", headers={"X-VBio-Session": "session"}), \
                mock.patch.object(vbio_management_api, "_verify_management_session", return_value=claims), \
                mock.patch.object(vbio_management_api, "_find_user_by_id", return_value=user):
            return vbio_management_api._require_jwt_admin()

    def test_the_jwt_admin_gate_refuses_a_deactivated_or_unknown_user(self) -> None:
        self.assertIsNone(self._jwt_admin_gate({"id": "u-1", "deleted_at": None}))
        for user in ({"id": "u-1", "deleted_at": "2026-01-01"}, None):
            with self.subTest(user=user):
                response, status = self._jwt_admin_gate(user)
                self.assertEqual((status, response.get_json()["error"]), (403, "Management user is no longer active"))


if __name__ == "__main__":
    unittest.main()
