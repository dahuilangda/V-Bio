"""CPU tests for the scaffold prediction of the platform peptide route."""

from __future__ import annotations

import json
import os
import sys
from argparse import Namespace
from pathlib import Path

import gemmi
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import core.peptide_engine as engine
import core.scaffold as scaffold
from core.scaffold import best_structure, predict_scaffold, stage_prediction

_ATOMS = (("N", 0.0), ("CA", 1.458), ("C", 2.516), ("O", 3.640))


def _chain(chain_id: str, residues: int, x0: float) -> gemmi.Chain:
    chain = gemmi.Chain(chain_id)
    for index in range(residues):
        residue = gemmi.Residue()
        residue.name = "ALA"
        residue.seqid.num = index + 1
        for name, x in _ATOMS:
            atom = gemmi.Atom()
            atom.name, atom.element = name, gemmi.Element(name[0])
            atom.pos = gemmi.Position(x0 + x + index * 3.8, 0.0, 0.0)
            residue.add_atom(atom)
        chain.add_residue(residue)
    return chain


def _write_predictions(predictions: Path, samples: dict[int, list[tuple[str, int, float]]]) -> None:
    predictions.mkdir(parents=True)
    for sample, chains in samples.items():
        structure = gemmi.Structure()
        structure.add_model(gemmi.Model("1"))
        for chain_id, residues, x0 in chains:
            structure[0].add_chain(_chain(chain_id, residues, x0))
        structure.setup_entities()
        structure.make_mmcif_document().write_file(str(predictions / f"job_sample_{sample}.cif"))
        (predictions / f"job_summary_confidence_sample_{sample}.json").write_text("{}")


def _summary(predictions: Path, sample: int) -> dict:
    return {"best": {"sample": sample, "file": str(predictions / f"job_summary_confidence_sample_{sample}.json")}}


def test_best_structure_is_the_ranked_sample_that_exists(tmp_path):
    predictions = tmp_path / "predictions"
    _write_predictions(predictions, {0: [("A", 2, 0.0)], 1: [("A", 2, 0.0)]})

    assert best_structure(_summary(predictions, 1)) == predictions / "job_sample_1.cif"
    assert best_structure(_summary(predictions, 3)) is None
    assert best_structure({"best": None}) is None


def test_staged_complex_takes_the_entity_chain_names(tmp_path):
    predictions = tmp_path / "predictions"
    _write_predictions(predictions, {0: [("A", 2, 0.0), ("B", 1, 40.0)]})

    staged = stage_prediction(predictions / "job_sample_0.cif", ["X", "Y"], tmp_path / "scaffold.pdb")

    staged_structure = gemmi.read_structure(str(staged))
    assert [chain.name for chain in staged_structure[0]] == ["X", "Y"]
    assert [[residue.name for residue in chain] for chain in staged_structure[0]] == [["ALA", "ALA"], ["ALA"]]
    assert [chain[0]["CA"][0].pos.x for chain in staged_structure[0]] == [1.458, 41.458]


def test_staged_complex_keeps_polymer_residues_of_short_peptides_and_drops_the_rest(tmp_path):
    predictions = tmp_path / "predictions"
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    for chain_id, residues in (("A", 2), ("B", 1)):
        chain = _chain(chain_id, residues, 0.0 if chain_id == "A" else 40.0)
        water = gemmi.Residue()
        water.name, water.het_flag = "HOH", "H"
        atom = gemmi.Atom()
        atom.name, atom.element = "O", gemmi.Element("O")
        water.add_atom(atom)
        chain.add_residue(water)
        structure[0].add_chain(chain)
    structure.setup_entities()
    predictions.mkdir()
    structure.make_mmcif_document().write_file(str(predictions / "job_sample_0.cif"))

    staged = stage_prediction(predictions / "job_sample_0.cif", ["X", "Y"], tmp_path / "scaffold.pdb")

    kept = gemmi.read_structure(str(staged))
    assert [[residue.name for residue in chain] for chain in kept[0]] == [["ALA", "ALA"], ["ALA"]]
    assert [chain.name for chain in kept[0]] == ["X", "Y"]


