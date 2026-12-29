from __future__ import annotations

import base64
import io
import json
import pickle
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from flask import Flask

from backend.core.errors import UserInputError
from backend.runtime.backends import structure_backend
from backend.runtime.backends.base import BackendRunContext
from backend.runtime.backends.protenix import ProtenixBackend
from backend.runtime.backends.protenix2dock import Protenix2DockBackend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.msa_pipeline import AlignmentBundle
from backend.runtime.templates import build_templates
from backend.services.common_utils import (
    extract_template_meta_from_yaml,
    infer_use_msa_server_from_yaml_text,
    normalize_chain_id_list,
)
from backend.scheduling.capability_router import capability_from_prediction_backend
from backend.worker import docker_cmd

_ATOMS = (("N", 0.0), ("CA", 1.458), ("C", 2.516), ("O", 3.640))


def _backbone(chain: str, residues: int = 3) -> str:
    lines = []
    for residue in range(residues):
        for name, x in _ATOMS:
            lines.append(
                f"ATOM{(residue * 4 + _ATOMS.index((name, x)) + 1):7d}  {name:<3s} ALA {chain}{residue + 1:4d}"
                f"    {x + residue * 3.8:8.3f}   0.000   0.000  1.00 20.00           {name[0]}")
    return "".join(line + "\n" for line in lines) + "END\n"


_RECEPTOR = _backbone("A")
_TWO_CHAINS = _backbone("A").removesuffix("END\n") + _backbone("B")
_BINDER = "ACDEFGHIKL"
_PROTEIN = "  - protein:\n      id: {id}\n      sequence: {sequence}\n      msa: empty\n"
_DOCUMENT = "version: 1\nsequences:\n" + _PROTEIN.format(id="A", sequence="AAA") + _PROTEIN.format(id="C", sequence=_BINDER)
_TWO_RECEPTORS = "version: 1\nsequences:\n" + "".join(
    _PROTEIN.format(id=chain, sequence="AAA") for chain in ("A", "B")) + _PROTEIN.format(id="C", sequence=_BINDER)
_POCKET = "constraints:\n  - pocket:\n      binder: C\n      contacts: [[A, 2]]\n      max_distance: 8\n"
_MODIFICATIONS = (
    "version: 1\nsequences:\n"
    "  - protein:\n      id: A\n      sequence: AAA\n      msa: empty\n      modifications:\n        - {position: 1, ccd: MSE}\n"
    "  - protein:\n      id: C\n      sequence: " + _BINDER + "\n      msa: empty\n      cyclic: true\n"
    "      modifications:\n        - {position: 3, ccd: TPO}\n"
)


def _upload(chain: str, targets: list[str], content: str = _RECEPTOR, name: str = "receptor.pdb") -> dict:
    return {"file_name": name, "format": "pdb", "template_chain_id": chain, "target_chain_ids": list(targets),
            "content_base64": base64.b64encode(content.encode()).decode()}


def _alignments(tmp_path: Path, chains: dict[str, str]) -> AlignmentBundle:
    paths = {}
    for chain, sequence in chains.items():
        paths[chain] = tmp_path / f"{chain}.a3m"
        paths[chain].write_text(f">query\n{sequence}\n")
    return AlignmentBundle(paths=paths, fetched=True)


