"""The gateway's route surface, frozen. A route added, moved or removed changes the manifest
on purpose, and every route scoped to a task is exercised by the session-access tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from flask import Flask

import vbio_management_api
from tests.test_gateway_session_access import _routes

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

GATEWAY_ROUTES = (
        "DELETE /vbio-api/admin/jwt-clients/<client_id>",
        "DELETE /vbio-api/data/<relation>",
        "DELETE /vbio-api/tasks/<task_id>",
        "DELETE /vbio-api/tokens/<token_id>",
        "GET /vbio-api/admin/cluster-overview",
        "GET /vbio-api/admin/jwt-clients",
        "GET /vbio-api/admin/monitor-stream",
        "GET /vbio-api/admin/users",
        "GET /vbio-api/api/export/tasks_excel/<export_id>/download",
        "GET /vbio-api/api/export/tasks_excel/<export_id>/status",
        "GET /vbio-api/api/lead_optimization/halo_backends",
        "GET /vbio-api/api/lead_optimization/halo_status/<task_id>",
        "GET /vbio-api/auth/me",
        "GET /vbio-api/auth/users/search",
        "GET /vbio-api/capabilities",
        "GET /vbio-api/copilot/config",
        "GET /vbio-api/copilot/settings",
        "GET /vbio-api/data/<relation>",
        "GET /vbio-api/healthz",
        "GET /vbio-api/project",
        "GET /vbio-api/results/<task_id>",
        "GET /vbio-api/results/<task_id>/screening",
        "GET /vbio-api/results/<task_id>/view",
        "GET /vbio-api/runtime_status",
        "GET /vbio-api/status/<task_id>",
        "GET /vbio-api/tasks/<task_id>/ccd",
        "GET /vbio-api/tasks/<task_id>/templates",
        "GET /vbio-api/tasks/<task_id>/workspace",
        "GET /vbio-api/tasks/runtime_index",
        "GET /vbio-api/tokens",
        "PATCH /vbio-api/admin/jwt-clients/<client_id>",
        "PATCH /vbio-api/admin/users/<user_id>",
        "PATCH /vbio-api/auth/profile",
        "PATCH /vbio-api/data/<relation>",
        "PATCH /vbio-api/tokens/<token_id>",
        "POST /vbio-api/admin/jwt-clients",
        "POST /vbio-api/admin/jwt-clients/<client_id>/rotate",
        "POST /vbio-api/admin/jwt-clients/<client_id>/token",
        "POST /vbio-api/admin/users",
        "POST /vbio-api/api/affinity/preview",
        "POST /vbio-api/api/affinity_train",
        "POST /vbio-api/api/boltz2score",
        "POST /vbio-api/api/export/tasks_excel",
        "POST /vbio-api/api/export/tasks_excel/<export_id>/cancel",
        "POST /vbio-api/api/lead_optimization/fragment_preview",
        "POST /vbio-api/api/lead_optimization/halo_optimize",
        "POST /vbio-api/api/lead_optimization/pocket_overlay",
        "POST /vbio-api/api/lead_optimization/reference_preview",
        "POST /vbio-api/api/lead_optimization/submit",
        "POST /vbio-api/auth/forgot-password",
        "POST /vbio-api/auth/jwt",
        "POST /vbio-api/auth/login",
        "POST /vbio-api/auth/management-session/refresh",
        "POST /vbio-api/auth/register",
        "POST /vbio-api/auth/reset-password",
        "POST /vbio-api/auth/users/by-ids",
        "POST /vbio-api/ccd/resolve",
        "POST /vbio-api/copilot/complete",
        "POST /vbio-api/copilot/settings",
        "POST /vbio-api/copilot/settings/test",
        "POST /vbio-api/copilot/steer",
        "POST /vbio-api/copilot/stop",
        "POST /vbio-api/copilot/stream",
        "POST /vbio-api/copilot/turn",
        "POST /vbio-api/data/<relation>",
        "POST /vbio-api/predict",
        "POST /vbio-api/status/batch",
        "POST /vbio-api/status/stubs",
        "POST /vbio-api/tokens",
        "POST /vbio-api/workspaces/import",
)


def _methods(rule) -> set:
    return rule.methods - {"HEAD", "OPTIONS"}


class GatewayRouteTests(unittest.TestCase):
    def test_the_route_surface_matches_the_manifest(self) -> None:
        registered = sorted(
            f"{method} {rule.rule}"
            for rule in vbio_management_api.app.url_map.iter_rules()
            if str(rule.rule).startswith("/vbio-api")
            for method in _methods(rule)
        )
        self.assertEqual(registered, list(GATEWAY_ROUTES))

    def test_every_task_scoped_route_is_exercised_by_the_access_tests(self) -> None:
        task_scoped = [
            rule for rule in GATEWAY_ROUTES
            if "<task_id>" in rule or rule.endswith(("/status/stubs", "/status/batch"))
        ]
        harness = Flask(__name__)
        _routes(harness, gateway=None)
        exercised = {
            f"{method} {rule.rule}" for rule in harness.url_map.iter_rules() for method in _methods(rule)
        }
        self.assertEqual([rule for rule in task_scoped if rule not in exercised], [])


if __name__ == "__main__":
    unittest.main()
