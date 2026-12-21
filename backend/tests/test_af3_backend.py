from __future__ import annotations

from pathlib import Path

import pytest

from backend.core import config
from backend.runtime import docker_exec, ipsae_postprocess, run_single_prediction
from backend.runtime.backends import structure_backend
from backend.runtime.backends.base import BackendRunContext
from backend.runtime.backends.request import PredictionRequest

_DOCUMENT = "sequences:\n  - protein: {id: A, sequence: MMMM, msa: empty}\n"


@pytest.fixture
def af3_env(tmp_path, monkeypatch, request):
    document = getattr(request, "param", _DOCUMENT)
    for name in ("ALPHAFOLD3_MODEL_DIR", "ALPHAFOLD3_DATABASE_DIR", "ALPHAFOLD3_JAX_CACHE_DIR", "COLABFOLD_JOBS_DIR"):
        path = tmp_path / name.lower()
        path.mkdir()
        monkeypatch.setattr(config, name, str(path), raising=False)
    for filename in ("uniref90_2022_05.fa", "uniprot_all_2021_04.fa", "mgy_clusters_2022_05.fa",
                     "bfd-first_non_consensus_sequences.fasta"):
        (tmp_path / "alphafold3_database_dir" / filename).write_text(">a\nMK\n")
    monkeypatch.setattr(config, "ALPHAFOLD3_DOCKER_IMAGE", "af3-image", raising=False)
    monkeypatch.setattr(config, "ALPHAFOLD3_DOCKER_EXTRA_ARGS", "", raising=False)
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(config, "WORKER_SHARED_TMP_ROOT", str(tmp_path / "scratch"))
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0")
    commands = []

    def streaming(command, log_path):
        commands.append(command)
        Path(log_path).write_text("ok\n")
        output = next(part.split(":")[0] for part in command if ":/root/af_output" in part or ":/workspace/af_output" in part)
        (Path(output) / "af3_model.cif").write_text("data_x\n")
        return 0, "ok"

    monkeypatch.setattr(docker_exec, "run_docker_streaming", streaming)
    monkeypatch.setattr(docker_exec, "remove_container", lambda name: None)
    monkeypatch.setattr("backend.worker.docker_cmd.ensure_image", lambda image: None)
    monkeypatch.setattr(ipsae_postprocess, "run_af3_ipsae_postprocess", lambda *args, **kwargs: [])
    monkeypatch.setattr(run_single_prediction, "run_af3_affinity_pipeline", lambda *args, **kwargs: [])
    (tmp_path / "task").mkdir()
    structure_backend("alphafold3").execute(
        PredictionRequest.from_yaml(document),
        BackendRunContext(temp_dir=str(tmp_path / "task"), yaml_content=document,
                          output_archive_path=str(tmp_path / "task" / "results.zip"), seed=1, task_id="task-1"))
    return commands[0]


@pytest.mark.parametrize("af3_env", [_DOCUMENT.replace("msa: empty", "msa: empty, cyclic: true")], indirect=True)
def test_af3_installs_cyclic_features_for_closed_chains(af3_env):
    entry = af3_env.index("python")
    assert af3_env[entry + 1:entry + 3] == ["/workspace/af_input/af3_cyclic.py", "run_alphafold.py"]
    mount = next(part for part in af3_env if part.endswith(":/workspace/af_input"))
    assert (Path(mount.split(":")[0]) / "af3_cyclic.py").is_file()


def test_af3_names_and_labels_its_container(af3_env):
    assert af3_env[af3_env.index("python") + 1] == "run_alphafold.py"
    command = af3_env

    assert command[command.index("--name") + 1].startswith("vbio-alphafold3-task-1")
    assert command[command.index("--label") + 1] == "boltz.task_id=task-1"
    assert "boltz.runtime=alphafold3" in command