def _execute(tmp_path, monkeypatch, document, uploads, *, code=0, seed=42, chains=None, mode='fixed'):
    engine = structure_backend("protenix2dock")
    processed, bundle = build_templates(document, uploads, str(tmp_path / "templates"))
    chains = chains or {"A": "AAA", "C": _BINDER}
    commands = []

    def streaming(command, log_path):
        commands.append(command)
        Path(log_path).write_text("ok\n")
        if code:
            return code, "engine failed"
        job = json.loads(Path(command[command.index("--input_json") + 1]).read_text())[0]
        if "--input" not in command:
            p2d = Path(command[command.index("--work_dir") + 1])
            scaffold = p2d / "scaffold" / "scaffold" / "seed" / "predictions"
            scaffold.mkdir(parents=True)
            (scaffold / "boltz_protenix_sample_0.cif").write_text("data_scaffold\n")
            (p2d / "scaffold.pdb").write_text("scaffold\n")
        predictions = Path(command[command.index("--output_dir") + 1]) / job["name"] / f"seed_{seed}" / "predictions"
        predictions.mkdir(parents=True)
        (predictions / "boltz_protenix_sample_0.cif").write_text("data_sample\n")
        (predictions / "boltz_protenix_summary_confidence_sample_0.json").write_text("{}")
        return 0, "ok"

    monkeypatch.setattr("backend.runtime.docker_exec.run_docker_streaming", streaming)
    monkeypatch.setattr("backend.runtime.docker_exec.remove_container", lambda name: None)
    monkeypatch.setattr(docker_cmd, "build_task_docker_skeleton",
                        lambda *, task_id, gpu_id, runtime_label, base_dir=None: (["docker", "run", "--gpus", f"device={gpu_id}"], "p2d-test"))
    monkeypatch.setattr(docker_cmd, "protenix_runtime_mounts",
                        lambda command, cache_overlay=None: command.extend(["--volume", f"{cache_overlay or 'shared'}:/cache/common:ro"]))
    monkeypatch.setattr(docker_cmd, "image_and_python", lambda image=None: ("vbio-protenix-v2-runtime:2.0.0", "python"))
    common = tmp_path / "common"
    common.mkdir()
    (common / "components.cif").write_text("data_ALA\n")
    (common / "components.cif.rdkit_mol.pkl").write_bytes(pickle.dumps({}))
    monkeypatch.setattr("backend.core.config.PROTENIX_COMMON_CACHE_DIR", str(common), raising=False)
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "3")
    archive = tmp_path / "out" / "task_results.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "task").mkdir()
    engine.execute(
        PredictionRequest.from_yaml(processed),
        BackendRunContext(temp_dir=str(tmp_path / "task"), yaml_content=processed, output_archive_path=str(archive),
                          seed=seed, task_id="task-1",
                          options={"protenix2dock_mode": mode, "templates": bundle, "alignments": _alignments(tmp_path, chains),
                                   "custom_ccd_molecules": []}))
    return commands[0], archive


def _option(command: list[str], flag: str) -> str:
    return command[command.index(flag) + 1]


def _engine_input(command: list[str]) -> dict:
    return json.loads(Path(_option(command, "--input_json")).read_text())[0]


def test_protenix2dock_is_its_own_backend_for_predictions_and_the_protenix_predictor_for_design():
    assert isinstance(structure_backend("protenix2dock"), Protenix2DockBackend)
    assert isinstance(structure_backend("protenix2dock", "peptide_design"), ProtenixBackend)
    from backend.core.engine_capabilities import engines_for_workflow

    assert "protenix2dock" in engines_for_workflow("prediction")


@pytest.mark.parametrize("error, message, document", [
    (UserInputError, "只接受蛋白链", _DOCUMENT + "  - ligand:\n      id: L\n      smiles: CCO\n"),
    (UserInputError, "单个字母或数字", _DOCUMENT.replace("id: C", "id: CD")),
    (UserInputError, "共用了同一个序列实体", _DOCUMENT.replace("id: C", "id: [C, D]")),
    (ValueError, "lies on the binder chain", _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[C, 1]]\n"),
    (ValueError, "at least 4.5", _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[A, 1]]\n      max_distance: 2\n"),
    (ValueError, "contact references unknown chain", _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[Z, 1]]\n"),
    (ValueError, "one pocket constraint", _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[A, 1]]\n  - pocket:\n      binder: C\n      contacts: [[A, 2]]\n"),
])
def test_submissions_breaking_the_scaffold_contract_are_rejected(error, message, document):
    with pytest.raises(error, match=message):
        structure_backend("protenix2dock").prepare(PredictionRequest.from_yaml(document))


