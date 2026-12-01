from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from flask import Flask

from backend.core.errors import UserInputError
from backend.runtime.backends import structure_backend
from backend.runtime.backends.base import BackendRunContext
from backend.runtime.backends.protenix2dock import Protenix2DockBackend, _assigned_gpu_id
from backend.runtime.backends.protenix import ProtenixBackend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.docker_exec import remove_container
from backend.runtime.msa_pipeline import AlignmentBundle, get_sequence_hash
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


def _upload(chain: str, targets: list[str], content: str = _RECEPTOR, name: str = "receptor.pdb") -> dict:
    return {"file_name": name, "format": "pdb", "template_chain_id": chain, "target_chain_ids": list(targets),
            "content_base64": base64.b64encode(content.encode()).decode()}


def _alignments(tmp_path: Path, chains: dict[str, str]) -> AlignmentBundle:
    paths = {}
    for chain, sequence in chains.items():
        paths[chain] = tmp_path / f"{chain}.a3m"
        paths[chain].write_text(f">query\n{sequence}\n")
    return AlignmentBundle(paths=paths, fetched=True)


def _execute(tmp_path, monkeypatch, document, uploads, *, code=0, seed=42, chains=None):
    engine = structure_backend("protenix2dock")
    processed, bundle = build_templates(document, uploads, str(tmp_path / "templates"))
    chains = chains or {"A": "AAA", "C": _BINDER}
    commands = []

    def streaming(command, log_path):
        commands.append(command)
        Path(log_path).write_text("ok\n")
        if code:
            return code, "engine failed"
        work = Path(command[command.index("--work_dir") + 1])
        work.mkdir(parents=True)
        (work / "input.json").write_text(json.dumps([{"name": "protenix2dock_peptide", "sequences": []}]))
        predictions = Path(command[command.index("--output_dir") + 1]) / "protenix2dock_peptide" / "seed_42" / "predictions"
        predictions.mkdir(parents=True)
        (predictions / "boltz_protenix_sample_0.cif").write_text("data_sample\n")
        (predictions / "boltz_protenix_summary_confidence_sample_0.json").write_text("{}")
        return 0, "ok"

    monkeypatch.setattr("backend.runtime.docker_exec.run_docker_streaming", streaming)
    monkeypatch.setattr("backend.runtime.docker_exec.remove_container", lambda name: None)
    monkeypatch.setattr(docker_cmd, "build_task_docker_skeleton",
                        lambda *, task_id, gpu_id, runtime_label: (["docker", "run", "--gpus", f"device={gpu_id}"], "p2d-test"))
    monkeypatch.setattr(docker_cmd, "protenix_runtime_mounts",
                        lambda command: command.extend(["--volume", "model:/workspace/model:ro"]))
    monkeypatch.setattr(docker_cmd, "image_and_python", lambda image=None: ("vbio-protenix-v2-runtime:2.0.0", "python"))
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "3")
    archive = tmp_path / "out" / "task_results.zip"
    archive.parent.mkdir(parents=True, exist_ok=True)
    engine.execute(
        PredictionRequest.from_yaml(processed),
        BackendRunContext(temp_dir=str(tmp_path / "task"), yaml_content=processed, output_archive_path=str(archive),
                          seed=seed, task_id="task-1",
                          options={"templates": bundle, "alignments": _alignments(tmp_path, chains)}))
    return commands[0], archive


def _option(command: list[str], flag: str) -> str:
    return command[command.index(flag) + 1]


def test_protenix2dock_is_its_own_backend_for_predictions_and_the_protenix_predictor_for_design():
    assert isinstance(structure_backend("protenix2dock"), Protenix2DockBackend)
    assert isinstance(structure_backend("protenix2dock", "peptide_design"), ProtenixBackend)
    from backend.core.engine_capabilities import engines_for_workflow

    assert "protenix2dock" in engines_for_workflow("prediction")


@pytest.mark.parametrize("message, document", [
    ("只接受蛋白链", _DOCUMENT + "  - ligand:\n      id: L\n      smiles: CCO\n"),
    ("标准氨基酸", _DOCUMENT.replace("sequence: AAA", "sequence: AAA\n      modifications:\n        - {position: 1, ccd: MSE}")),
    ("pocket", _DOCUMENT + "constraints:\n  - pocket:\n      binder: C\n      contacts: [[A, 1]]\n"),
    ("单个字母或数字", _DOCUMENT.replace("id: C", "id: CD")),
    ("只支持 binder 链首尾环化", _DOCUMENT + "constraints:\n  - bond:\n      atom1: [A, 1, CA]\n      atom2: [A, 3, CA]\n"),
])
def test_submissions_breaking_the_scaffold_contract_are_rejected(message, document):
    with pytest.raises(UserInputError, match=message):
        structure_backend("protenix2dock").prepare(PredictionRequest.from_yaml(document))


