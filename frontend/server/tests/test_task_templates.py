from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask, request

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from management_api import task_files, task_templates
from management_api.task_snapshot import build_prediction_task_snapshot_from_yaml
from tests.gateway_stub import gateway


class TaskTemplatesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Flask(__name__)

    def test_rejects_invalid_task_id(self) -> None:
        with self.app.test_request_context("/vbio-api/tasks/x/templates"):
            _resp, status = task_templates.build_task_templates_response(gateway(task_store=None), "../etc")
            self.assertEqual(status, 400)

    def test_loads_raw_template_preferring_original_format_and_skipping_derived(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpl_dir = Path(tmp) / "protenix" / "task-123" / "runtime" / "templates"
            tpl_dir.mkdir(parents=True)
            (tpl_dir / "00_template_compA.pdb").write_text("ATOM      1  CA  ALA A   1\n", encoding="utf-8")
            (tpl_dir / "00_template_compA_chainA.pdb").write_text("DERIVED CHAIN\n", encoding="utf-8")
            (tpl_dir / "00_template_compA.cif").write_text("data_derived\n", encoding="utf-8")
            (tpl_dir / "template_compA_author.pdb").write_text("AUTHOR COPY\n", encoding="utf-8")

            task_row = {
                "components": [
                    {
                        "id": "compA",
                        "type": "protein",
                        "templateUpload": {
                            "fileName": "8HNH_prepared.pdb",
                            "format": "pdb",
                            "chainId": "A",
                            "chainSequences": {"A": "ALA"},
                        },
                    }
                ]
            }
            task_store = SimpleNamespace(
                get_project_task=lambda task_id, project_id=None: task_row,
                get_task_scope=lambda task_id, project_id=None: {"id": "row-1", "project_id": "proj-1", "task_id": task_id},
            )
            stub = gateway(task_store=task_store)
            with mock.patch.object(task_files, "RESULTS_ROOT", tmp), self.app.test_request_context("/vbio-api/tasks/task-123/templates"):
                resp, status = task_templates.build_task_templates_response(stub, "task-123")

            self.assertEqual(status, 200)
            payload = resp.get_json()["templates"]
            self.assertEqual(list(payload.keys()), ["compA"])
            self.assertEqual(payload["compA"]["fileName"], "8HNH_prepared.pdb")
            self.assertEqual(payload["compA"]["format"], "pdb")
            self.assertIn("ATOM      1  CA  ALA A   1", payload["compA"]["content"])

    def test_snapshot_backfills_template_upload_metadata_from_yaml(self) -> None:
        yaml_body = (
            "version: 1\n"
            "sequences:\n"
            "  - protein:\n"
            "      id: A\n"
            "      sequence: ACDEFGHIK\n"
            "templates:\n"
            "  - pdb: template_p1.pdb\n"
            "    chain_id: A\n"
            "    template_id: B\n"
        )
        with self.app.test_request_context(
            "/predict",
            method="POST",
            data={"yaml_file": (io.BytesIO(yaml_body.encode("utf-8")), "input.yaml")},
            content_type="multipart/form-data",
        ):
            snap = build_prediction_task_snapshot_from_yaml(request, mock.Mock())
        comp = snap["components"][0]
        self.assertEqual(
            comp["templateUpload"],
            {"fileName": "template_p1.pdb", "format": "pdb", "chainId": "B", "chainSequences": {}},
        )


if __name__ == "__main__":
    unittest.main()