def test_without_templates_the_binder_comes_from_the_pocket_constraint():
    engine = structure_backend("protenix2dock")
    with pytest.raises(UserInputError, match="需要上传受体模板结构，或用 pocket 约束指定 binder 链"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT), [])
    with pytest.raises(UserInputError, match="binder 链 Z 不在输入的蛋白序列中"):
        engine.prepare(PredictionRequest.from_yaml(_DOCUMENT + _POCKET.replace("binder: C", "binder: Z")))
    assert engine.prepare(PredictionRequest.from_yaml(_DOCUMENT + _POCKET)).binder_chain() == "C"


def test_a_single_untargeted_chain_is_told_to_add_a_templated_receptor():
    single = _DOCUMENT.split(_PROTEIN.format(id="C", sequence=_BINDER))[0]
    engine = structure_backend("protenix2dock")
    for document in (single, single + "properties:\n  - binder: A\n    target: A\n", single + _POCKET.replace("binder: C", "binder: A")):
        with pytest.raises(UserInputError, match="带结构模板的受体蛋白链.*只有 1 条链且没有模板.*或改用 Protenix / AlphaFold3"):
            engine.validate_templates(PredictionRequest.from_yaml(document), [])


def test_without_templates_properties_binder_runs_scaffold_route_with_cyclic_first_chain(tmp_path, monkeypatch):
    doc = (
        "version: 1\n"
        "sequences:\n"
        "  - protein:\n"
        "      id: A\n"
        "      sequence: IWGIGCNP\n"
        "      cyclic: true\n"
        "      msa: empty\n"
        "  - protein:\n"
        "      id: B\n"
        "      sequence: ACDEFGHIKLMN\n"
        "      msa: empty\n"
        "properties:\n"
        "  - binder: A\n"
        "    ligand: A\n"
        "    target: B\n"
        "    affinity: false\n"
    )
    engine = structure_backend("protenix2dock")
    req = PredictionRequest.from_yaml(doc)
    engine.validate_templates(req, [])
    prepared = engine.prepare(req)
    assert prepared.binder_chain() == "A"

    command, archive = _execute(
        tmp_path, monkeypatch, doc, [], chains={"A": "IWGIGCNP", "B": "ACDEFGHIKLMN"}
    )
    assert "--input" not in command
    assert _option(command, "--entity_chains") == "A,B"
    assert _option(command, "--peptide_chain") == "A"
    assert _option(command, "--bond_pairs") == "A:1:N,A:8:C"
    with zipfile.ZipFile(archive) as zipped:
        assert "protenix2dock/scaffold.pdb" in zipped.namelist()


def test_templates_still_win_when_properties_binder_differs():
    doc = _DOCUMENT + "properties:\n  - binder: A\n    target: C\n"
    engine = structure_backend("protenix2dock")
    engine.validate_templates(PredictionRequest.from_yaml(doc), [_upload("A", ["A"])])


def test_templates_leave_exactly_one_binder():
    engine = structure_backend("protenix2dock")
    request = PredictionRequest.from_yaml(_DOCUMENT)
    with pytest.raises(UserInputError, match="恰好一条没有模板的蛋白链"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("A", ["C"])])
    with pytest.raises(UserInputError, match="恰好指定一条受体链"):
        engine.validate_templates(request, [_upload("A", ["A", "C"])])
    with pytest.raises(UserInputError, match="不在输入的蛋白序列中"):
        engine.validate_templates(request, [_upload("A", ["Z"])])


def test_receptor_templates_share_one_file_with_distinct_source_chains():
    request = PredictionRequest.from_yaml(_TWO_RECEPTORS)
    engine = structure_backend("protenix2dock")
    with pytest.raises(UserInputError, match="同一个结构文件"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("B", ["B"], name="other.pdb")])
    with pytest.raises(UserInputError, match="不同的 template_chain_id"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("A", ["B"])])
    engine.validate_templates(request, [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)])


