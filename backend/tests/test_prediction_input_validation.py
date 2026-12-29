from __future__ import annotations

import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import yaml
from flask import Flask

from backend.core.engine_capabilities import ENGINES
from backend.routes.prediction import MSA_MODES, register_prediction_routes
from backend.services.common_utils import extract_template_meta_from_yaml, normalize_chain_id_list

_YAML = yaml.safe_dump({"sequences": [{"protein": {"id": "A", "sequence": "ACDEFGHIK"}}]})


def _app(**overrides) -> tuple[Flask, mock.Mock]:
    app = Flask(__name__)
    predict_task = mock.Mock()
    predict_task.apply_async.return_value = SimpleNamespace(id="task-1")
    dependencies = dict(
        require_api_token=lambda handler: handler,
        logger=mock.Mock(),
        config_module=SimpleNamespace(MSA_SERVER_URL="http://msa", TENANT_MAX_DAILY=0),
        predict_task=predict_task,
        parse_bool=lambda value, default: default if value is None else str(value).lower() == "true",
        parse_int=lambda value, default: default if value is None else int(value),
        infer_use_msa_server_from_yaml_text=lambda _text: True,
        extract_template_meta_from_yaml=lambda _source: {},
        normalize_chain_id_list=lambda _value: [],
        select_queue_for_capability=lambda capability, priority: {
            "online": True, "queue": f"cap.{capability}.{priority}"},
        capability_from_prediction_backend=lambda _backend: "protenix",
    )
    register_prediction_routes(app, **{**dependencies, **overrides})
    return app, predict_task


def _post(app: Flask, **fields):
    data = {"backend": "protenix", "workflow": "prediction", "yaml_file": (io.BytesIO(_YAML.encode()), "input.yaml")}
    data.update(fields)
    return app.test_client().post("/predict", data=data, content_type="multipart/form-data")