def test_templates_are_required_and_leave_exactly_one_binder():
    engine = structure_backend("protenix2dock")
    request = PredictionRequest.from_yaml(_DOCUMENT)
    with pytest.raises(UserInputError, match="需要为受体链上传模板结构"):
        engine.validate_templates(request, [])
    with pytest.raises(UserInputError, match="恰好一条没有模板的蛋白链"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("A", ["C"])])
    with pytest.raises(UserInputError, match="恰好一条没有模板的蛋白链"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT.replace("sequence: " + _BINDER, "sequence: AAA")),
                                  [_upload("A", ["A", "C"])])
    with pytest.raises(UserInputError, match="不在输入的蛋白序列中"):
        engine.validate_templates(request, [_upload("A", ["Z"])])


def test_receptor_templates_share_one_file_with_distinct_source_chains():
    request = PredictionRequest.from_yaml(_TWO_RECEPTORS)
    engine = structure_backend("protenix2dock")
    with pytest.raises(UserInputError, match="同一个结构文件"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("B", ["B"], name="other.pdb")])
    with pytest.raises(UserInputError, match="不同的 template_chain_id"):
        engine.validate_templates(request, [_upload("A", ["A"]), _upload("A", ["B"])])
    with pytest.raises(UserInputError, match="只支持 binder 链首尾环化"):
        engine.validate_templates(
            PredictionRequest.from_yaml(_TWO_RECEPTORS.replace("id: B\n      sequence: AAA", "id: B\n      sequence: AAA\n      cyclic: true")),
            [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)])
    engine.validate_templates(request, [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)])


def test_receptor_sequences_must_match_their_template_chain_residue_by_residue():
    engine = structure_backend("protenix2dock")
    with pytest.raises(UserInputError, match="逐一对应"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT.replace("sequence: AAA", "sequence: AAAA")),
                                  [_upload("A", ["A"])])
    with pytest.raises(UserInputError, match="不在输入的蛋白序列中"):
        engine.validate_templates(PredictionRequest.from_yaml(_DOCUMENT.replace("sequence: AAA\n", "\n")), [_upload("A", ["A"])])


def test_the_binder_may_be_cyclic_and_its_head_to_tail_bond_reaches_the_engine(tmp_path, monkeypatch):
    document = _DOCUMENT.replace("sequence: " + _BINDER, "sequence: " + _BINDER + "\n      cyclic: true")

    command, archive = _execute(tmp_path, monkeypatch, document, [_upload("A", ["A"])])

    assert _option(command, "--bond_pairs") == f"C:1:N,C:{len(_BINDER)}:C"
    with zipfile.ZipFile(archive) as zipped:
        assert "protenix/output/protenix2dock_peptide/seed_42/predictions/boltz_protenix_sample_0.cif" in zipped.namelist()