def test_receptor_sequences_must_match_their_template_chain_residue_by_residue():
    engine = structure_backend("protenix2dock")
    with pytest.raises(UserInputError, match="逐一对应"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT.replace("sequence: AAA", "sequence: AAAA")),
                                  [_upload("A", ["A"])])
    with pytest.raises(UserInputError, match="不在输入的蛋白序列中"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT.replace("sequence: AAA\n", "\n")), [_upload("A", ["A"])])


def test_modifications_pocket_and_cyclic_bond_reach_the_engine_through_the_protenix_adapter(tmp_path, monkeypatch):
    command, archive = _execute(tmp_path, monkeypatch, _MODIFICATIONS + _POCKET, [_upload("A", ["A"])])
    job = _engine_input(command)
    receptor, binder = (entity["proteinChain"] for entity in job["sequences"])

    assert _option(command, "--entity_chains") == "A,C"
    assert _option(command, "--peptide_chain") == "C"
    assert _option(command, "--bond_pairs") == f"C:1:N,C:{len(_BINDER)}:C"
    assert "--blind_peptide" in command and "PROTENIX_POCKET_GUIDANCE=1" in command
    assert not {"--peptide_sequence", "--msa_mode", "--msa_cache_dir", "--msa_server_url"} & set(command)
    assert [modification["ptmPosition"] for modification in receptor["modifications"]] == [1]
    assert [modification["ptmPosition"] for modification in binder["modifications"]] == [3]
    assert {modification["ptmType"][:4] for modification in receptor["modifications"] + binder["modifications"]} == {"CCD_"}
    assert job["covalent_bonds"] == [{"entity1": 2, "copy1": 1, "position1": 1, "atom1": "N",
                                      "entity2": 2, "copy2": 1, "position2": 10, "atom2": "C"}]
    assert job["constraint"] == {"pocket": {"max_distance": 8.0, "binder_chain": {"entity": 2, "copy": 1},
                                            "contact_residues": [{"entity": 1, "copy": 1, "position": 2}]}}
    assert f"{Path(_option(command, '--work_dir')).parent / 'common_overlay'}:/cache/common:ro" in command
    assert receptor["unpairedMsaPath"].endswith("/_disabled.a3m") and binder["unpairedMsaPath"] == receptor["unpairedMsaPath"]

    import gemmi

    chains = {chain.name: chain for chain in gemmi.read_structure(_option(command, "--input"))[0]}
    assert list(chains) == ["A"]
    assert [(atom.pos.x, atom.pos.y, atom.pos.z) for atom in chains["A"][0]] == [(x, 0.0, 0.0) for _, x in _ATOMS]

    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        assert json.loads(zipped.read("protenix/protenix2dock_peptide.json")) == [job]
        assert {"protenix2dock/staged_complex.pdb", "protenix/custom_residues.cif", "protenix/input.yaml",
                "protenix/msa/A.a3m", "protenix/msa/C.a3m", "protenix/protenix2dock_docker.log",
                "protenix/output/protenix2dock_peptide/seed_42/predictions/boltz_protenix_sample_0.cif"} <= set(names)
    assert not (Path(_option(command, "--work_dir")).parent / "common_overlay").exists()


