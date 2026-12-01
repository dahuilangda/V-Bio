from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask, request

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from management_api.task_snapshot import build_prediction_task_snapshot_from_yaml

MODIFIED_YAML = """\
version: 1
sequences:
  - protein:
      id: A
      sequence: ACDEFGHIK
  - protein:
      id: B
      sequence: CAARFKVWWCLSNHC
      modifications:
        - position: 11
          ccd: NLE
          baseResidue: L
        - position: 1
          ccd: nc1
        - position: 0
          ccd: BAD
        - position: 40
          ccd: BAD
        - position: 3
        - ccd: NOPOS
  - ligand:
      id: L
      ccd: ZBR
"""


CUSTOM_MOLECULES = json.dumps([
    {
        "ccd": "HYPX",
        "smiles": "O=C(O)[C@@H]1C[C@@H](O)CN1",
        "baseResidue": "P",
        "label": "Custom residue",
        "kind": "residue",
        "backbone": {"c": 1, "n": 8, "o": 0, "ca": 3, "oxt": 2},
        "cTerminalAmidated": False,
    }
])


def _snapshot(yaml_text: str, form: dict | None = None) -> dict:
    app = Flask(__name__)
    data = {"yaml_file": (io.BytesIO(yaml_text.encode("utf-8")), "input.yaml"), **(form or {})}
    with app.test_request_context("/predict", method="POST", data=data, content_type="multipart/form-data"):
        return build_prediction_task_snapshot_from_yaml(request, mock.Mock())


class ProteinModificationSnapshotTests(unittest.TestCase):
    def test_protein_component_carries_modifications(self) -> None:
        components = _snapshot(MODIFIED_YAML)["components"]
        binder = next(item for item in components if item["id"] == "yaml-protein-2")
        self.assertEqual(
            binder["modifications"],
            [
                {
                    "id": "yaml-protein-2-mod-11",
                    "position": 11,
                    "terminal": "internal",
                    "baseResidue": "L",
                    "ccd": "NLE",
                    "inputMethod": "ccd",
                },
                {
                    "id": "yaml-protein-2-mod-1",
                    "position": 1,
                    "terminal": "n_term",
                    "baseResidue": "C",
                    "ccd": "NC1",
                    "inputMethod": "ccd",
                },
            ],
        )

    def test_custom_residue_definitions_are_snapshotted_with_their_smiles(self) -> None:
        yaml_text = (
            "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: IWGIGCNP\n"
            "      modifications:\n        - position: 8\n          ccd: hypx\n"
        )
        component = _snapshot(yaml_text, {"custom_ccd_molecules": CUSTOM_MOLECULES})["components"][0]
        self.assertEqual(component["modifications"], [{
            "id": "yaml-protein-1-mod-8",
            "position": 8,
            "terminal": "c_term",
            "baseResidue": "P",
            "ccd": "HYPX",
            "inputMethod": "jsme",
            "label": "Custom residue",
            "smiles": "O=C(O)[C@@H]1C[C@@H](O)CN1",
            "backbone": {"c": 1, "n": 8, "o": 0, "ca": 3, "oxt": 2},
            "cTerminalAmidated": False,
        }])

    def test_codes_without_a_definition_stay_built_in(self) -> None:
        yaml_text = (
            "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: GAG\n"
            "      modifications:\n        - position: 2\n          ccd: NLE\n"
        )
        modification = _snapshot(yaml_text, {"custom_ccd_molecules": CUSTOM_MOLECULES})["components"][0]["modifications"][0]
        self.assertEqual((modification["ccd"], modification["inputMethod"]), ("NLE", "ccd"))

    def test_malformed_definitions_do_not_break_the_snapshot(self) -> None:
        for form_value in ("not json", json.dumps({"ccd": "HYPX"})):
            with self.subTest(form_value=form_value):
                components = _snapshot(MODIFIED_YAML, {"custom_ccd_molecules": form_value})["components"]
                self.assertTrue(all("modifications" not in item or item["modifications"] for item in components))

    def test_components_without_modifications_have_no_key(self) -> None:
        components = _snapshot(MODIFIED_YAML)["components"]
        self.assertNotIn("modifications", components[0])
        self.assertNotIn("modifications", components[2])

    def test_last_residue_is_c_terminal(self) -> None:
        yaml_text = (
            "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: ACDE\n"
            "      modifications:\n        - position: 4\n          ccd: NME\n"
        )
        modification = _snapshot(yaml_text)["components"][0]["modifications"][0]
        self.assertEqual(modification["terminal"], "c_term")
        self.assertEqual(modification["baseResidue"], "E")


if __name__ == "__main__":
    unittest.main()
