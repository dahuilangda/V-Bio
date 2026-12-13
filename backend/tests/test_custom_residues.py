"""Delivery of custom residues to the structure backends."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from rdkit import Chem

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.runtime.backends import structure_backend  # noqa: E402
from backend.runtime.backends.boltz import boltz_cli_arguments  # noqa: E402
from backend.runtime.backends.request import PredictionRequest  # noqa: E402
from backend.runtime.backends.residues import ResidueNomenclature  # noqa: E402

ARM = {"ccd": "U214A148", "smiles": "N[C@@](C)(CCC/C=C\\C)C(=O)O", "base_residue": "A", "kind": "residue"}
PARTNER = {"ccd": "UBFC2A8A", "smiles": "N[C@@](C)(CC)C(=O)O", "base_residue": "A", "kind": "residue"}
LIGAND = {"ccd": "LIGX001", "smiles": "C[C@H](O)C(=O)O", "kind": "ligand"}

DOCUMENT = """version: 1
sequences:
- protein:
    id: A
    sequence: APARLLAQLVLSGNLIKEAVRRAHSR
    msa: empty
    modifications:
    - position: 3
      ccd: U214A148
    - position: 7
      ccd: UBFC2A8A
constraints:
- bond:
    atom1: [A, 3, C8]
    atom2: [A, 7, C4]
- bond:
    atom1: [A, 3, C8]
    atom2: [A, 2, CA]
"""

STRUCTURE = """data_model
loop_
_atom_site.id
_atom_site.label_atom_id
_atom_site.label_comp_id
_atom_site.Cartn_x
_atom_site.Cartn_y
_atom_site.Cartn_z
1 CB1 U214A 1.0 2.0 3.0
2 CB2 U214A 1.5 2.0 3.0
3 CB ALA 2.0 2.0 3.0
#
"""


def bonds_named(mol: Chem.Mol, first: str, second: str) -> Chem.Bond:
    names = {atom.GetProp("name"): atom.GetIdx() for atom in mol.GetAtoms()}
    return mol.GetBondBetweenAtoms(names[first], names[second])


def test_backends_keep_the_platform_names_unless_the_predictor_reads_pdb_nomenclature() -> None:
    assert structure_backend("protenix").residue_nomenclature is ResidueNomenclature.INDEXED
    assert structure_backend("boltz").residue_nomenclature is ResidueNomenclature.PDB
    residues = structure_backend("protenix").custom_residues([ARM])
    assert residues.mols["U214A148"].atom_map["C8"] == 8
    assert residues.input_document(DOCUMENT) == DOCUMENT


def test_boltz_components_follow_its_own_ccd_format() -> None:
    residues = structure_backend("boltz").custom_residues([ARM, LIGAND])
    for mol in residues.mols.values():
        assert all(atom.GetAtomicNum() > 1 for atom in mol.GetAtoms())
        assert all(atom.HasProp("_CIPRank") for atom in mol.GetAtoms())
        assert mol.GetNumConformers() == 1
    arm = residues.mols["U214A148"]
    assert sorted(arm.atom_map) == sorted("N CA CB1 CB2 CG CD CE CZ CH C O OXT".split())
    assert arm.GetAtomWithIdx(arm.atom_map["OXT"]).GetProp("leaving_atom") == "1"
    assert str(bonds_named(arm, "CE", "CZ").GetStereo()) == "STEREOZ"
    assert str(arm.GetAtomWithIdx(arm.atom_map["CA"]).GetChiralTag()) == "CHI_TETRAHEDRAL_CW"
    ligand = residues.mols["LIGX001"]
    assert sorted(atom.GetProp("name") for atom in ligand.GetAtoms()) == ["C1", "C2", "C3", "O1", "O2", "O3"]
    assert str(ligand.GetAtomWithIdx(1).GetChiralTag()) in ("CHI_TETRAHEDRAL_CW", "CHI_TETRAHEDRAL_CCW")


def test_boltz_input_names_only_the_atoms_of_custom_residues() -> None:
    document = yaml.safe_load(structure_backend("boltz").custom_residues([ARM, PARTNER]).input_document(DOCUMENT))
    bonds = [constraint["bond"] for constraint in document["constraints"]]
    assert [bond["atom1"] for bond in bonds] == [["A", 3, "CH"], ["A", 3, "CH"]]
    assert [bond["atom2"] for bond in bonds] == [["A", 7, "CG"], ["A", 2, "CA"]]
    assert document["sequences"] == yaml.safe_load(DOCUMENT)["sequences"]


def test_an_atom_missing_from_a_custom_residue_is_reported_with_its_position() -> None:
    residues = structure_backend("boltz").custom_residues([ARM])
    with pytest.raises(ValueError, match="A:3 has no atom C9"):
        residues.input_document(DOCUMENT.replace("C8", "C9"))


def test_boltz_structures_return_to_the_platform_names(tmp_path: Path) -> None:
    structure = tmp_path / "predictions" / "data" / "data_model_0.cif"
    structure.parent.mkdir(parents=True)
    structure.write_text(STRUCTURE)
    structure_backend("boltz").custom_residues([ARM]).restore_output_names(tmp_path)
    atoms = [line.split() for line in structure.read_text().splitlines() if line[0].isdigit()]
    assert [(atom[1], atom[2]) for atom in atoms] == [("C3", "U214A"), ("C2", "U214A"), ("CB", "ALA")]
    structure.write_text(STRUCTURE)
    structure_backend("protenix").custom_residues([ARM]).restore_output_names(tmp_path)
    assert structure.read_text() == STRUCTURE


def test_inference_potentials_run_for_modified_residues_on_boltz2() -> None:
    modified = PredictionRequest.from_yaml(DOCUMENT)
    plain = PredictionRequest.from_yaml("version: 1\nsequences:\n- protein:\n    id: A\n    sequence: AAA\n")
    boltz = structure_backend("boltz")
    assert boltz.residue_geometry_options(modified, {"model_name": "boltz2"}) == {"use_potentials": True}
    assert boltz.residue_geometry_options(modified, {"model_name": "boltz1"}) == {}
    assert boltz.residue_geometry_options(plain, {"model_name": "boltz2"}) == {}
    assert structure_backend("protenix").residue_geometry_options(modified, {}) == {}
    assert "--use_potentials" in boltz_cli_arguments({"use_potentials": True}, "boltz2", False, "data.yaml", "out")
    assert "--use_potentials" not in boltz_cli_arguments({"use_potentials": False}, "boltz2", False, "data.yaml", "out")