def test_execute_pins_the_receptor_from_the_template_and_runs_a_blind_binder(tmp_path, monkeypatch):
    command, archive = _execute(tmp_path, monkeypatch, _DOCUMENT, [_upload("A", ["A"])])

    script = command.index("vbio-protenix-v2-runtime:2.0.0") + 2
    assert command[script] == "/workspace/vbio/capabilities/protenix2dock/protenix2dock.py"
    assert command[1:4] == ["run", "--gpus", "device=3"]
    assert _option(command, "--mode") == "fixed"
    assert _option(command, "--seed") == "42"
    assert "--bond_pairs" not in command and "PROTENIX_POCKET_GUIDANCE" not in command
    assert "shared:/cache/common:ro" in command
    job = _engine_input(command)
    assert job["name"] == "protenix2dock_peptide" and "constraint" not in job and job["covalent_bonds"] == []
    assert [entity["proteinChain"]["sequence"] for entity in job["sequences"]] == ["AAA", _BINDER]
    work = Path(_option(command, "--work_dir")).parent
    assert sorted(path.name for path in (work / "input" / "msa").iterdir()) == ["A.a3m", "C.a3m", "_disabled.a3m"]

    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        assert {"protenix2dock/staged_complex.pdb", "protenix/protenix2dock_docker.log", "protenix/input.yaml",
                "protenix/msa/A.a3m", "protenix/msa/C.a3m",
                "protenix/output/protenix2dock_peptide/seed_42/predictions/boltz_protenix_summary_confidence_sample_0.json"} <= set(names)
        assert "protenix/custom_residues.cif" not in names


def test_two_receptor_chains_keep_their_template_coordinates(tmp_path, monkeypatch):
    command, _ = _execute(tmp_path, monkeypatch, _TWO_RECEPTORS,
                          [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)],
                          chains={"A": "AAA", "B": "AAA", "C": _BINDER})

    import gemmi

    chains = {chain.name: chain for chain in gemmi.read_structure(_option(command, "--input"))[0]}
    assert list(chains) == ["A", "B"]
    assert [atom.pos.x for atom in chains["B"][0]] == [x for _, x in _ATOMS]
    assert _option(command, "--entity_chains") == "A,B,C"


def test_engine_failures_surface_with_the_log_tail(tmp_path, monkeypatch):
    with pytest.raises(RuntimeError, match="exit code 1") as failure:
        _execute(tmp_path, monkeypatch, _DOCUMENT, [_upload("A", ["A"])], code=1)
    assert "engine failed" in str(failure.value)


def test_missing_structures_fail_even_when_the_engine_exits_zero(tmp_path, monkeypatch):
    engine = structure_backend("protenix2dock")
    processed, bundle = build_templates(_DOCUMENT, [_upload("A", ["A"])], str(tmp_path / "templates"))
    monkeypatch.setattr("backend.runtime.docker_exec.run_docker_streaming", lambda command, log_path: (0, "done"))
    monkeypatch.setattr("backend.runtime.docker_exec.remove_container", lambda name: None)
    monkeypatch.setattr(docker_cmd, "build_task_docker_skeleton",
                        lambda *, task_id, gpu_id, runtime_label, base_dir=None: (["docker", "run"], "p2d-test"))
    monkeypatch.setattr(docker_cmd, "protenix_runtime_mounts", lambda command, cache_overlay=None: None)
    monkeypatch.setattr(docker_cmd, "image_and_python", lambda image=None: ("image", "python"))
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0")

    with pytest.raises(RuntimeError, match="without a structure"):
        engine.execute(PredictionRequest.from_yaml(processed), BackendRunContext(
            temp_dir=str(tmp_path), yaml_content=processed, output_archive_path=str(tmp_path / "task.zip"),
            seed=42, task_id="task-1", options={"templates": bundle}))


def test_gpu_assignment_must_be_a_single_device(monkeypatch):
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0,1")
    with pytest.raises(RuntimeError, match="exactly one assigned GPU"):
        docker_cmd.assigned_gpu_id()
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "2")
    assert docker_cmd.assigned_gpu_id() == 2


def _app():
    from backend.routes.prediction import register_prediction_routes

    app = Flask(__name__)
    predict_task = mock.Mock()
    predict_task.apply_async.return_value = SimpleNamespace(id="task-1")
    register_prediction_routes(
        app,
        require_api_token=lambda handler: handler,
        logger=mock.Mock(),
        config_module=SimpleNamespace(MSA_SERVER_URL="", TENANT_MAX_DAILY=0),
        predict_task=predict_task,
        parse_bool=lambda value, default: default if value is None else str(value).lower() == "true",
        parse_int=lambda value, default: default if value is None else int(value),
        infer_use_msa_server_from_yaml_text=infer_use_msa_server_from_yaml_text,
        extract_template_meta_from_yaml=extract_template_meta_from_yaml,
        normalize_chain_id_list=normalize_chain_id_list,
        select_queue_for_capability=lambda capability, priority: {"online": True, "queue": f"cap.{capability}.{priority}"},
        capability_from_prediction_backend=capability_from_prediction_backend,
    )
    return app, predict_task


