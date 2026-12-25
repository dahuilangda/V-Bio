from __future__ import annotations

import unittest
from unittest import mock

from flask import Flask

from backend.routes.capabilities import register_capabilities_routes

HYP = {"smiles": "O=C(O)[C@@H]1C[C@@H](O)CN1", "base_residue": "P"}


def client() -> Flask:
    app = Flask(__name__)
    register_capabilities_routes(app, require_api_token=lambda handler: handler, logger=mock.Mock())
    return app.test_client()


class CapabilitiesTests(unittest.TestCase):
    def test_every_active_engine_reports_how_it_takes_rings_templates_and_msa(self):
        engines = client().get('/capabilities').get_json()['engines']
        report = {
            name: (engine['features']['cyclic'], engine['cyclic_mode'],
                   engine['features']['template'], engine['template_mode'],
                   engine['features']['msa'], engine['msa_mode'], engine['features']['affinity'])
            for name, engine in engines.items()
        }
        self.assertEqual(report, {
            "boltz": (True, "native", True, "document", True, "document", "native"),
            "protenix": (True, "bond", True, "payload", True, "payload", "postprocess"),
            "protenix2dock": (True, "bond", True, "payload", True, "payload", "postprocess"),
            "esmfold2": (True, "bond", False, "none", False, "none", "none"),
            "mol1": (True, "bond", True, "payload", True, "payload", "none"),
            "alphafold3": (True, "bond", True, "payload", True, "payload", "postprocess"),
            "esm3": (False, None, False, None, False, None, "none"),
            "rfd4": (False, None, False, None, False, None, "none"),
            "nesso": (False, "none", False, "none", False, "none", "none"),
        })

    def test_structure_prediction_offers_every_scaffold_engine_and_no_design_engine(self):
        engines = client().get('/capabilities').get_json()['engines']
        self.assertEqual({name for name, engine in engines.items() if 'prediction' in engine['workflows']},
                         {"boltz", "alphafold3", "protenix", "protenix2dock", "mol1", "esmfold2"})

    def test_capabilities_report_what_each_design_mode_needs(self):
        engines = client().get('/capabilities').get_json()['engines']
        self.assertEqual(engines['rfd4']['design_modes'], ['linear', 'cyclic', 'bicyclic'])
        self.assertEqual(engines['rfd4']['design_objectives'], 'rank')
        self.assertEqual(engines['rfd4']['design_requirements'], {
            'linear': ['target_structure'], 'cyclic': ['target_structure'],
            'bicyclic': ['target_structure', 'seed', 'pocket', 'length_window']})
        self.assertEqual(engines['esm3']['design_objectives'], 'shape')
        self.assertEqual(engines['esm3']['design_requirements'], {
            'bicyclic': ['seed', 'pocket', 'length_window']})
        self.assertNotIn('design_requirements', engines['protenix2dock'])

    def test_capabilities_report_the_effective_features_and_constraints_per_workflow(self):
        from backend.core import engine_capabilities

        engine = client().get('/capabilities').get_json()['engines']['protenix2dock']
        self.assertEqual(set(engine['features_by_workflow']), set(engine['workflows']))
        self.assertTrue(all(features == engine['features'] for features in engine['features_by_workflow'].values()))
        self.assertEqual(engine['constraints_by_workflow'],
                         {workflow: engine['constraints'] for workflow in engine['workflows']})

        override = {"constraints": {"bond": "hard"},
                    "features": {**engine['features'], "pocket": False}}
        with mock.patch.dict(engine_capabilities.ENGINES['protenix2dock'],
                             {"workflow_overrides": {"prediction": override}}):
            engine = client().get('/capabilities').get_json()['engines']['protenix2dock']
        self.assertEqual(engine['features_by_workflow']['prediction'], override['features'])
        self.assertEqual(engine['features_by_workflow']['peptide_design'], engine['features'])
        self.assertEqual(engine['constraints_by_workflow']['prediction'], {"bond": "hard"})
        self.assertEqual(engine['constraints_by_workflow']['peptide_design'], engine['constraints'])


class ResolveTests(unittest.TestCase):
    def test_a_smiles_becomes_a_complete_residue_definition(self):
        molecules = client().post('/ccd/resolve', json={
            "backend": "alphafold3", "molecules": [HYP]}).get_json()['molecules']
        self.assertEqual(molecules, [{
            "ccd": "U1FDA55F", "smiles": HYP["smiles"], "base_residue": "P", "label": "", "kind": "residue",
            "backbone": {"n": 8, "ca": 3, "c": 1, "o": 0, "oxt": 2}, "cTerminalAmidated": False,
        }])

    def test_a_declared_code_is_kept_and_the_backbone_is_detected(self):
        molecule = client().post('/ccd/resolve', json={
            "backend": "protenix",
            "molecules": [{"ccd": "STT", "smiles": "C[C@H]([C@H](N)C(=O)O)[C@@H](O)CO", "base_residue": "I"}],
        }).get_json()['molecules'][0]
        self.assertEqual((molecule["ccd"], molecule["backbone"]["n"]), ("STT", 3))

    def test_input_the_engine_cannot_use_is_rejected_with_the_backend(self):
        cases = [
            ({"backend": "alphafold3", "molecules": [{"smiles": "CCO", "base_residue": "A"}]}, "carboxyl"),
            ({"backend": "boltz", "molecules": [HYP | {"base_residue": ""}]}, "base_residue"),
            ({"backend": "protenix", "molecules": [{"smiles": "not a smiles"}]}, "无法解析 SMILES"),
            ({"backend": "protenix", "molecules": "CCO"}, "must be a list"),
            ({"backend": "esm3", "molecules": []}, "Unsupported backend"),
        ]
        for payload, message in cases:
            with self.subTest(payload=payload):
                response = client().post('/ccd/resolve', json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_json()['error'])


if __name__ == "__main__":
    unittest.main()
