from __future__ import annotations

import base64
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core import celery_app as celery_module
from backend.runtime import candidate_pool, rfd4_adapter, rfd4_strategy, run_single_prediction
from backend.runtime.design_strategy import Candidate, Rfd4Strategy

TARGET = [{"name": "target.cif", "content": "data_target\n"}]
_TARGET_PDB = 'ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00 20.00           N\nATOM      2  CA  ALA A   1       1.458   0.000   0.000  1.00 20.00           C\nATOM      3  C   ALA A   1       2.516   0.000   0.000  1.00 20.00           C\nATOM      4  O   ALA A   1       3.640   0.000   0.000  1.00 20.00           O\nATOM      5  N   ALA A   2       3.800   0.000   0.000  1.00 20.00           N\nATOM      6  CA  ALA A   2       5.258   0.000   0.000  1.00 20.00           C\nATOM      7  C   ALA A   2       6.316   0.000   0.000  1.00 20.00           C\nATOM      8  O   ALA A   2       7.440   0.000   0.000  1.00 20.00           O\nATOM      9  N   ALA A   3       7.600   0.000   0.000  1.00 20.00           N\nATOM     10  CA  ALA A   3       9.058   0.000   0.000  1.00 20.00           C\nATOM     11  C   ALA A   3      10.116   0.000   0.000  1.00 20.00           C\nATOM     12  O   ALA A   3      11.240   0.000   0.000  1.00 20.00           O\nEND\n'


def generated_cif(residues=("CYS", "ALA", "NLE", "CYS", "GLY", "CYS")) -> str:
    rows = []
    atom_id = 0
    for index, name in enumerate(residues, start=1):
        for atom_name, symbol in (("N", "N"), ("CA", "C"), ("C", "C"), ("O", "O")):
            atom_id += 1
            rows.append(
                f"ATOM {atom_id} {symbol} {atom_name} . {name} B 1 {index} ? "
                f"0.000 0.000 {index:.3f} 1.00 20.00 {index} {name} B {atom_name} 1")
    tags = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id", "label_comp_id",
            "label_asym_id", "label_entity_id", "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x",
            "Cartn_y", "Cartn_z", "occupancy", "B_iso_or_equiv", "auth_seq_id", "auth_comp_id",
            "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"]
    return "\n".join(["data_g", "#", "loop_"] + [f"_atom_site.{tag}" for tag in tags] + rows) + "\n"


