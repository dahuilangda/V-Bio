from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.runtime.backends import structure_backend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.protenix_adapter import parse_yaml_for_protenix


def _document(pocket: str | None = None) -> str:
    text = "sequences:\n  - protein:\n      id: A\n      sequence: " + "M" * 20 + "\n      msa: empty\n  - protein:\n      id: B\n      sequence: " + "L" * 8 + "\n      msa: empty\n"
    return text + (pocket or "")


_POCKET = "constraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 10], [A, 12]]\n      max_distance: 6\n"
_BLOCK = {"pocket": {"max_distance": 6.0, "binder_chain": {"entity": 2, "copy": 1},
                     "contact_residues": [{"entity": 1, "copy": 1, "position": 10}, {"entity": 1, "copy": 1, "position": 12}]}}


def test_pocket_constraint_becomes_the_protenix_constraint_block():
    prep = parse_yaml_for_protenix(_document(_POCKET))
    assert prep.payload[0]["constraint"] == _BLOCK
    assert "constraint" not in parse_yaml_for_protenix(_document()).payload[0]
    assert parse_yaml_for_protenix(_document(_POCKET.replace("max_distance: 6", ""))).payload[0]["constraint"]["pocket"]["max_distance"] == 8.0


@pytest.mark.parametrize("message, pocket", [
    ("at least 4.5", "constraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 1]]\n      max_distance: 3\n"),
    ("binder references unknown chain", "constraints:\n  - pocket:\n      binder: Z\n      contacts: [[A, 1]]\n"),
    ("unknown chain", "constraints:\n  - pocket:\n      binder: B\n      contacts: [[Z, 1]]\n"),
    ("binder must be a protein", "sequences:\n  - protein:\n      id: A\n      sequence: " + "M" * 20 + "\n  - ligand:\n      id: B\n      smiles: CCO\nconstraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 1]]\n"),
    ("at least one contact", "constraints:\n  - pocket:\n      binder: B\n      contacts: []\n"),
    ("lies on the binder chain", "constraints:\n  - pocket:\n      binder: B\n      contacts: [[B, 1]]\n"),
    ("must be a protein residue", "sequences:\n  - protein:\n      id: A\n      sequence: " + "M" * 20 + "\n  - protein:\n      id: B\n      sequence: " + "L" * 8 + "\n  - ligand:\n      id: L\n      smiles: CCO\nconstraints:\n  - pocket:\n      binder: B\n      contacts: [[L, 1]]\n"),
    ("one pocket constraint", "constraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 1]]\n  - pocket:\n      binder: B\n      contacts: [[A, 2]]\n"),
    ("pocket contact residue", "constraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 0]]\n"),
])
def test_pocket_constraints_the_engine_cannot_read_are_rejected(message, pocket):
    with pytest.raises(ValueError, match=message):
        parse_yaml_for_protenix(_document(pocket))


def test_unknown_constraint_types_are_still_rejected():
    with pytest.raises(ValueError, match="Unsupported constraint type"):
        parse_yaml_for_protenix(_document("constraints:\n  - contact:\n      token1: [A, 1]\n      token2: [B, 1]\n"))


@pytest.mark.parametrize("name", ["protenix", "protenix2dock"])
def test_both_protenix_backends_reject_a_bad_pocket_at_submission(name):
    with pytest.raises(ValueError, match="lies on the binder chain"):
        structure_backend(name).prepare(PredictionRequest.from_yaml(_document(
            "constraints:\n  - pocket:\n      binder: B\n      contacts: [[B, 1]]\n")))
    structure_backend(name).post_validate(PredictionRequest.from_yaml(_document(_POCKET)))


def _protenix_execute(tmp_path, monkeypatch, document: str):
    from backend.core import config
    from backend.runtime import docker_exec, run_single_prediction
    from backend.runtime.backends.base import BackendRunContext
    from backend.worker import docker_cmd

    source = tmp_path / "source"
    (source / "runner").mkdir(parents=True)
    (source / "runner" / "inference.py").write_text("")
    model = tmp_path / "model"
    model.mkdir()
    (model / "protenix-v2.pt").write_text("")
    common = tmp_path / "common"
    common.mkdir()
    for name, value in {"PROTENIX_COMMON_CACHE_DIR": str(common), "PROTENIX_CONTAINER_APP_DIR": "/app",
                        "PROTENIX_CONTAINER_MODEL_DIR": "/workspace/model", "PROTENIX_DOCKER_IMAGE": "protenix-image",
                        "PROTENIX_MODEL_DIR": str(model), "PROTENIX_MODEL_NAME": "protenix-v2",
                        "PROTENIX_SOURCE_DIR": str(source), "PROTENIX_DOCKER_EXTRA_ARGS": "",
                        "PROTENIX_INFER_EXTRA_ARGS": "", "PROTENIX_USE_HOST_USER": ""}.items():
        monkeypatch.setattr(config, name, value, raising=False)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    commands = []

    def streaming(command, log_path):
        commands.append(command)
        Path(log_path).write_text("ok\n")
        output = next(part.split(":")[0] for part in command if part.endswith(":/workspace/protenix_output"))
        (Path(output) / "structure.cif").write_text("data_x\n")
        return 0, "ok"

    monkeypatch.setattr(docker_cmd, "ensure_image", lambda image: None)
    monkeypatch.setattr(docker_exec, "run_docker_streaming", streaming)
    monkeypatch.setattr(docker_exec, "remove_container", lambda name: None)
    monkeypatch.setattr(run_single_prediction, "_normalize_protenix_output_permissions", lambda **kwargs: None, raising=False)
    monkeypatch.setattr(run_single_prediction, "_raise_if_protenix_reported_error_without_structure", lambda *args: None, raising=False)
    monkeypatch.setattr(run_single_prediction, "_run_protenix_ipsae_postprocess", lambda **kwargs: [], raising=False)
    monkeypatch.setattr(run_single_prediction, "run_protenix_affinity_pipeline", lambda **kwargs: [], raising=False)
    (tmp_path / "task").mkdir()
    structure_backend("protenix").execute(
        PredictionRequest.from_yaml(document),
        BackendRunContext(temp_dir=str(tmp_path / "task"), yaml_content=document,
                          output_archive_path=str(tmp_path / "task" / "results.zip"), seed=1))
    return commands[0]


@pytest.mark.parametrize("document, guided", [(_document(_POCKET), True), (_document(), False)])
def test_protenix_passes_pocket_guidance_to_the_engine(tmp_path, monkeypatch, document, guided):
    command = _protenix_execute(tmp_path, monkeypatch, document)
    assert ("PROTENIX_POCKET_GUIDANCE=1" in command) is guided
    assert ("--sample_diffusion.guidance.enable" in command) is guided
    inputs = next(part.split(":")[0] for part in command if part.endswith(":/workspace/protenix_input"))
    payload = json.loads((Path(inputs) / "input.json").read_text())[0]
    assert ("constraint" in payload) is guided
