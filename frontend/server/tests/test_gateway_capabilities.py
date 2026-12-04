from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from management_api.auth_service import SESSION_TOKEN_CONTEXT
from management_api.gateway_capabilities import handle_capabilities, handle_ccd_resolve


def _gateway(seen: dict):
    def proxy_get(path, query):
        seen["get"] = path
        return SimpleNamespace(status_code=200)

    def proxy_post_json(path, payload):
        seen["post"] = (path, payload)
        return SimpleNamespace(status_code=400)

    def record_usage(token, **kwargs):
        seen["usage"].append((kwargs["action"], kwargs["status_code"], kwargs["project_id"]))

    return SimpleNamespace(
        _read_project_id_from_query=lambda: "project-1",
        auth_service=SimpleNamespace(validate_token=lambda token: SESSION_TOKEN_CONTEXT),
        _authorize_project_read=lambda *_a, **_k: SimpleNamespace(token="t", is_session=False),
        _proxy_get=proxy_get,
        _proxy_post_json=proxy_post_json,
        _build_flask_response=lambda upstream: ("body", upstream.status_code),
        _record_usage=record_usage,
        _forbidden=lambda *a, **_k: ("forbidden", 403),
        logger=mock.Mock(),
    )


class GatewayCapabilitiesTests(unittest.TestCase):
    def test_capabilities_are_read_from_the_runtime(self) -> None:
        seen: dict = {"usage": []}
        with Flask(__name__).test_request_context("/vbio-api/capabilities?project_id=project-1"):
            self.assertEqual(handle_capabilities(_gateway(seen)), ("body", 200))
        self.assertEqual(seen["get"], "/capabilities")
        self.assertEqual(seen["usage"], [("read_capabilities", 200, "project-1")])

    def test_resolve_posts_the_molecules_and_returns_the_runtime_status(self) -> None:
        seen: dict = {"usage": []}
        payload = {"backend": "protenix", "molecules": [{"smiles": "NCC(=O)O", "base_residue": "G"}]}
        with Flask(__name__).test_request_context(
                "/vbio-api/ccd/resolve?project_id=project-1", method="POST", json=payload):
            self.assertEqual(handle_ccd_resolve(_gateway(seen)), ("body", 400))
        self.assertEqual(seen["post"], ("/ccd/resolve", payload))
        self.assertEqual(seen["usage"], [("resolve_ccd", 400, "project-1")])

    def test_a_rejected_token_never_reaches_the_runtime(self) -> None:
        gateway = _gateway({"usage": []})
        gateway._proxy_get = mock.Mock()
        gateway._authorize_project_read = mock.Mock(side_effect=PermissionError("denied"))
        with Flask(__name__).test_request_context("/vbio-api/capabilities?project_id=project-1"):
            self.assertEqual(handle_capabilities(gateway), ("forbidden", 403))
        gateway._proxy_get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