def write_archive(path: Path, files: dict[str, str | bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)


def linear_archive(path: Path, binders=("CREEECWA",)) -> None:
    structures = {
        f"design_{index}/model_generated.cif": generated_cif(
            ["CYS", "ARG", "GLU", "GLU", "GLU", "CYS", "TRP", "ALA"] if binder == "CREEECWA" else binder)
        for index, binder in enumerate(binders)
    }
    write_archive(path, structures)


class FinishedResult:
    def __init__(self, task_id, result):
        self.id = task_id
        self.state = "SUCCESS"
        self.result = result


def make_strategy(tmp_path, design_mode="linear", options=None, molecules=None) -> Rfd4Strategy:
    return Rfd4Strategy(
        temp_dir=str(tmp_path),
        yaml_content="version: 1\nsequences: []\n",
        design_mode=design_mode,
        options=options or {},
        target_sequence="T" * 20,
        pocket_author_contacts=[("A", 41)],
        template_inputs=TARGET,
        spec=None,
        parent_task_id="parent-1",
        queue="cap.rfd4.default",
        molecules=molecules)


CHA1 = {"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L", "kind": "residue"}
FIXED = [{"position": 3, "ccd": "MSE"}, {"position": 9, "ccd": "CHA1"}]


@pytest.fixture
def dispatched(monkeypatch):
    sent = []
    monkeypatch.setattr(candidate_pool, "register_subtask", lambda *args: None)

    def send_task(name, args, queue):
        payload = args[0]
        archive = Path(payload["candidate_dir"]) / "generation.zip"
        sent.append((name, payload, queue))
        return SimpleNamespace(id=f"cand-{len(sent)}", archive=archive)

    monkeypatch.setattr(celery_module.celery_app, "send_task", send_task)

    def drain(items, submit, parent_task_id, on_done, policy, **kwargs):
        for item in items:
            result = submit(item)
            on_done(item, {"archive_path": str(result.archive)}, "SUCCESS")
        return list(items)

    monkeypatch.setattr(candidate_pool, "drain", drain)
    return sent


def test_linear_generation_runs_as_one_subtask_and_reads_summary_candidates(tmp_path, dispatched):
    strategy = make_strategy(tmp_path)
    linear_archive(tmp_path / "rfd4_generation" / "gen_001" / "linear" / "generation.zip")
    candidates = list(strategy.propose(1, [{"sequence": "IGNORED"}], 3))
    name, payload, queue = dispatched[0]
    assert (name, queue) == ("tasks.peptide_candidate_worker_task", "cap.rfd4.default")
    assert payload["backend"] == "rfd4"
    assert payload["parent_task_id"] == "parent-1"
    assert payload["predict_args"] == {
        "rfd4_spec": None, "rfd4_num_designs": 3, "template_inputs": TARGET,
        "rfd4_fixed_residues": None, "rfd4_fixed_length": None,
        "rfd4_residue_definitions": None, "rfd4_seed_pocket": None}
    assert candidates == [Candidate("CREEECWA", [], [1, 6], "rfd4")]
    assert set(strategy.artifacts()) == {"rfd4_generated/linear/model_generated.cif"}


def test_a_custom_fixed_residue_is_designed_with_its_definition_and_reported_under_its_code(tmp_path, dispatched):
    strategy = make_strategy(tmp_path, options={"peptideFixedModifications": FIXED, "peptideLengthMin": 14},
                             molecules=[CHA1])
    linear_archive(tmp_path / "rfd4_generation" / "gen_001" / "linear" / "generation.zip",
                   binders=[("GLY", "ALA", "XMSE", "ALA", "ALA", "ALA", "ALA", "ALA", "CHA1", "ALA", "ALA", "ALA",
                             "ALA", "CYS")])

    assert list(strategy.propose(1, [], 2)) == [
        Candidate("GAMAAAAALAAAAC", [{"position": 3, "ccd": "MSE", "baseResidue": "M"},
                                      {"position": 9, "ccd": "CHA1", "baseResidue": "L"}], [14], "rfd4")]
    payload = json.loads(json.dumps(dispatched[0][1]["predict_args"]))
    assert (payload["rfd4_fixed_residues"], payload["rfd4_fixed_length"]) == ({"3": "MSE", "9": "CHA1"}, 14)
    assert payload["rfd4_residue_definitions"]["CHA1"] == CHA1
    assert payload["rfd4_residue_definitions"]["MSE"]["base_residue"] == "M"


def test_bicyclic_candidates_carry_modifications_and_anchors(tmp_path, dispatched, monkeypatch):
    job = {"dir": tmp_path / "bicyc_none_L12", "archive": tmp_path / "bicyc_none_L12" / "generation.zip",
           "spec": "spec: 1", "template_inputs": TARGET, "num_designs": 2}
    write_archive(job["archive"], {"design_0/model_generated.cif": generated_cif()})
    monkeypatch.setattr(rfd4_strategy, "generation_jobs", lambda **kwargs: [job])
    strategy = make_strategy(tmp_path, design_mode="bicyclic")
    assert list(strategy.propose(1, [], 2)) == [
        Candidate("CALCGC", [{"position": 3, "ccd": "NLE", "baseResidue": "L"}], [1, 4, 6], "rfd4")]
    assert dispatched[0][1]["predict_args"]["rfd4_spec"] == "spec: 1"
    assert set(strategy.artifacts()) == {"rfd4_generated/bicyc_none_L12/model_generated.cif"}


def test_a_generated_bicyclic_peptide_keeps_its_real_anchors_through_the_loop():
    from backend.runtime.peptide_design_backend import _cysteine_anchors
    from backend.runtime.design_strategy import DesignStrategy

    assert DesignStrategy.anchor_base == 0
    assert Rfd4Strategy.anchor_base == 1
    assert _cysteine_anchors("CAARFKVWWCEFFGLC", [1, 10, 16], Rfd4Strategy.anchor_base) == [0, 9, 15]
    assert _cysteine_anchors("CALCGC", [1, 4, 6], Rfd4Strategy.anchor_base) == [0, 3, 5]
    assert _cysteine_anchors("CAARFKVWWCEFFGLC", [0, 9, 15], DesignStrategy.anchor_base) == [0, 9, 15]
    assert _cysteine_anchors("AAAA", [], Rfd4Strategy.anchor_base) == []


@pytest.mark.parametrize("sequence, positions, base, message", [
    ("CAARFKVWWCEFFGLC", [1, 10, 16], 0, "[1, 10, 16]"),
    ("AAA", [1], 1, "[1]"),
    ("CAA", [4], 1, "[4]"),
])
def test_anchors_that_hold_no_cysteine_are_named_at_the_loop_entry(sequence, positions, base, message):
    from backend.runtime.peptide_design_backend import _cysteine_anchors

    with pytest.raises(ValueError, match="do not hold a cysteine"):
        _cysteine_anchors(sequence, positions, base)


def test_rfd4_strategy_does_not_rank_or_learn(tmp_path):
    strategy = make_strategy(tmp_path)
    assert strategy.prior_score("AAAA") is None
    assert strategy.learn([{"sequence": "AAAA"}], [{"sequence": "AAAA"}]) is None


def test_linear_generation_job(tmp_path):
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="linear", options={}, target_sequence="T" * 20,
        pocket_author_contacts=[], template_inputs=TARGET, spec="spec: 1", generation=1, num_designs=4)
    assert jobs == [{
        "dir": tmp_path / "rfd4_generation" / "gen_001" / "linear",
        "archive": tmp_path / "rfd4_generation" / "gen_001" / "linear" / "generation.zip",
        "spec": "spec: 1", "template_inputs": TARGET, "num_designs": 4,
        "fixed_residues": None, "fixed_length": None, "residue_definitions": None,
        "residues": None, "seed_pocket": None}]