def _post(app, document=_DOCUMENT, upload=None, mode="fixed"):
    data = {"project_id": "p", "backend": "protenix2dock", "workflow": "prediction", "seed": "42",
            "yaml_file": (io.BytesIO(document.encode()), "input.yaml")}
    data["protenix2dock_mode"] = mode
    if upload:
        data["template_meta"] = json.dumps([{key: value for key, value in upload.items() if key != "content_base64"}])
        data["template_files"] = (io.BytesIO(base64.b64decode(upload["content_base64"])), upload["file_name"])
    return app.test_client().post("/predict", data=data, content_type="multipart/form-data")


def test_prediction_route_accepts_a_scaffold_submission_with_and_without_templates():
    app, predict_task = _app()
    response = _post(app)
    assert response.status_code == 400
    assert "需要上传受体模板结构，或用 pocket 约束指定 binder 链" in response.get_json()["error"]
    predict_task.apply_async.assert_not_called()

    response = _post(app, upload=_upload("A", ["A"]))
    assert response.status_code == 202
    assert predict_task.apply_async.call_args.kwargs["queue"] == "cap.protenix2dock.default"

    response = _post(app, document=_DOCUMENT + _POCKET)
    assert response.status_code == 202
    assert predict_task.apply_async.call_count == 2

    response = _post(app, document=_DOCUMENT + "properties:\n  - binder: C\n    target: A\n")
    assert response.status_code == 202
    assert predict_task.apply_async.call_count == 3


def test_without_templates_the_engine_predicts_the_scaffold_and_the_archive_keeps_it(tmp_path, monkeypatch):
    command, archive = _execute(tmp_path, monkeypatch, _DOCUMENT + _POCKET, [])

    assert "--input" not in command and "PROTENIX_POCKET_GUIDANCE=1" in command
    assert _option(command, "--peptide_chain") == "C" and _option(command, "--entity_chains") == "A,C"
    assert _engine_input(command)["constraint"]["pocket"]["binder_chain"] == {"entity": 2, "copy": 1}
    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        assert {"protenix2dock/scaffold.pdb", "protenix2dock/scaffold/scaffold/seed/predictions/boltz_protenix_sample_0.cif",
                "protenix/output/protenix2dock_peptide/seed_42/predictions/boltz_protenix_sample_0.cif"} <= set(names)
        assert "protenix2dock/staged_complex.pdb" not in names


def test_prediction_route_rejects_a_pocket_that_cannot_guide_at_submission():
    app, predict_task = _app()
    response = _post(app, _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[C, 1]]\n", _upload("A", ["A"]))
    assert response.status_code == 400
    assert "lies on the binder chain" in response.get_json()["error"]
    predict_task.apply_async.assert_not_called()


def test_templates_from_different_files_are_rejected_again_at_execution(tmp_path, monkeypatch):
    with pytest.raises(UserInputError, match="同一个结构文件"):
        _execute(tmp_path, monkeypatch, _TWO_RECEPTORS,
                 [_upload("A", ["A"]), _upload("B", ["B"], name="second.pdb")],
                 chains={"A": "AAA", "B": "AAA", "C": _BINDER})


def test_malformed_bond_constraints_are_rejected_as_user_input():
    base = _DOCUMENT + "constraints:\n"
    malformed = {
        "short atom": "  - bond: {atom1: [A], atom2: [A, 1, CA]}\n",
        "null residue": "  - bond: {atom1: [A, null, CA], atom2: [A, 1, CA]}\n",
        "non-integer residue": "  - bond: {atom1: [A, x, CA], atom2: [A, 1, CA]}\n",
        "string bond": "  - bond: foo\n",
    }
    for label, constraint in malformed.items():
        with pytest.raises(ValueError, match="bond") as failure:
            PredictionRequest.from_yaml(base + constraint)
        assert not isinstance(failure.value, IndexError)