class PredictRouteInputValidationTests(unittest.TestCase):
    def test_every_documented_msa_mode_is_accepted(self):
        app, predict_task = _app()
        for mode in MSA_MODES:
            with self.subTest(mode=mode):
                response = _post(app, msa_mode=mode)
                self.assertEqual(response.status_code, 202, response.get_json())
                self.assertEqual(predict_task.apply_async.call_args.kwargs["args"][0]["msa_mode"], mode)

    def test_omitting_msa_mode_uses_the_default(self):
        app, predict_task = _app()
        self.assertEqual(_post(app).status_code, 202)
        self.assertEqual(predict_task.apply_async.call_args.kwargs["args"][0]["msa_mode"], "auto")

    def test_unknown_msa_mode_is_rejected_instead_of_replaced(self):
        app, predict_task = _app()
        response = _post(app, msa_mode="uniprot")
        self.assertEqual(response.status_code, 400)
        self.assertIn("msa_mode", response.get_json()["error"])
        self.assertIn("uniref", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_linear_and_cyclic_design_modes_are_accepted(self):
        for mode in ("linear", "cyclic"):
            with self.subTest(mode=mode):
                app, predict_task = _app()
                options = {"peptideDesignMode": mode, "peptideLengthMin": 8, "peptideLengthMax": 12}
                response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options))
                self.assertEqual(response.status_code, 202, response.get_json())
                predict_task.apply_async.assert_called()

    def test_bicyclic_design_mode_passes_mode_validation(self):
        app, _ = _app()
        options = {"peptideDesignMode": "bicyclic", "peptideLengthMin": 8, "peptideLengthMax": 12}
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options))
        error = response.get_json().get("error", "")
        self.assertNotIn("peptideDesignMode", error)
        self.assertNotIn("Use one of: linear, cyclic, bicyclic", error)

    def test_unknown_peptide_design_mode_is_rejected_and_names_the_key(self):
        app, predict_task = _app()
        for key in ("peptideDesignMode", "peptide_design_mode"):
            with self.subTest(key=key):
                response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps({key: "spiral"}))
                self.assertEqual(response.status_code, 400)
                self.assertIn(key, response.get_json()["error"])
                self.assertIn("bicyclic", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_malformed_or_non_list_template_meta_is_rejected(self):
        app, predict_task = _app()
        for raw in ("{not json", '{"file_name": "a.pdb"}'):
            with self.subTest(raw=raw):
                response = _post(app, template_meta=raw)
                self.assertEqual(response.status_code, 400)
                self.assertIn("template_meta", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_valid_template_meta_list_is_accepted(self):
        app, _ = _app()
        response = _post(app, template_meta=json.dumps([{"file_name": "a.pdb", "format": "pdb"}]))
        self.assertEqual(response.status_code, 202, response.get_json())


class PredictRouteRunSettingsTests(unittest.TestCase):
    def test_the_engine_seed_is_used_and_returned_when_none_is_given(self):
        for backend, seed in (("boltz", 101), ("alphafold3", 101), ("mol1", 101), ("esmfold2", 101),
                              ("protenix", 42)):
            with self.subTest(backend=backend):
                app, predict_task = _app()
                response = _post(app, backend=backend)
                self.assertEqual(response.status_code, 202, response.get_json())
                self.assertEqual(response.get_json()["seed"], seed)
                self.assertEqual(predict_task.apply_async.call_args.kwargs["args"][0]["seed"], seed)

    def test_peptide_design_keeps_its_random_seed_and_no_msa_label(self):
        app, predict_task = _app()
        response = _post(app, backend="protenix", workflow="peptide_design")
        self.assertEqual(response.status_code, 202, response.get_json())
        self.assertIsNone(response.get_json()["seed"])
        self.assertIsNone(response.get_json()["msa_mode"])
        self.assertIsNone(predict_task.apply_async.call_args.kwargs["args"][0]["seed"])

    def test_a_given_seed_is_kept(self):
        app, predict_task = _app()
        response = _post(app, backend="boltz", seed="7")
        self.assertEqual(response.get_json()["seed"], 7)
        self.assertEqual(predict_task.apply_async.call_args.kwargs["args"][0]["seed"], 7)

    def test_the_response_names_the_msa_mode_the_engine_runs_with(self):
        def document(msa):
            protein = {"id": "A", "sequence": "ACDEFGHIK"}
            if msa is not None:
                protein["msa"] = msa
            return yaml.safe_dump({"sequences": [{"protein": protein}]})

        cases = (
            ("boltz", document("empty"), {}, "none"),
            ("boltz", document("/work/A_msa.a3m"), {}, "provided"),
            ("boltz", document(None), {}, "auto"),
            ("boltz", document(None), {"msa_mode": "env"}, "env"),
            ("esmfold2", document(None), {"msa_mode": "env"}, "none"),
        )
        for backend, text, fields, expected in cases:
            with self.subTest(backend=backend, msa=fields):
                app, _ = _app()
                response = _post(app, backend=backend, yaml_file=(io.BytesIO(text.encode()), "input.yaml"), **fields)
                self.assertEqual(response.status_code, 202, response.get_json())
                self.assertEqual(response.get_json()["msa_mode"], expected)


class PredictRouteOralDeliveryTests(unittest.TestCase):
    def _post_options(self, options):
        app, predict_task = _app()
        response = _post(app, workflow="peptide_design",
                         peptide_design_options=json.dumps({"peptideOralDelivery": True, **options}))
        return response, predict_task

    def test_an_oral_macrocycle_request_is_accepted_and_keeps_the_option(self):
        response, predict_task = self._post_options(
            {"peptideDesignMode": "cyclic", "peptideLengthMin": 8, "peptideLengthMax": 12})
        self.assertEqual(response.status_code, 202, response.get_json())
        options = predict_task.apply_async.call_args.kwargs["args"][0]["peptide_design_options"]
        self.assertTrue(options["peptideOralDelivery"])

    def test_an_oral_bicyclic_request_is_accepted_while_a_generic_one_keeps_the_seed_rule(self):
        options = {"peptideOralDelivery": True, "peptideDesignMode": "bicyclic", "peptideBicyclicLinkerCcd": "SEZ",
                   "peptideLengthMin": 8, "peptideLengthMax": 12, "peptideSequenceMask": "X" * 12,
                   "peptidePocketResidues": "A:41"}
        app, predict_task = _app()
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options))
        self.assertEqual(response.status_code, 202, response.get_json())
        generic = {key: value for key, value in options.items() if key != "peptideOralDelivery"}
        app, predict_task = _app()
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(generic))
        self.assertEqual(response.status_code, 400)
        self.assertIn("seed length + 7", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_solubility_only_bicyclic_mask_counts_fixed_positions(self):
        options = {"peptideDesignMode": "bicyclic", "peptideSolubility": True, "peptideBicyclicLinkerCcd": "SEZ",
                   "peptideLengthMin": 8, "peptideLengthMax": 12, "peptidePocketResidues": "A:41"}
        for mask, status in [("X" * 12, 202), ("AA" + "X" * 10, 400)]:
            app, task = _app()
            response = _post(app, workflow="peptide_design",
                             peptide_design_options=json.dumps(dict(options, peptideSequenceMask=mask)))
            self.assertEqual(response.status_code, status, response.get_json())
            self.assertEqual(task.apply_async.called, status == 202)

    def test_requests_the_profile_cannot_honor_are_refused_before_dispatch(self):
        cases = (
            ({"peptideDesignMode": "linear"}, "不支持直链肽"),
            ({"peptideDesignMode": "cyclic", "peptideChirality": "d"}, "L 型肽"),
            ({"peptideDesignMode": "cyclic", "peptideLengthMin": 20, "peptideLengthMax": 25}, "有交集"),
        )
        for options, message in cases:
            with self.subTest(options=options):
                response, predict_task = self._post_options(options)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_json()["error"])
                predict_task.apply_async.assert_not_called()

    def test_an_rfd4_request_ranks_for_permeability_once_it_carries_the_target_structure(self):
        options = {"peptideOralDelivery": True, "peptideProposerBackend": "rfd4", "peptideDesignMode": "cyclic"}
        app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list)
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options))
        self.assertEqual(response.status_code, 400)
        self.assertIn("target structure", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options), **_target())
        self.assertEqual(response.status_code, 202, response.get_json())
        self.assertTrue(predict_task.apply_async.call_args.kwargs["args"][0]["peptide_design_options"]["peptideOralDelivery"])

    def test_an_rfd4_request_still_cannot_rank_a_linear_peptide(self):
        options = {"peptideOralDelivery": True, "peptideProposerBackend": "rfd4", "peptideDesignMode": "linear"}
        app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list)
        response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options), **_target())
        self.assertEqual(response.status_code, 400)
        self.assertIn("不支持直链肽", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()


TARGET_PDB = b"ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C\n"
TARGET_META = json.dumps([{"file_name": "target.pdb", "format": "pdb", "target_chain_ids": ["A"]}])
BICYCLIC = {"peptideDesignMode": "bicyclic", "peptideSequenceMask": "AARFKVWW",
            "peptideLengthMin": 16, "peptideLengthMax": 16, "peptidePocketResidues": "A:41"}
COMPLETE_DESIGNS = {
    ("esm3", "bicyclic"): BICYCLIC,
    ("rfd4", "linear"): {"peptideProposerBackend": "rfd4"},
    ("rfd4", "cyclic"): {"peptideProposerBackend": "rfd4", "peptideDesignMode": "cyclic"},
    ("rfd4", "bicyclic"): {"peptideProposerBackend": "rfd4", **BICYCLIC},
}
REQUIREMENT_FIELDS = {
    "target_structure": (),
    "seed": ("peptideSequenceMask", ),
    "pocket": ("peptidePocketResidues", ),
    "length_window": ("peptideLengthMin", "peptideLengthMax"),
}


def _target():
    return {"template_files": [(io.BytesIO(TARGET_PDB), "target.pdb")], "template_meta": TARGET_META}


def _design(app, options, target=True):
    fields = {"backend": "protenix2dock", "workflow": "peptide_design",
              "peptide_design_options": json.dumps({"peptideProposerBackend": "esm3", **options})}
    return _post(app, **(fields | (_target() if target else {})))


def _declared_requirements():
    for proposer, engine in ENGINES.items():
        if "design" not in (engine.get("peptide_roles") or []):
            continue
        for mode, requirements in (engine.get("design_requirements") or {}).items():
            for requirement in requirements:
                yield proposer, mode, requirement


class PredictRouteDesignRequirementTests(unittest.TestCase):
    def test_docking_modes_reach_the_worker_with_their_original_backend(self):
        for mode in ("fixed", "fit"):
            app, task = _app()
            options = {"peptideChirality": "d", "peptideDockingMode": mode}
            response = _design(app, options, target=False)
            self.assertEqual(response.status_code, 202, response.get_json())
            payload = task.apply_async.call_args.kwargs["args"][0]
            self.assertEqual(payload["backend"], "protenix2dock")
            self.assertEqual(payload["peptide_design_options"]["peptideDockingMode"], mode)

    def test_unsupported_docking_requests_never_reach_the_queue(self):
        for mode, chirality, backend in [
            ("score", "d", "protenix2dock"), ("fit", "l", "protenix2dock"),
            ("fixed", "d", "protenix"), ("fit", "d", "protenix"),
        ]:
            app, task = _app()
            options = {"peptideChirality": chirality, "peptideDockingMode": mode}
            response = _post(app, workflow="peptide_design", backend=backend, peptide_design_options=json.dumps(options))
            self.assertEqual(response.status_code, 400)
            task.apply_async.assert_not_called()

    def test_a_design_with_every_declared_requirement_reaches_dispatch(self):
        for design, options in COMPLETE_DESIGNS.items():
            with self.subTest(design=design):
                app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list)
                response = _design(app, options)
                self.assertEqual(response.status_code, 202, response.get_json())
                predict_task.apply_async.assert_called_once()

    def test_a_design_missing_a_declared_requirement_is_refused(self):
        for proposer, mode, requirement in _declared_requirements():
            with self.subTest(proposer=proposer, mode=mode, requirement=requirement):
                app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list)
                options = {key: value for key, value in COMPLETE_DESIGNS[(proposer, mode)].items()
                           if key not in REQUIREMENT_FIELDS[requirement]}
                response = _design(app, options, target=requirement != "target_structure")
                self.assertEqual(response.status_code, 400, response.get_json())
                if requirement == "target_structure":
                    self.assertIn("target structure", response.get_json()["error"])
                predict_task.apply_async.assert_not_called()

    def test_the_rfd4_backend_takes_the_target_structure_for_its_scoring_engine(self):
        app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list)
        options = {"peptideProposerBackend": "rfd4", "peptideScorerBackend": "mol1"}
        response = _post(app, backend="rfd4", workflow="peptide_design",
                         peptide_design_options=json.dumps(options), **_target())
        self.assertEqual(response.status_code, 202, response.get_json())
        self.assertEqual(predict_task.apply_async.call_args.kwargs["args"][0]["backend"], "rfd4")

    def test_an_rfd4_bicyclic_design_is_refused_for_a_linker_it_cannot_close(self):
        options = {"peptideProposerBackend": "rfd4", "peptideDesignMode": "bicyclic", "peptideSequenceMask": "AARFKVWW",
                   "peptideLengthMin": 16, "peptideLengthMax": 16, "peptidePocketResidues": "A:3",
                   "peptideBicyclicLinkerCcd": "SEZ"}
        app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list,
                                 extract_template_meta_from_yaml=extract_template_meta_from_yaml)
        for linker in ("SEZ", "29N"):
            options["peptideBicyclicLinkerCcd"] = linker
            with self.subTest(linker=linker):
                response = _post(app, backend="rfd4", workflow="peptide_design",
                                 peptide_design_options=json.dumps(options), **_target())
                self.assertEqual(response.status_code, 400, response.get_json())
                self.assertIn(f"cannot close with the linker {linker}", response.get_json()["error"])
                self.assertIn("ZBR", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_an_rfd4_peptide_fixes_any_residue_the_platform_defines(self):
        custom = {"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L"}
        options = {"peptideProposerBackend": "rfd4", "peptideDesignMode": "linear", "peptideLengthMin": 12,
                   "peptideFixedModifications": [{"position": 7, "ccd": "MSE"}]}
        for residue, molecules in (({"position": 7, "ccd": "MSE"}, None),
                                   ({"position": 7, "ccd": "CHA1", "custom": custom}, [custom])):
            with self.subTest(residue=residue):
                app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list,
                                         extract_template_meta_from_yaml=extract_template_meta_from_yaml)
                options["peptideFixedModifications"] = [residue]
                fields = {"custom_ccd_molecules": json.dumps(molecules)} if molecules else {}
                response = _post(app, backend="rfd4", workflow="peptide_design",
                                 peptide_design_options=json.dumps(options), **fields, **_target())
                self.assertEqual(response.status_code, 202, response.get_json())

        options["peptideFixedModifications"] = [{"position": 7, "ccd": "MSE"}, {"position": 3, "ccd": "ZZZZ"}]
        app, predict_task = _app(normalize_chain_id_list=normalize_chain_id_list,
                                 extract_template_meta_from_yaml=extract_template_meta_from_yaml)
        response = _post(app, backend="rfd4", workflow="peptide_design",
                         peptide_design_options=json.dumps(options), **_target())
        self.assertEqual(response.status_code, 400, response.get_json())
        self.assertIn("['ZZZZ']", response.get_json()["error"])
        self.assertIn("custom_ccd_molecules", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()

    def test_an_unknown_bicyclic_linker_is_refused_for_every_proposer(self):
        for proposer in ("esm3", "rfd4"):
            options = {"peptideProposerBackend": proposer, "peptideDesignMode": "bicyclic",
                       "peptideSequenceMask": "X" * 8, "peptideLengthMin": 16, "peptideLengthMax": 16,
                       "peptidePocketResidues": "A:3", "peptideBicyclicLinkerCcd": "BS3"}
            with self.subTest(proposer=proposer):
                app, predict_task = _app()
                response = _post(app, workflow="peptide_design", peptide_design_options=json.dumps(options))
                self.assertEqual(response.status_code, 400)
                self.assertIn("未知双环 linker CCD", response.get_json()["error"])
                predict_task.apply_async.assert_not_called()

    def test_an_engine_without_template_support_still_refuses_the_upload(self):
        app, predict_task = _app()
        response = _post(app, backend="esmfold2", **_target())
        self.assertEqual(response.status_code, 400)
        self.assertIn("esmfold2 does not support structure template uploads", response.get_json()["error"])
        predict_task.apply_async.assert_not_called()


COMMAND_BUILDER_OPTIONS = {
    "peptideDesignMode": "cyclic", "peptideChirality": "l",
    "peptideProposerBackend": "rfd4", "peptideScorerBackend": "protenix2dock",
    "peptideLengthMin": 16, "peptideLengthMax": 20,
    "peptideIterations": 6, "peptidePopulationSize": 16, "peptideEliteSize": 4,
    "peptideOralDelivery": True, "peptideSolubility": True,
}
DOCUMENT = {
    "version": 1, "sequences": [{"protein": {"id": "A", "sequence": "IHATCPAEAWAWINRK"}}],
    "templates": [{"pdb": "target.pdb", "chain_id": ["A"], "template_id": "A"}],
}


class PredictRouteCommandBuilderTests(unittest.TestCase):
    def test_an_rfd4_design_is_accepted_exactly_as_the_command_builder_sends_it(self):
        binder_only = {key: value for key, value in COMMAND_BUILDER_OPTIONS.items()
                       if key not in ("peptideOralDelivery", "peptideSolubility")}
        for options in (
            COMMAND_BUILDER_OPTIONS,
            binder_only,
            {**binder_only, "peptideDesignMode": "bicyclic", "peptideLengthMin": 16, "peptideLengthMax": 16,
             "peptideNcaaCcds": "", "peptideBicyclicLinkerCcd": "ZBR", "peptideSequenceMask": "AARFKVWW",
             "peptidePocketResidues": "A:3"},
        ):
            with self.subTest(mode=options["peptideDesignMode"], objectives="peptideOralDelivery" in options):
                app, predict_task = _app(extract_template_meta_from_yaml=extract_template_meta_from_yaml,
                                         normalize_chain_id_list=normalize_chain_id_list)
                data = {
                    "project_id": "project-1", "backend": "rfd4", "workflow": "peptide_design",
                    "use_msa_server": "true", "msa_mode": "auto", "priority": "default",
                    "yaml_file": (io.BytesIO(yaml.safe_dump(DOCUMENT).encode()), "config.yaml"),
                    "peptide_design_options": json.dumps(options), "peptide_design_target_chain": "A",
                    "template_files": [(io.BytesIO(TARGET_PDB), "target.pdb")],
                }
                response = app.test_client().post("/predict", data=data, content_type="multipart/form-data")
                self.assertEqual(response.status_code, 202, response.get_json())
                submitted = predict_task.apply_async.call_args.kwargs["args"][0]
                self.assertEqual((submitted["backend"], submitted["workflow"]), ("rfd4", "peptide_design"))
                self.assertEqual(submitted["peptide_design_options"], options)
                self.assertEqual(submitted["template_inputs"][0]["target_chain_ids"], ["A"])

if __name__ == "__main__":
    unittest.main()