@pytest.mark.parametrize("options, message", [
    ({}, "需要种子序列"),
    ({"peptideSequenceMask": "AARFC"}, "不含 C"),
    ({"peptideSequenceMask": "AARFKVWW"}, "peptideLengthMin/Max"),
    ({"peptideSequenceMask": "AARFKVWW", "peptideLengthMin": 10, "peptideLengthMax": 16},
     "种子 AARFKVWW"),
])
def test_bicyclic_generation_rejects_invalid_options(tmp_path, options, message):
    with pytest.raises(ValueError, match=message):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="bicyclic", options=options, target_sequence="T" * 20,
            pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2)


def test_bicyclic_generation_requires_structure_and_pocket(tmp_path):
    options = {"peptideSequenceMask": "AARFKVWW", "peptideLengthMin": 16, "peptideLengthMax": 16}
    with pytest.raises(ValueError, match="带坐标靶标结构"):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="bicyclic", options=options, target_sequence="T" * 20,
            pocket_author_contacts=[], template_inputs=None, spec=None, generation=1, num_designs=2)
    with pytest.raises(ValueError, match="口袋定位"):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="bicyclic", options=options, target_sequence="T" * 20,
            pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2)


def test_candidate_worker_runs_rfd4_generation_with_the_requested_budget(tmp_path, monkeypatch):
    calls = []
    candidate_dir = tmp_path / "cand"
    archive = candidate_dir / "generation.zip"
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")

    def run_rfd4_backend(**kwargs):
        calls.append(kwargs)
        archive.write_bytes(b"PK")

    monkeypatch.setattr(run_single_prediction, "run_rfd4_backend", run_rfd4_backend)
    monkeypatch.setattr("gpu_manager.acquire_gpu", lambda **kwargs: 2)
    monkeypatch.setattr("gpu_manager.release_gpu", lambda **kwargs: None)
    payload = json.loads(json.dumps({
        "__peptide_candidate_worker__": True,
        "temp_dir": str(candidate_dir),
        "yaml_content": "version: 1\nsequences: []\n",
        "output_archive_path": str(archive),
        "predict_args": {"rfd4_spec": "spec: 1", "rfd4_num_designs": 3, "template_inputs": TARGET,
                         "rfd4_fixed_residues": {7: "NLE"}, "rfd4_fixed_length": 12,
                         "rfd4_residue_definitions": {"NLE": {"ccd": "NLE", "smiles": "N[C@@H](CCCC)C(=O)O",
                                                              "base_residue": "L", "kind": "residue"}},
                         "rfd4_seed_pocket": [4.0, 5.0, 6.0]},
        "model_name": None,
        "backend": "rfd4",
        "__peptide_worker_acquire_gpu__": True,
        "__peptide_worker_task_id__": "cand-1",
    }))
    args_path = tmp_path / "args.json"
    args_path.write_text(json.dumps(payload))
    monkeypatch.setattr(sys, "argv", ["run_single_prediction", str(args_path)])
    run_single_prediction.main()
    assert len(calls) == 1
    generation = calls[0]
    assert (generation["num_designs"], generation["rfd4_spec"]) == (3, "spec: 1")
    assert (generation["fixed_residues"], generation["fixed_length"]) == ({"7": "NLE"}, 12)
    assert generation["residue_definitions"]["NLE"]["smiles"] == "N[C@@H](CCCC)C(=O)O"
    assert generation["seed_pocket"] == [4.0, 5.0, 6.0]
    assert generation["template_inputs"] == TARGET
    assert generation["task_id"] == "cand-1"