def test_staged_complex_keeps_custom_ccd_residues_with_backbone_and_drops_ions(tmp_path):
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    pep = gemmi.Chain("A")
    custom = gemmi.Residue()
    custom.name, custom.het_flag, custom.seqid.num = "U1OQT", "H", 1
    for name, x in _ATOMS:
        atom = gemmi.Atom()
        atom.name, atom.element = name, gemmi.Element(name[0])
        atom.pos = gemmi.Position(x, 0.0, 0.0)
        custom.add_atom(atom)
    pep.add_residue(custom)
    ion = gemmi.Residue()
    ion.name, ion.het_flag, ion.seqid.num = "ZN", "H", 2
    zn = gemmi.Atom()
    zn.name, zn.element = "ZN", gemmi.Element("Zn")
    ion.add_atom(zn)
    pep.add_residue(ion)
    structure[0].add_chain(pep)
    structure[0].add_chain(_chain("B", 2, 40.0))
    structure.setup_entities()
    cif = tmp_path / "custom.cif"
    structure.make_mmcif_document().write_file(str(cif))

    staged = stage_prediction(cif, ["A", "B"], tmp_path / "scaffold.pdb")
    kept = gemmi.read_structure(str(staged))
    assert [len(chain) for chain in kept[0]] == [1, 2]
    assert [atom.name for atom in kept[0][0][0]] == ["N", "CA", "C", "O"]


def test_staged_complex_rejects_a_chain_count_mismatch(tmp_path):
    predictions = tmp_path / "predictions"
    _write_predictions(predictions, {0: [("A", 2, 0.0), ("B", 1, 40.0)]})

    with pytest.raises(RuntimeError, match="2 chains, the input json has 3 entities"):
        stage_prediction(predictions / "job_sample_0.cif", ["X", "Y", "Z"], tmp_path / "scaffold.pdb")


def test_predict_scaffold_runs_stock_protenix_on_the_full_schedule(tmp_path, monkeypatch):
    runs = []

    def run_protenix(**kwargs):
        runs.append(kwargs)
        _write_predictions(kwargs["output_dir"] / "job" / "seed_7" / "predictions",
                           {0: [("A", 2, 0.0), ("B", 1, 40.0)], 1: [("A", 2, 5.0), ("B", 1, 50.0)]})

    monkeypatch.setattr(scaffold, "run_protenix", run_protenix)
    monkeypatch.setattr(scaffold, "collect_results", lambda output_dir: {
        **_summary(output_dir / "job" / "seed_7" / "predictions", 1), "confidences": [{"sample": 0}, {"sample": 1}]})

    staged = predict_scaffold(tmp_path / "input.json", ["X", "Y"], tmp_path, model_name="protenix-v2",
                              checkpoint_dir=tmp_path, seed=7, low_vram=True)

    assert runs[0]["n_step"] == 200 and runs[0]["n_sample"] == 5 and runs[0]["sigma_max"] == 160.0
    assert runs[0]["guidance_enable"] is True and runs[0]["seeds"] == [7] and runs[0]["low_vram"] is True
    structure = gemmi.read_structure(str(staged))
    assert [chain.name for chain in structure[0]] == ["X", "Y"]
    assert [chain[0]["CA"][0].pos.x for chain in structure[0]] == [6.458, 51.458]
    summary = json.loads((tmp_path / "scaffold_summary.json").read_text())
    assert summary["best"]["sample"] == 1 and len(summary["confidences"]) == 2
    assert sorted(path.name for path in (tmp_path / "scaffold").rglob("*_sample_*.cif")) == [
        "job_sample_0.cif", "job_sample_1.cif"]


def test_predict_scaffold_fails_without_a_structure(tmp_path, monkeypatch):
    monkeypatch.setattr(scaffold, "run_protenix", lambda **kwargs: None)
    monkeypatch.setattr(scaffold, "collect_results", lambda output_dir: {"best": None})

    with pytest.raises(RuntimeError, match="produced no structure"):
        predict_scaffold(tmp_path / "input.json", ["X", "Y"], tmp_path, model_name="protenix-v2",
                         checkpoint_dir=tmp_path, seed=1, low_vram=False)