def test_af3_pins_the_assigned_gpu_and_mounts_models_read_only(af3_env):
    command = af3_env
    mounts = {part.split(":")[1]: part.split(":")[2] if part.count(":") == 2 else "rw"
              for part in command if part.startswith("/") and ":/" in part}

    assert command[command.index("--gpus") + 1] == "device=0"
    assert mounts == {"/workspace/af_input": "rw", "/workspace/af_output": "rw", "/workspace/models": "ro",
                      "/workspace/public_databases": "ro", "/workspace/af_cache": "rw"}


def test_af3_does_not_override_an_explicit_runtime_in_extra_args(tmp_path, monkeypatch):
    for name in ("ALPHAFOLD3_MODEL_DIR", "ALPHAFOLD3_DATABASE_DIR", "ALPHAFOLD3_JAX_CACHE_DIR", "COLABFOLD_JOBS_DIR"):
        (tmp_path / name.lower()).mkdir()
        monkeypatch.setattr(config, name, str(tmp_path / name.lower()), raising=False)
    for filename in ("uniref90_2022_05.fa", "uniprot_all_2021_04.fa", "mgy_clusters_2022_05.fa",
                     "bfd-first_non_consensus_sequences.fasta"):
        (tmp_path / "alphafold3_database_dir" / filename).write_text(">a\nMK\n")
    monkeypatch.setattr(config, "ALPHAFOLD3_DOCKER_IMAGE", "af3-image", raising=False)
    monkeypatch.setattr(config, "ALPHAFOLD3_DOCKER_EXTRA_ARGS", "--runtime=nvidia", raising=False)
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(tmp_path / "results"))
    monkeypatch.setattr(config, "WORKER_SHARED_TMP_ROOT", str(tmp_path / "scratch"))
    monkeypatch.setenv("VBIO_ASSIGNED_GPU_ID", "0")
    commands = []

    def streaming(command, log_path):
        commands.append(command)
        Path(log_path).write_text("ok\n")
        return 1, "stop"

    monkeypatch.setattr(docker_exec, "run_docker_streaming", streaming)
    monkeypatch.setattr(docker_exec, "remove_container", lambda name: None)
    monkeypatch.setattr("backend.worker.docker_cmd.ensure_image", lambda image: None)
    (tmp_path / "task").mkdir()
    with pytest.raises(RuntimeError):
        structure_backend("alphafold3").execute(
            PredictionRequest.from_yaml(_DOCUMENT),
            BackendRunContext(temp_dir=str(tmp_path / "task"), yaml_content=_DOCUMENT,
                              output_archive_path=str(tmp_path / "task" / "results.zip"), seed=1, task_id="task-1"))
    assert [part for part in commands[0] if part == "--runtime" or part.startswith("--runtime=")] == ["--runtime=nvidia"]


def test_a_null_ccd_falls_through_to_the_smiles():
    from backend.runtime.af3_adapter import parse_yaml_for_af3

    document = "sequences:\n  - protein: {id: A, sequence: MMMM, msa: empty}\n  - ligand: {id: L, ccd: null, smiles: CCO}\n"
    molecule = parse_yaml_for_af3(document).other_molecules[0]

    assert molecule.payload == "CCO"
    assert molecule.moltype.name == "SMILES"


def test_each_protein_chain_takes_the_templates_aligned_to_it():
    from backend.runtime.backends.af3 import _attach_templates

    af3_json = {"sequences": [
        {"protein": {"id": ["A"], "sequence": "MKT", "templates": []}},
        {"protein": {"id": ["B"], "sequence": "WY"}},
        {"ligand": {"id": ["L"], "smiles": "CCO"}}]}
    template = {"mmcif": "data_a", "queryIndices": [0, 1], "templateIndices": [0, 1]}

    _attach_templates(af3_json, [dict(template, target_chain_ids=["A"]),
                                 dict(template, target_chain_ids=["B"], mmcif="data_b")])

    protein_a, protein_b, ligand = (next(iter(entry.values())) for entry in af3_json["sequences"])
    assert protein_a["templates"] == [template]
    assert protein_b["templates"] == [dict(template, mmcif="data_b")]
    assert "templates" not in ligand