def test_bicyclic_candidate_without_three_anchors_is_skipped(tmp_path, dispatched, monkeypatch, capsys):
    job = {"dir": tmp_path / "bicyc_none_L12", "archive": tmp_path / "bicyc_none_L12" / "generation.zip",
           "spec": None, "template_inputs": TARGET, "num_designs": 2}
    write_archive(job["archive"], {
        "design_0/model_generated.cif": generated_cif(("CYS", "ALA", "NLE", "CYS")),
        "design_1/model_generated.cif": generated_cif(),
    })
    monkeypatch.setattr(rfd4_strategy, "generation_jobs", lambda **kwargs: [job])
    strategy = make_strategy(tmp_path, design_mode="bicyclic")
    assert [c.sequence for c in strategy.propose(1, [], 2)] == ["CALCGC"]
    assert "恰好 3 个 Cys 锚点" in capsys.readouterr().err


@pytest.fixture
def docker_commands(monkeypatch):
    commands = []
    monkeypatch.setattr("backend.worker.docker_cmd.ensure_image", lambda image: None)
    monkeypatch.setattr(rfd4_strategy, "ensure_image", lambda image: None)
    monkeypatch.setattr(rfd4_strategy, "determine_docker_gpu_arg", lambda visible: "device=0")

    def fake_run(command, check=False):
        commands.append(command)
        out_dir = Path(command[command.index("--out-dir") + 1])
        (out_dir / "design_0").mkdir(parents=True)
        (out_dir / "inference_metrics").mkdir()
        (out_dir / "design_0" / "model_generated.cif").write_text(generated_cif())
        (out_dir / "inference_metrics" / "per_example_metrics.csv").write_text("example_id\n")
        (out_dir / "summary.json").write_text("{}")
        (out_dir / "rfd4_spec_resolved.yaml").write_text("input: target.cif\n")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(rfd4_strategy.subprocess, "run", fake_run)
    return commands


def run_generation(tmp_path):
    task_dir = tmp_path / "task"
    task_dir.mkdir()
    archive = tmp_path / "generation.zip"
    target = [{"file_name": "target.pdb", "format": "pdb",
               "content_base64": base64.b64encode(_TARGET_PDB.encode()).decode()}]
    rfd4_strategy.run_rfd4_backend(
        temp_dir=str(task_dir),
        yaml_content="version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: AAA\n",
        output_archive_path=str(archive), template_inputs=target, task_id="task-1", num_designs=1)
    return task_dir, archive


def values_after(command, flag):
    return [command[index + 1] for index, part in enumerate(command) if part == flag]


def test_generation_output_stays_in_the_task_workspace(tmp_path, docker_commands):
    task_dir, archive = run_generation(tmp_path)

    command = docker_commands[0]
    assert command[command.index("--out-dir") + 1] == str(task_dir / "rfd4_output")
    assert f"{task_dir}:{task_dir}" in command
    assert all("/runs" not in part for part in command)
    with zipfile.ZipFile(archive) as zipped:
        assert zipped.namelist() == [
            "design_0/model_generated.cif", "inference_metrics/per_example_metrics.csv",
            "rfd4_spec_resolved.yaml", "summary.json"]
    assert not archive.with_name(archive.name + ".staging").exists()


def test_generation_container_runs_offline_from_the_local_weight_cache(tmp_path, monkeypatch, docker_commands):
    data_dir = tmp_path / "engine"
    monkeypatch.setattr(rfd4_strategy, "RFD4_DATA_DIR", str(data_dir))
    monkeypatch.setattr(rfd4_strategy, "RFD4_HF_ENDPOINT", "")
    monkeypatch.setattr(rfd4_strategy, "RFD4_DOCKER_NETWORK", "none")

    run_generation(tmp_path)

    command = docker_commands[0]
    assert values_after(command, "--volume") == [f"{data_dir}/hf_cache:/workspace/hf_cache"]
    assert values_after(command, "--env") == [
        "HF_HOME=/workspace/hf_cache", "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1"]
    assert values_after(command, "--network") == ["none"]


