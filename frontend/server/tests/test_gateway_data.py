"""The browser's data route: which identity reaches the database, what is forwarded, and
which requests are turned away before the database is consulted."""

from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api import gateway_data
from management_api.postgrest_client import PostgrestClient, _sign_jwt_hs256
from tests.test_gateway_session_access import FORMER_FRONTEND_TOKEN, PROJECT_TOKEN, GatewayHarness

SECRET = "unit-test-signing-secret"


def _claims(headers: dict[str, str]) -> dict:
    signed = headers["Authorization"].removeprefix("Bearer ").split(".")
    claims = json.loads(base64.urlsafe_b64decode(signed[1] + "=" * (-len(signed[1]) % 4)))
    claims["signature"] = signed[2]
    return claims


class PostgrestIdentityTests(unittest.TestCase):
    def _client(self) -> tuple[PostgrestClient, mock.Mock]:
        session = mock.Mock()
        client = PostgrestClient(base_url="http://postgrest.test/", jwt_secret=SECRET, timeout_seconds=3, session=session)
        return client, session

    def test_the_management_api_itself_runs_as_the_service_role(self) -> None:
        client, _ = self._client()
        claims = _claims(client.headers({"Prefer": "return=minimal"}))
        self.assertEqual((claims["role"], "user_id" in claims), ("service_role", False))
        self.assertEqual(client.headers()["Content-Type"], "application/json")

    def test_a_forwarded_request_runs_as_its_user(self) -> None:
        client, _ = self._client()
        claims = _claims(client.headers(user_id="u-1"))
        self.assertEqual((claims["role"], claims["user_id"]), ("authenticated", "u-1"))

    def test_tokens_are_short_lived_and_signed_with_the_configured_secret(self) -> None:
        client, _ = self._client()
        claims = _claims(client.headers())
        self.assertEqual(claims["exp"] - claims["iat"], PostgrestClient.JWT_LIFETIME_SECONDS)
        self.assertEqual(claims["signature"], _sign_jwt_hs256(SECRET, {k: v for k, v in claims.items() if k != "signature"}).split(".")[2])

    def test_a_missing_signing_secret_stops_startup(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "PGRST_JWT_SECRET"):
            PostgrestClient(base_url="http://postgrest.test", jwt_secret="  ", timeout_seconds=3, session=mock.Mock())

    def test_forward_keeps_method_query_and_body(self) -> None:
        client, session = self._client()
        client.forward(
            "PATCH",
            "project_tasks",
            user_id="u-1",
            timeout_seconds=14,
            query="id=eq.1&select=name&order=created_at.desc",
            headers={"Prefer": "return=representation", "Content-Type": "application/json"},
            body=b'{"name":"x"}',
        )
        session.request.assert_called_once_with(
            "PATCH",
            "http://postgrest.test/project_tasks?id=eq.1&select=name&order=created_at.desc",
            data=b'{"name":"x"}',
            headers=mock.ANY,
            timeout=14,
        )
        self.assertEqual(_claims(session.request.call_args.kwargs["headers"])["user_id"], "u-1")

    def test_forward_without_a_query_sends_no_question_mark(self) -> None:
        client, session = self._client()
        client.forward("GET", "projects", user_id="u-1", timeout_seconds=14)
        self.assertEqual(session.request.call_args.args, ("GET", "http://postgrest.test/projects"))


class DataRouteTests(GatewayHarness):
    def test_a_signed_in_user_reaches_the_data_as_the_user(self) -> None:
        response = self.call(
            "GET",
            "/vbio-api/data/projects?select=id&order=name&name=ilike.*50%25*",
            session="s-alice",
            headers={"Prefer": "count=exact", "Cookie": "vbio_session=whatever", "X-Api-Key": "not forwarded"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), [{"id": "P1"}])
        self.assertEqual(response.headers["Content-Range"], "0-0/1")
        self.assertEqual(response.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertNotIn("Content-Encoding", response.headers)
        forwarded = self.db.forwarded[-1]
        self.assertEqual(
            (forwarded["method"], forwarded["relation"], forwarded["user_id"], forwarded["query"]),
            ("GET", "projects", "u-alice", "select=id&order=name&name=ilike.*50%25*"),
        )
        self.assertEqual(forwarded["headers"], {"Prefer": "count=exact"})
        self.assertEqual(self.db.writes, [])

    def test_a_write_is_forwarded_with_its_body(self) -> None:
        self.call(
            "PATCH",
            "/vbio-api/data/projects?id=eq.P1",
            session="s-alice",
            data=json.dumps({"name": "renamed"}),
            headers={"Content-Type": "application/json", "Prefer": "return=representation"},
        )
        forwarded = self.db.forwarded[-1]
        self.assertEqual(forwarded["method"], "PATCH")
        self.assertEqual(forwarded["body"], b'{"name": "renamed"}')
        self.assertEqual(forwarded["headers"], {"Content-Type": "application/json", "Prefer": "return=representation"})
        self.assertEqual(self.db.writes, [])

    def test_without_a_session_nothing_reaches_the_database(self) -> None:
        anonymous = self.call("GET", "/vbio-api/data/projects")
        self.assertEqual((anonymous.status_code, anonymous.get_json()), (401, {"error": "Missing X-API-Token header"}))
        retired = self.call("GET", "/vbio-api/data/projects", token=FORMER_FRONTEND_TOKEN)
        self.assertEqual((retired.status_code, retired.get_json()), (403, {"error": "Invalid API token"}))
        token = self.call("GET", "/vbio-api/data/projects", token=PROJECT_TOKEN)
        self.assertEqual((token.status_code, token.get_json()), (403, {"error": "Data access requires a signed-in session"}))
        self.assertEqual(self.db.forwarded, [])

    def test_relations_outside_the_data_are_refused(self) -> None:
        for relation in ("api_tokens", "monitor_events", "vbio_readable_project_ids"):
            with self.subTest(relation=relation):
                response = self.call("GET", f"/vbio-api/data/{relation}", session="s-alice")
                self.assertEqual((response.status_code, response.get_json()), (404, {"error": "Unknown data relation"}))
        self.assertEqual(self.call("GET", "/vbio-api/data/rpc/monitor_task_statistics", session="s-alice").status_code, 404)
        self.assertEqual(self.db.forwarded, [])

    def test_an_upstream_error_is_passed_on_and_logged(self) -> None:
        self.db.forward_response = SimpleNamespace(
            status_code=500, ok=False, content=b'{"message":"operator does not exist"}',
            headers={"Content-Type": "application/json"}, text='{"message":"operator does not exist"}',
        )
        response = self.call("GET", "/vbio-api/data/projects", session="s-alice")
        self.assertEqual((response.status_code, response.get_json()), (500, {"message": "operator does not exist"}))
        self.gateway.logger.warning.assert_called_once()
        self.assertNotIn("Content-Range", response.headers)

    def test_an_upstream_that_does_not_answer_in_time_is_reported(self) -> None:
        self.db.forward = mock.Mock(side_effect=requests.Timeout("read timed out"))
        response = self.call("GET", "/vbio-api/data/projects", session="s-alice")
        self.assertEqual((response.status_code, response.get_json()), (504, {"error": "Upstream data request timed out"}))
        self.db.forward = mock.Mock(side_effect=requests.ConnectionError("connection refused"))
        response = self.call("GET", "/vbio-api/data/projects", session="s-alice")
        self.assertEqual(response.status_code, 500)
        self.gateway.logger.exception.assert_called_once()


if __name__ == "__main__":
    unittest.main()
