from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import vbio_management_api


class ProjectRouteCredentialTests(unittest.TestCase):
    def test_credentials_decide_between_401_and_403(self) -> None:
        client = vbio_management_api.app.test_client()
        missing = client.get("/vbio-api/project?project_id=00000000-0000-0000-0000-000000000000")
        self.assertEqual((missing.status_code, missing.get_json()), (401, {"error": "Missing X-API-Token header"}))
        unknown = client.get(
            "/vbio-api/project?project_id=00000000-0000-0000-0000-000000000000", headers={"X-API-Token": "unknown-token"}
        )
        self.assertEqual((unknown.status_code, unknown.get_json()), (403, {"error": "Invalid API token"}))


if __name__ == "__main__":
    unittest.main()