@pytest.mark.parametrize("network", ["", "bridge"])
def test_generation_container_reaches_a_mirror_only_to_warm_the_cache(
        tmp_path, monkeypatch, docker_commands, network):
    monkeypatch.setattr(rfd4_strategy, "RFD4_HF_ENDPOINT", "https://hf-mirror.com")
    monkeypatch.setattr(rfd4_strategy, "RFD4_DOCKER_NETWORK", network)

    run_generation(tmp_path)

    command = docker_commands[0]
    assert values_after(command, "--env") == [
        "HF_HOME=/workspace/hf_cache", "HF_ENDPOINT=https://hf-mirror.com"]
    assert values_after(command, "--network") == ([network] if network else [])


NORLEUCINE = [{"position": 7, "ccd": "NLE"}]


def test_a_linear_design_with_fixed_residues_passes_them_to_generation(tmp_path):
    options = {"peptideFixedModifications": NORLEUCINE, "peptideLengthMin": 12, "peptideLengthMax": 12}
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="linear", options=options, target_sequence="T" * 20,
        pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2)
    assert (jobs[0]["fixed_residues"], jobs[0]["fixed_length"]) == ({7: "NLE"}, 12)


def test_a_cyclic_design_reads_the_same_fixed_residues(tmp_path):
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="cyclic",
        options={"peptideFixedModifications": NORLEUCINE, "peptideLengthMin": 12, "peptideLengthMax": 20},
        target_sequence="T" * 20, pocket_author_contacts=[], template_inputs=TARGET, spec=None,
        generation=1, num_designs=2)
    assert jobs[0]["fixed_residues"] == {7: "NLE"}


@pytest.mark.parametrize("options, message", [
    ({"peptideFixedModifications": NORLEUCINE, "peptideLengthMin": 8, "peptideLengthMax": 12}, "12-22"),
    ({"peptideFixedModifications": NORLEUCINE, "peptideLengthMin": 30, "peptideLengthMax": 30}, "12-22"),
    ({"peptideFixedModifications": [{"position": 15, "ccd": "NLE"}],
      "peptideLengthMin": 12, "peptideLengthMax": 12}, "position 15"),
    ({"peptideFixedModifications": [{"position": 15, "ccd": "NLE"}]}, "position 15"),
])
def test_fixed_residues_need_a_length_the_engine_can_generate(tmp_path, options, message):
    with pytest.raises(ValueError, match=message):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="linear", options=options, target_sequence="T" * 20,
            pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2)


def test_fixed_residues_without_a_requested_length_take_the_shortest_peptide(tmp_path):
    options = {"peptideFixedModifications": [{"position": 12, "ccd": "NLE"}]}
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="linear", options=options, target_sequence="T" * 20,
        pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2)
    assert (jobs[0]["fixed_residues"], jobs[0]["fixed_length"]) == ({12: "NLE"}, 12)


def test_any_residue_the_platform_defines_is_a_fixed_residue(tmp_path):
    options = {"peptideFixedModifications": FIXED, "peptideLengthMin": 14, "peptideLengthMax": 14}
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="cyclic", options=options, target_sequence="T" * 20,
        pocket_author_contacts=[], template_inputs=TARGET, spec=None, generation=1, num_designs=2,
        molecules=[CHA1])
    job = jobs[0]
    assert (job["fixed_residues"], job["fixed_length"]) == ({3: "MSE", 9: "CHA1"}, 14)
    assert job["residue_definitions"]["MSE"] == {
        "ccd": "MSE", "smiles": "N[C@@H](CC[Se]C)C(=O)O", "base_residue": "M",
        "label": "selenomethionine", "kind": "residue"}
    assert job["residue_definitions"]["CHA1"] == CHA1
    assert job["residues"] == {"XMSE": ("MSE", "M"), "CHA1": ("CHA1", "L")}
    assert job["seed_pocket"] is None


def test_fixed_residues_are_seeded_at_the_pocket_the_request_names(tmp_path):
    target = [{"file_name": "target.pdb", "format": "pdb",
               "content_base64": base64.b64encode(_TARGET_PDB.encode()).decode()}]
    jobs = rfd4_strategy.generation_jobs(
        temp_dir=str(tmp_path), design_mode="linear", options={"peptideFixedModifications": NORLEUCINE},
        target_sequence="T" * 20, pocket_author_contacts=[("A", 1)], template_inputs=target, spec=None,
        generation=1, num_designs=2)
    assert len(jobs[0]["seed_pocket"]) == 3


