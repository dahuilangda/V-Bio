import base64
import json
from pathlib import Path
from types import SimpleNamespace

import gemmi
import numpy as np
import pytest

from backend.core.errors import DpeptideStaleWorkerError
from backend.runtime import peptide_design_backend as design
from backend.runtime.peptide_docking import docking_mode
from backend.worker import protenix2dock_task as worker

FIXTURES = Path(__file__).resolve().parents[2] / "capabilities/peptide_lm/tests/fixtures"


def chain(name, index):
    structure = gemmi.read_structure(str(FIXTURES / f"3LNJ_{name}.pdb"))
    del structure[0][1 - index]
    return structure


def upload(structure):
    content = base64.b64encode(structure.make_pdb_string().encode()).decode()
    return {"format": "pdb", "content_base64": content}


def positions(chain):
    return np.array([atom.pos.tolist() for residue in chain for atom in residue if not atom.is_hydrogen()])


@pytest.mark.parametrize("mode", ["fixed", "fit"])
def test_staging_preserves_the_requested_frame(tmp_path, mode):
    original = chain("native", 0)
    reference = chain("native", 1)
    conformer = tmp_path / "conformer.pdb"
    chain("mirror", 1).write_pdb(str(conformer))
    args = {"template_inputs": [upload(original)], "peptide_structure_input": upload(reference)}
    mapping = {}
    _, target = design._dpeptide_prepare_d_target(
        args, {}, {"peptideDockingMode": mode}, "A", "protenix", tmp_path, 42, mapping)
    assert mapping[("A", 83)] == ("A", 83)
    anchor = design._dpeptide_prepare_reference_peptide(args, tmp_path, 11, mirror=mode == "fixed")
    staged = design._dpeptide_stage_conformer_in_pocket(
        target, conformer, tmp_path / "staged.pdb", [], 42,
        reference_peptide_path=anchor, docking=mode)
    result = gemmi.read_structure(str(staged))
    expected = "native" if mode == "fit" else "mirror"
    for i in (0, 1):
        np.testing.assert_allclose(positions(result[0][i]), positions(chain(expected, i)[0][0]), atol=0.002)


@pytest.mark.parametrize("mode", ["fixed", "fit"])
def test_dispatch_preserves_the_receptor_mode_and_pocket(monkeypatch, mode):
    options = {"peptideChirality": "d", "peptideDockingMode": mode}
    assert docking_mode(options, "protenix2dock", "esm3") == mode
    for backend, proposer, chirality in [("mol1", "esm3", "d"), ("protenix2dock", "rfd4", "d"),
                                        ("protenix2dock", "esm3", "l")]:
        if mode == "fixed":
            continue
        with pytest.raises(ValueError):
            docking_mode({**options, "peptideChirality": chirality}, backend, proposer)
    monkeypatch.setattr(design, "_dispatch_design_subtask", lambda task, kwargs, queue: kwargs["score_args"])
    args = design._dpeptide_dispatch_refine(
        FIXTURES / "3LNJ_native.pdb", 7, "protenix", blind=True, cyclic_headtail=True,
        docking=mode, pocket=[("A", 12), ("A", 19)])
    assert worker._validated_request(args) == (mode, 7)
    assert args["mode"] == mode
    assert args["peptide_pocket"] == "A:12,A:19"
    assert args["bond_pairs"] == "B:1:N,B:11:C"
    with pytest.raises(ValueError):
        worker._validated_request({**args, "mode": "dock"})


def test_docking_result_cannot_fall_back_to_a_fixed_worker(tmp_path, monkeypatch):
    root = tmp_path / "out"
    root.mkdir()
    (root / "confidence.json").write_text(json.dumps({"docked_mode": "fixed"}))
    storage = SimpleNamespace(scratch=SimpleNamespace(task_path=lambda *args: tmp_path))
    monkeypatch.setattr(design, "task_storage", lambda: storage)
    with pytest.raises(DpeptideStaleWorkerError):
        design._dpeptide_collect_refine(SimpleNamespace(id="sample"), tmp_path, tmp_path, docking="fit")


def test_strict_product_gate_rejects_one_inverted_residue(tmp_path):
    structure = gemmi.read_structure(str(FIXTURES / "3LNJ_native.pdb"))
    res = structure[0]["B"][0]
    ca, cb = res.find_atom("CA", "*"), res.find_atom("CB", "*")
    cb.pos = ca.pos + (ca.pos - cb.pos)
    product = tmp_path / "product.pdb"
    structure.write_pdb(str(product))
    with pytest.raises(RuntimeError, match="chirality"):
        design._assert_product_chirality(product)