def _platform_args(tmp_path: Path) -> Namespace:
    job = tmp_path / "input.json"
    job.write_text(json.dumps([{"name": "job", "sequences": [
        {"proteinChain": {"sequence": "AAA", "count": 1}}, {"proteinChain": {"sequence": "LLLL", "count": 1}}]}]))
    return Namespace(input=None, input_json=str(job), entity_chains="A,B", peptide_chain="B", bond_pairs="",
                     blind_peptide=True, score_only=False, no_guidance=False, bond_upper=1.5, seed=1,
                     model_name="protenix-v2", checkpoint_dir="/workspace/model", low_vram=False)


def test_platform_route_predicts_the_complex_when_none_is_staged(tmp_path, monkeypatch):
    calls = {}

    def predict_scaffold_stub(input_json, entity_chain_names, work_dir, **kwargs):
        calls["scaffold"] = (entity_chain_names, kwargs["seed"])
        return work_dir / "scaffold.pdb"

    scaffold_path = tmp_path / "scaffold.pdb"
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    structure[0].add_chain(_chain("A", 2, 0.0))
    structure.write_pdb(str(scaffold_path))
    monkeypatch.setattr(engine, "predict_scaffold", predict_scaffold_stub)
    monkeypatch.setattr(engine, "center_complex_on_receptor", lambda path, *args: path)
    monkeypatch.setattr(engine, "write_engine_state", lambda **kwargs: {"entity_chain_names": kwargs["entity_chain_names"]})
    for key in ("PROTENIX_INIT_COORDS_PATH", "PROTENIX_PIN_MASK_PATH", "PROTENIX_SCORE_ONLY"):
        monkeypatch.setenv(key, "/stale")

    _input_json, state = engine.run_platform_engine(_platform_args(tmp_path), tmp_path)

    assert calls["scaffold"] == (["A", "B"], 1)
    assert state["entity_chain_names"] == ["A", "B"]
    assert not {"PROTENIX_INIT_COORDS_PATH", "PROTENIX_PIN_MASK_PATH", "PROTENIX_SCORE_ONLY"} & set(os.environ)


def test_platform_route_uses_a_staged_complex_without_predicting(tmp_path, monkeypatch):
    complex_path = tmp_path / "complex.pdb"
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    structure[0].add_chain(_chain("A", 2, 0.0))
    structure.write_pdb(str(complex_path))
    args = _platform_args(tmp_path)
    args.input = str(complex_path)
    monkeypatch.setattr(engine, "predict_scaffold",
                        lambda *args, **kwargs: pytest.fail("a staged complex must not trigger a scaffold prediction"))
    monkeypatch.setattr(engine, "center_complex_on_receptor", lambda path, *args: path)
    monkeypatch.setattr(engine, "write_engine_state", lambda **kwargs: {"complex_path": str(kwargs["complex_path"])})

    _input_json, state = engine.run_platform_engine(args, tmp_path)

    assert state["complex_path"] == str(complex_path)


def test_structure_lookup_numbers_only_polymer_residues(tmp_path):
    from core.alignment import _structure_atom_lookup

    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    chain = _chain("A", 2, 0.0)
    water = gemmi.Residue()
    water.name, water.het_flag = "HOH", "H"
    atom = gemmi.Atom()
    atom.name, atom.element, atom.pos = "O", gemmi.Element("O"), gemmi.Position(99.0, 0.0, 0.0)
    water.add_atom(atom)
    chain.add_residue(water)
    third = gemmi.Residue()
    third.name, third.seqid.num = "ALA", 4
    atom = gemmi.Atom()
    atom.name, atom.element, atom.pos = "CA", gemmi.Element("C"), gemmi.Position(30.0, 0.0, 0.0)
    third.add_atom(atom)
    chain.add_residue(third)
    structure[0].add_chain(chain)
    path = tmp_path / "receptor.pdb"
    structure.write_pdb(str(path))

    lookup = _structure_atom_lookup(path)

    assert {ordinal: lookup[("A", ordinal, "CA")][0] for ordinal in (1, 2, 3)} == {1: 1.458, 2: 5.258, 3: 30.0}
    assert ("A", 4, "O") not in lookup