def test_a_fixed_residue_without_a_definition_is_refused_before_generation(tmp_path):
    with pytest.raises(ValueError, match=r"\['ZZZZ'\].*not a platform preset"):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="linear",
            options={"peptideFixedModifications": [{"position": 7, "ccd": "MSE"}, {"position": 3, "ccd": "ZZZZ"}],
                     "peptideLengthMin": 12},
            target_sequence="T" * 20, pocket_author_contacts=[], template_inputs=TARGET, spec=None,
            generation=1, num_designs=2)


def test_definitions_come_from_the_request_first_and_then_from_the_presets():
    override = {"ccd": "MSE", "smiles": "N[C@@H](CC[Se]C)C(=O)O", "kind": "residue"}
    assert rfd4_strategy.residue_definitions(["mse", "NLE"], None) == {
        "MSE": {"ccd": "MSE", "smiles": "N[C@@H](CC[Se]C)C(=O)O", "base_residue": "M",
                "label": "selenomethionine", "kind": "residue"},
        "NLE": {"ccd": "NLE", "smiles": "N[C@@H](CCCC)C(=O)O", "base_residue": "L", "label": "norleucine",
                "kind": "residue"}}
    assert rfd4_strategy.residue_definitions(["MSE"], [override]) == {"MSE": override}
    with pytest.raises(ValueError, match=r"not ligands: \['LIG'\]"):
        rfd4_strategy.residue_definitions(["LIG"], [{"ccd": "LIG", "smiles": "C", "kind": "ligand"}])


def test_request_error_names_what_a_design_cannot_place():
    assert rfd4_strategy.request_error("linear", {"peptideFixedModifications": NORLEUCINE}, None) is None
    assert "12-22" in rfd4_strategy.request_error(
        "linear", {"peptideFixedModifications": NORLEUCINE, "peptideLengthMin": 8}, None)
    assert "position 15" in rfd4_strategy.request_error(
        "linear", {"peptideFixedModifications": [{"position": 15, "ccd": "NLE"}]}, None)


def test_a_bicyclic_fixed_residue_is_placed_before_any_skeleton_is_built(tmp_path):
    options = {"peptideSequenceMask": "AARFKVWW", "peptideLengthMin": 15, "peptideLengthMax": 16,
               "peptideFixedModifications": [{"position": 10, "ccd": "MSE"}]}
    assert "Cys anchor" in rfd4_strategy.request_error("bicyclic", options, [])
    with pytest.raises(ValueError, match="Cys anchor"):
        rfd4_strategy.generation_jobs(
            temp_dir=str(tmp_path), design_mode="bicyclic", options=options, target_sequence="T" * 20,
            pocket_author_contacts=[("A", 41)], template_inputs=TARGET, spec=None, generation=1, num_designs=2)


def test_fixed_residues_ignore_incomplete_entries():
    assert rfd4_strategy.fixed_residues({"peptideFixedModifications": [
        {"position": 3, "ccd": " nle "}, {"position": 0, "ccd": "NLE"}, {"position": "4", "ccd": "NLE"},
        {"ccd": "NLE"}, "junk",
    ]}) == {3: "NLE"}


def test_a_generated_binder_reports_its_non_standard_residues():
    sequence, modifications, cys = rfd4_adapter.binder_from_cif_text(generated_cif(("ALA", "NLE", "MSE", "PTR", "CYS")))
    assert sequence == "ALMYC"
    assert modifications == [
        {"position": 2, "ccd": "NLE", "baseResidue": "L"},
        {"position": 3, "ccd": "MSE", "baseResidue": "M"},
        {"position": 4, "ccd": "PTR", "baseResidue": "Y"},
    ]
    assert cys == [5]


def test_every_platform_preset_can_be_fixed():
    from backend.runtime.peptide_design_backend import PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES

    definitions = rfd4_strategy.residue_definitions(PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES, [])
    assert set(definitions) == set(PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES)
    assert all(molecule["smiles"] for molecule in definitions.values())


@pytest.mark.parametrize("mapping, expected", [
    ({"7": "nle", "12": "PTR"}, {7: "NLE", 12: "PTR"}),
    ({7: "NLE"}, {7: "NLE"}),
    (None, {}), ({}, {}),
])
def test_fixed_residue_positions_survive_the_task_payload(mapping, expected):
    assert rfd4_strategy.integer_keys(json.loads(json.dumps(mapping))) == expected


def test_a_fixed_residue_position_that_is_not_a_number_is_refused():
    with pytest.raises(ValueError, match="must be integers"):
        rfd4_strategy.integer_keys({"first": "NLE"})
