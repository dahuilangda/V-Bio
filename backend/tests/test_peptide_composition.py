import json

import pytest
from rdkit import Chem

from backend.runtime.cyclic_peptide import build_cyclic_peptide
from backend.runtime.peptide_solubility import solubility

from backend.runtime.peptide_composition import peptide_composition


def test_cyclic_product_uses_exact_mass_and_closed_backbone():
    report = peptide_composition("AAAAAA", "cyclic", "", [], [], [])
    assert report.pop("balance") == {
        "index": 100, "polar_fraction": 0.5, "polar_atoms": 12, "other_carbons": 12, "peptide_carbonyls": 6, "non_donor_amide_n": 0}
    report.pop("solubility")
    assert report == {
        "version": 1, "aromatic_rings": 0, "clogp": -2.9718, "ring_count": 1, "heavy_atoms": 30,
        "tpsa": 174.6, "exact_mass": 426.222683, "polar_density": 40.964502}


@pytest.mark.parametrize("linker, mass, tpsa", [
    ("SEZ", 796.270638, 267.02), ("ZBR", 796.270638, 267.02), ("29N", 931.335029, 327.95),
])
def test_counts_linker_and_open_termini(linker, mass, tpsa):
    result = peptide_composition("CAACAAAC", "bicyclic", linker, [], [], [0, 3, 7])
    assert result["exact_mass"] == pytest.approx(mass)
    assert result["tpsa"] == pytest.approx(tpsa)
    assert result["polar_density"] == pytest.approx(100 * tpsa / mass)


def test_custom_residue_replaces_base_and_ambiguous_modifications_are_unscored():
    custom = [{"ccd": "XAA", "smiles": "N[C@@H](Cc1ccccc1)C(=O)O"}]
    mods = [{"position": 2, "ccd": "XAA"}]
    report = peptide_composition("AAAAAA", "cyclic", "", mods, custom, [])
    assert report and report == peptide_composition("AFAAAA", "cyclic", "", [], [], [])
    assert peptide_composition("AAAAAA", "cyclic", "", mods * 2, custom, []) is None
    assert peptide_composition("AAAAAA", "cyclic", "", mods, [], []) is None


def test_only_linked_cysteines_are_consumed():
    assert peptide_composition("CACCACAC", "bicyclic", "SEZ", [], [], [0, 3, 7])
    assert peptide_composition("CACCACAC", "bicyclic", "SEZ", [], [], []) is None
    assert peptide_composition("CAACAAAC", "bicyclic", "SEZ", [], [], [0, 1, 7]) is None


def test_no_estimate_for_incomplete_chemistry():
    assert peptide_composition("AAAAAA", "linear", "", [], [], []) is None
    assert peptide_composition("CAACAAAC", "bicyclic", "XXX", [], [], []) is None
    assert peptide_composition("AAAAAX", "cyclic", "", [], [], []) is None


def test_balance_counts_donor_loss():
    report = peptide_composition("AVLFIP", "cyclic", "", [], [], [])
    assert report["balance"]["non_donor_amide_n"] == 1
    assert report["balance"]["polar_atoms"] == 11
    assert report["balance"]["polar_fraction"] == pytest.approx(11 / 39)


def test_solubility_reference_and_measurement_are_distinct(tmp_path, monkeypatch):
    path = tmp_path / "reference.json"
    monkeypatch.setenv("VBIO_SOLUBILITY_REFERENCE", str(path))
    smiles, _ = build_cyclic_peptide({"sequence": "AVLFIP", "modifications": []}, [])
    mol = Chem.MolFromSmiles(smiles)
    assert solubility(mol, 35, True, True)["status"] == "unavailable"
    path.write_text("bad")
    assert solubility(mol, 35, True, True)["status"] == "unavailable"
    rows = [
        {"smiles": str(i), "document": i % 2 + 1, "motifs": 6, "index": 25 + i,
         "observations": [{"um": i + 1, "ph": 7.4, "assay": "a", "document": i % 2 + 1}]}
        for i in range(21)]
    rows[0]["smiles"] = Chem.MolToSmiles(mol)
    rows[0]["observations"].append({"um": 300, "ph": 6.8, "assay": "b", "document": 1})
    path.write_text(json.dumps({"source": "ChEMBL 37", "structures": rows}))
    measured = peptide_composition("AVLFIP", "cyclic", "", [], [], [])["solubility"]
    assert measured["status"] == "measured"
    assert len(measured["observations"]) == 2
    ref = solubility(mol, 35, True, False)
    assert ref["status"] == "reference"
    assert (ref["n"], ref["q25_um"], ref["median_um"], ref["q75_um"]) == (21, 6, 11, 16)
    assert solubility(mol, 90, True, False)["status"] == "out_of_scope"
    assert solubility(mol, 35, False, False)["status"] == "out_of_scope"