def test_engine_runner_labels_the_container_with_its_task(tmp_path, monkeypatch):
    from backend.worker.docker_cmd import make_task_container_name, task_labels

    labels = task_labels("abc 123", "protenix2dock")
    assert labels == ["--name", "vbio-protenix2dock-abc-123", "--label", "boltz.task_id=abc 123",
                      "--label", "boltz.runtime=protenix2dock"]
    assert labels[1] == make_task_container_name("abc 123", "protenix2dock")


def test_a_crashed_engine_run_still_removes_the_custom_residue_overlay(tmp_path, monkeypatch):
    overlays = []
    real_merge = __import__("backend.runtime.run_single_prediction", fromlist=["merge_custom_ccd_with_existing_cache"]).merge_custom_ccd_with_existing_cache

    def merge(source, overlay_root, molecules, **kwargs):
        path = real_merge(source, overlay_root, molecules, **kwargs)
        overlays.append(path)
        return path

    monkeypatch.setattr("backend.runtime.run_single_prediction.merge_custom_ccd_with_existing_cache", merge)
    monkeypatch.setattr("backend.runtime.docker_exec.run_docker_streaming",
                        lambda command, log_path: (_ for _ in ()).throw(RuntimeError("engine crashed")))
    monkeypatch.setattr("backend.runtime.docker_exec.remove_container", lambda name: None)
    monkeypatch.setattr(docker_cmd, "build_task_docker_skeleton",
                        lambda *, task_id, gpu_id, runtime_label, base_dir=None: (["docker", "run"], "p2d-test"))
    monkeypatch.setattr(docker_cmd, "protenix_runtime_mounts", lambda command, cache_overlay=None: None)
    monkeypatch.setattr(docker_cmd, "image_and_python", lambda image=None: ("image", "python"))
    common = tmp_path / "common"
    common.mkdir()
    (common / "components.cif").write_text("data_ALA\n")
    (common / "components.cif.rdkit_mol.pkl").write_bytes(pickle.dumps({}))
    monkeypatch.setattr("backend.core.config.PROTENIX_COMMON_CACHE_DIR", str(common), raising=False)
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0")
    processed, bundle = build_templates(_MODIFICATIONS, [_upload("A", ["A"])], str(tmp_path / "templates"))
    (tmp_path / "task").mkdir()

    with pytest.raises(RuntimeError, match="engine crashed"):
        structure_backend("protenix2dock").execute(
            PredictionRequest.from_yaml(processed), BackendRunContext(
                temp_dir=str(tmp_path / "task"), yaml_content=processed, output_archive_path=str(tmp_path / "task.zip"),
                seed=42, task_id="task-1", options={"templates": bundle, "custom_ccd_molecules": [],
                                                    "alignments": _alignments(tmp_path, {"A": "AAA", "C": _BINDER})}))

    assert overlays and not any(path.exists() for path in overlays)


def test_a_pocket_binder_that_differs_from_the_untemplated_chain_is_rejected():
    document = "version: 1\nsequences:\n" + "".join(
        _PROTEIN.format(id=chain, sequence="AAA") for chain in ("A", "B")) + _PROTEIN.format(id="C", sequence=_BINDER)
    uploads = [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)]
    with pytest.raises(UserInputError, match="binder 链 B 带有模板"):
        structure_backend("protenix2dock").validate_templates(
            PredictionRequest.from_yaml(document + "constraints:\n  - pocket: {binder: B, contacts: [[A, 1]]}\n"), uploads)
    structure_backend("protenix2dock").validate_templates(
        PredictionRequest.from_yaml(document + "constraints:\n  - pocket: {binder: C, contacts: [[A, 1]]}\n"), uploads)