def test_execute_pins_the_receptor_from_the_template_and_runs_a_blind_binder(tmp_path, monkeypatch):
    command, archive = _execute(tmp_path, monkeypatch, _DOCUMENT, [_upload("A", ["A"])])

    script = command.index("vbio-protenix-v2-runtime:2.0.0") + 2
    assert command[script] == "/workspace/vbio/capabilities/protenix2dock/protenix2dock.py"
    assert _option(command, "--mode") == "peptide"
    assert _option(command, "--peptide_chain") == "C"
    assert _option(command, "--peptide_sequence") == _BINDER
    assert _option(command, "--msa_mode") == "env"
    assert _option(command, "--seed") == "42"
    assert "--blind_peptide" in command
    assert "--bond_pairs" not in command and "--msa_server_url" not in command
    assert command[1:4] == ["run", "--gpus", "device=3"]
    staged = Path(_option(command, "--input"))
    cache = Path(_option(command, "--msa_cache_dir"))
    assert sorted(path.name for path in cache.iterdir()) == sorted(
        f"msa_{get_sequence_hash(sequence)}.a3m" for sequence in ("AAA", _BINDER))

    import gemmi

    structure = gemmi.read_structure(str(staged))
    structure.setup_entities()
    chains = {chain.name: chain for chain in structure[0]}
    assert list(chains) == ["A", "C"]
    assert [(atom.pos.x, atom.pos.y, atom.pos.z) for atom in chains["A"][0]] == [(x, 0.0, 0.0) for _, x in _ATOMS]
    assert [residue.name for residue in chains["C"]][:4] == ["ALA", "CYS", "ASP", "GLU"]
    assert all(residue.entity_type == gemmi.EntityType.Polymer for chain in structure[0] for residue in chain)
    receptor = [atom.pos for residue in chains["A"] for atom in residue]
    binder = [atom.pos for residue in chains["C"] for atom in residue]
    centre = lambda atoms: [sum(p.x for p in atoms) / len(atoms), sum(p.y for p in atoms) / len(atoms), sum(p.z for p in atoms) / len(atoms)]
    gap = [b - a for a, b in zip(centre(receptor), centre(binder))]
    assert gap[0] > 20.0 and abs(gap[1]) < 1e-2 and abs(gap[2]) < 1e-2

    with zipfile.ZipFile(archive) as zipped:
        names = zipped.namelist()
        assert {"protenix2dock/staged_complex.pdb", "protenix/protenix2dock_docker.log", "protenix/input.yaml",
                "protenix/msa/A.a3m", "protenix/msa/C.a3m",
                "protenix/output/protenix2dock_peptide/seed_42/predictions/boltz_protenix_summary_confidence_sample_0.json"} <= set(names)
        assert json.loads(zipped.read("protenix/protenix2dock_peptide.json")) == [{"name": "protenix2dock_peptide", "sequences": []}]


def test_two_receptor_chains_keep_their_template_coordinates(tmp_path, monkeypatch):
    command, _ = _execute(tmp_path, monkeypatch, _TWO_RECEPTORS,
                          [_upload("A", ["A"]), _upload("B", ["B"], content=_TWO_CHAINS)],
                          chains={"A": "AAA", "B": "AAA", "C": _BINDER})

    import gemmi

    chains = {chain.name: chain for chain in gemmi.read_structure(_option(command, "--input"))[0]}
    assert list(chains) == ["A", "B", "C"]
    assert [atom.pos.x for atom in chains["B"][0]] == [x for _, x in _ATOMS]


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
                        lambda *, task_id, gpu_id, runtime_label: (["docker", "run"], "p2d-test"))
    monkeypatch.setattr(docker_cmd, "protenix_runtime_mounts", lambda command: None)
    monkeypatch.setattr(docker_cmd, "image_and_python", lambda image=None: ("image", "python"))
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0")

    with pytest.raises(RuntimeError, match="without a structure"):
        engine.execute(PredictionRequest.from_yaml(processed), BackendRunContext(
            temp_dir=str(tmp_path), yaml_content=processed, output_archive_path=str(tmp_path / "task.zip"),
            seed=42, task_id="task-1", options={"templates": bundle}))


def test_gpu_assignment_must_be_a_single_device(monkeypatch):
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0,1")
    with pytest.raises(RuntimeError, match="exactly one assigned GPU"):
        _assigned_gpu_id()
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "2")
    assert _assigned_gpu_id() == 2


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


def _post(app, upload=None):
    data = {"project_id": "p", "backend": "protenix2dock", "workflow": "prediction", "seed": "42",
            "yaml_file": (io.BytesIO(_DOCUMENT.encode()), "input.yaml")}
    if upload:
        data["template_meta"] = json.dumps([{key: value for key, value in upload.items() if key != "content_base64"}])
        data["template_files"] = (io.BytesIO(base64.b64decode(upload["content_base64"])), upload["file_name"])
    return app.test_client().post("/predict", data=data, content_type="multipart/form-data")


def test_prediction_route_accepts_a_scaffold_submission_and_rejects_a_missing_template():
    app, predict_task = _app()
    response = _post(app)
    assert response.status_code == 400
    assert "需要为受体链上传模板结构" in response.get_json()["error"]
    predict_task.apply_async.assert_not_called()

    response = _post(app, _upload("A", ["A"]))
    assert response.status_code == 202
    predict_task.apply_async.assert_called_once()
    assert predict_task.apply_async.call_args.kwargs["queue"] == "cap.protenix2dock.default"


def test_templates_from_different_files_are_rejected_again_at_execution(tmp_path, monkeypatch):
    with pytest.raises(UserInputError, match="同一个结构文件"):
        _execute(tmp_path, monkeypatch, _TWO_RECEPTORS,
                 [_upload("A", ["A"]), _upload("B", ["B"], name="second.pdb")],
                 chains={"A": "AAA", "B": "AAA", "C": _BINDER})