@pytest.mark.parametrize("mode", ["fixed", "fit"])
def test_rejected_sample_is_never_selected(tmp_path, monkeypatch, mode):
    scratch = SimpleNamespace(task_dir=lambda *args, **kwargs: tmp_path / "contract")
    monkeypatch.setattr(worker, "task_storage", lambda: SimpleNamespace(scratch=scratch))
    result = tmp_path / "results"
    samples = result / "seed_42/predictions"
    samples.mkdir(parents=True)
    for sample, score in enumerate([0.99, 0.8]):
        (samples / f"pose_sample_{sample}.cif").write_text("data_pose")
        (samples / f"pose_summary_confidence_sample_{sample}.json").write_text(json.dumps({"iptm": score}))
    report = {"mode": mode, "confidences": [{"seed": "seed_42", "sample": 1}],
              "best": {"sample": 1, "interface_score": 0.77}}
    (result / "protenix2dock_summary.json").write_text(json.dumps(report))
    worker._write_dpeptide_contract("job", {"mode": mode}, str(result), "B")
    payload = json.loads((tmp_path / "contract/out/confidence.json").read_text())
    assert payload["iptm"] == 0.8
    assert payload["samples"] == ["d_space_staged_model_1.cif"]
    assert payload["interface"]["sample"] == 1


def test_prediction_entry_preserves_docking_backend(monkeypatch, tmp_path):
    from backend.runtime import run_single_prediction as entry

    path = tmp_path / "args.json"
    options = {"peptideChirality": "d", "peptideDockingMode": "fit"}
    path.write_text(json.dumps({
        "backend": "protenix2dock", "workflow": "peptide_design", "peptide_design_options": options,
        "output_archive_path": str(tmp_path / "out.zip"), "yaml_content": "sequences: []",
    }))
    calls = []
    monkeypatch.setattr(entry.sys, "argv", ["prediction", str(path)])
    def run(**kwargs):
        calls.append(kwargs)
        Path(kwargs["output_archive_path"]).touch()

    monkeypatch.setattr(entry, "run_peptide_design_backend", run)
    entry.main()
    assert calls[0]["backend"] == "protenix2dock"
    assert calls[0]["options"] == options


def test_pose_and_worker_use_the_same_declared_linker_sites(tmp_path, monkeypatch):
    receptor = tmp_path / "receptor.pdb"
    conformer = tmp_path / "binder.cif"
    chain("mirror", 0).write_pdb(str(receptor))
    binder = chain("mirror", 1)
    peptide = binder[0][0]
    positions = [0, 5, 10]
    for index in positions + [2]:
        residue = peptide[index]
        residue.name = "CYS"
        sulfur = gemmi.Atom()
        sulfur.name, sulfur.element = "SG", gemmi.Element("S")
        sulfur.pos = residue["CA"][0].pos + gemmi.Position(1., 0., 0.)
        residue.add_atom(sulfur)
    linker = gemmi.Chain("L")
    group = gemmi.Residue()
    group.name, group.seqid, group.het_flag = "SEZ", gemmi.SeqId("1"), "H"
    for name, index in zip(["CD", "C1", "C2"], reversed(positions)):
        atom = gemmi.Atom()
        atom.name, atom.element = name, gemmi.Element("C")
        atom.pos = peptide[index]["SG"][0].pos
        group.add_atom(atom)
    linker.add_residue(group)
    binder[0].add_chain(linker)
    binder.make_mmcif_document().write_file(str(conformer))
    relaxation = {}
    monkeypatch.setattr(design, "_relax_staged_bicyclic_strain", lambda path, **opts: relaxation.update(opts))
    staged = design._dpeptide_stage_conformer_in_pocket(
        receptor, conformer, tmp_path / "stage.pdb", [], 43, pose_matters=False, cys_positions=positions)
    assert relaxation["bond_specs"] == [(1, "CD"), (6, "C1"), (11, "C2")]
    monkeypatch.setattr(design, "_dispatch_design_subtask", lambda task, kwargs, queue: kwargs["score_args"])
    args = design._dispatch_candidate_docking(
        staged, 43, {"sequence": "CWCLTCAGLLC", "cys_positions": positions},
        design_mode="bicyclic", docking="fixed", blind=False, receptor_only=False,
        pocket=[("A", 10)], linker_ccd="SEZ", ccd_resolution=None, msa={})
    assert args["bond_pairs"] == "B:1:SG,L:1:CD;B:6:SG,L:1:C1;B:11:SG,L:1:C2"
    assert not args["blind_peptide"] and args["peptide_pocket"] == "A:10"