def _gemmi_template(sequence: str) -> str:
    import gemmi

    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    chain = gemmi.Chain("A")
    for index, letter in enumerate(sequence):
        residue = gemmi.Residue()
        residue.name, residue.seqid.num = {"A": "ALA", "C": "CYS"}[letter], index + 1
        for name, element, x in (("N", "N", 0.0), ("CA", "C", 1.5), ("C", "C", 2.5), ("O", "O", 3.6)):
            atom = gemmi.Atom()
            atom.name, atom.element = name, gemmi.Element(element)
            atom.pos = gemmi.Position(x + index * 3.8, 0.0, 0.0)
            residue.add_atom(atom)
        chain.add_residue(residue)
    structure[0].add_chain(chain)
    return structure.make_pdb_string()


def test_receptor_templates_must_match_the_sequence_residue_by_residue():
    from backend.runtime.backends import validate_prediction_input

    with pytest.raises(UserInputError, match="第 2 位不一致"):
        validate_prediction_input("protenix2dock", _DOCUMENT, [], [_upload("A", ["A"], content=_gemmi_template("ACA"))])
    with pytest.raises(UserInputError, match="输入 3 个残基"):
        validate_prediction_input("protenix2dock", _DOCUMENT, [], [_upload("A", ["A"], content=_gemmi_template("AAAA"))])
    validate_prediction_input("protenix2dock", _DOCUMENT, [], [_upload("A", ["A"], content=_gemmi_template("AAA"))])


def test_score_preserves_both_uploaded_chains(tmp_path, monkeypatch):
    uploads = [_upload("A", ["A"]), _upload("B", ["C"], _backbone("B"), "peptide.pdb")]
    command, _ = _execute(tmp_path, monkeypatch, _DOCUMENT.replace(_BINDER, "AAA"), uploads,
                          chains={"A": "AAA", "C": "AAA"}, mode="score")
    assert _option(command, "--mode") == "score"
    assert "--blind_peptide" not in command
    assert _option(command, "--peptide_chain") == "C"
    assert {line[21] for line in Path(_option(command, "--input")).read_text().splitlines()
            if line.startswith("ATOM")} == {"A", "C"}


def test_fit_accepts_a_pocket(tmp_path, monkeypatch):
    command, _ = _execute(tmp_path, monkeypatch, _DOCUMENT + _POCKET, [_upload("A", ["A"])], mode="fit")
    assert _option(command, "--mode") == "fit"
    assert "--blind_peptide" in command
    assert "PROTENIX_POCKET_GUIDANCE=1" in command


def test_prediction_route_checks_the_requested_docking_mode():
    app, task = _app()
    upload = _upload("A", ["A"])
    for mode in ("score", "unknown"):
        assert _post(app, upload=upload, mode=mode).status_code == 400
    assert _post(app, document=_DOCUMENT + _POCKET, mode="score", upload=upload).status_code == 400
    task.apply_async.assert_not_called()
    assert _post(app, upload=upload, mode="fit").status_code == 202
    assert task.apply_async.call_args.kwargs["args"][0]["protenix2dock_mode"] == "fit"


def test_mixed_chirality_requires_fit():
    from backend.runtime.backends.request import Modification

    engine = structure_backend("protenix2dock")
    request = PredictionRequest.from_yaml(_DOCUMENT)
    binder = request.polymer_chains()["C"]
    binder.sequence = "AGK"
    uploads = [_upload("A", ["A"])]
    for mode in ("fixed", "fit"):
        engine.validate_templates(request, uploads, mode=mode)
    binder.modifications = [Modification(1, "DAL")]
    with pytest.raises(UserInputError, match="Fit"):
        engine.validate_templates(request, uploads, mode="fixed")
    engine.validate_templates(request, uploads, mode="fit")
    binder.modifications.append(Modification(3, "DLY"))
    for mode in ("fixed", "fit"):
        engine.validate_templates(request, uploads, mode=mode)
