"""PDB nomenclature of custom residues."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdkit import Chem

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.runtime.custom_ccd_builder import build_custom_ccd_mol, find_residue_backbone_topology  # noqa: E402
from backend.runtime.cyclic_peptide import STANDARD_RESIDUE_SMILES  # noqa: E402
from backend.runtime.pdb_atom_names import adopt_pdb_atom_names, atom_name_map, pdb_atom_names  # noqa: E402

DICTIONARY = {
    "A": "N CA C O CB OXT",
    "R": "N CA C O CB CG CD NE CZ NH1 NH2 OXT",
    "N": "N CA C O CB CG OD1 ND2 OXT",
    "D": "N CA C O CB CG OD1 OD2 OXT",
    "C": "N CA C O CB SG OXT",
    "Q": "N CA C O CB CG CD OE1 NE2 OXT",
    "E": "N CA C O CB CG CD OE1 OE2 OXT",
    "H": "N CA C O CB CG ND1 CD2 CE1 NE2 OXT",
    "I": "N CA C O CB CG1 CG2 CD1 OXT",
    "L": "N CA C O CB CG CD1 CD2 OXT",
    "K": "N CA C O CB CG CD CE NZ OXT",
    "M": "N CA C O CB CG SD CE OXT",
    "F": "N CA C O CB CG CD1 CD2 CE1 CE2 CZ OXT",
    "P": "N CA C O CB CG CD OXT",
    "S": "N CA C O CB OG OXT",
    "T": "N CA C O CB OG1 CG2 OXT",
    "W": "N CA C O CB CG CD1 CD2 NE1 CE2 CE3 CZ2 CZ3 CH2 OXT",
    "Y": "N CA C O CB CG CD1 CD2 CE1 CE2 CZ OH OXT",
    "V": "N CA C O CB CG1 CG2 OXT",
}


def named(smiles: str, base: str, amidated: bool = False):
    mol = Chem.MolFromSmiles(smiles)
    names = pdb_atom_names(mol, find_residue_backbone_topology(mol, amidated=amidated), base, amidated=amidated)
    return mol, names


def bonded(mol: Chem.Mol, names: dict, name: str) -> set[str]:
    atom = mol.GetAtomWithIdx(next(index for index, label in names.items() if label == name))
    return {names[neighbour.GetIdx()] for neighbour in atom.GetNeighbors()}


@pytest.mark.parametrize("letter", sorted(DICTIONARY))
def test_standard_residues_keep_the_dictionary_names(letter: str) -> None:
    _, names = named(STANDARD_RESIDUE_SMILES[letter], letter)
    assert sorted(names.values()) == sorted(DICTIONARY[letter].split())


def test_ring_naming_follows_the_dictionary_graph() -> None:
    trp, names = named(STANDARD_RESIDUE_SMILES["W"], "W")
    assert bonded(trp, names, "CG") == {"CB", "CD1", "CD2"}
    assert bonded(trp, names, "NE1") == {"CD1", "CE2"}
    his, names = named(STANDARD_RESIDUE_SMILES["H"], "H")
    assert bonded(his, names, "ND1") == {"CG", "CE1"}
    assert bonded(his, names, "NE2") == {"CD2", "CE1"}


def test_modified_residues_inherit_the_parent_and_name_the_rest_like_the_dictionary() -> None:
    ptyr, names = named("N[C@@H](Cc1ccc(OP(=O)(O)O)cc1)C(=O)O", "Y")
    assert sorted(names.values()) == sorted("N CA C O OXT CB CG CD1 CD2 CE1 CE2 CZ OH P O1P O2P O3P".split())
    assert bonded(ptyr, names, "OH") == {"CZ", "P"}
    assert bonded(ptyr, names, "P") == {"OH", "O1P", "O2P", "O3P"}
    _, names = named("N[C@@H](COP(=O)(O)O)C(=O)O", "S")
    assert sorted(names.values()) == sorted("N CA C O OXT CB OG P O1P O2P O3P".split())
    _, names = named("N[C@@H](CCCN=C(N)N)C(=O)N", "R", amidated=True)
    assert sorted(names.values()) == sorted("N CA C O NXT CB CG CD NE CZ NH1 NH2".split())


def test_chirality_of_the_input_does_not_change_the_names() -> None:
    _, left = named(STANDARD_RESIDUE_SMILES["F"], "F")
    _, right = named("N[C@H](Cc1ccccc1)C(=O)O", "F")
    assert sorted(left.values()) == sorted(right.values()) == sorted(DICTIONARY["F"].split())


def test_the_longest_branch_of_a_disubstituted_alpha_carbon_takes_the_first_number() -> None:
    arm, names = named("N[C@@](C)(CCC/C=C\\C)C(=O)O", "A")
    assert bonded(arm, names, "CB1") == {"CA", "CG"}
    assert bonded(arm, names, "CB2") == {"CA"}
    assert bonded(arm, names, "CH") == {"CZ"}


def test_branches_beyond_the_parent_follow_the_greek_progression() -> None:
    _, names = named("N[C@@H](CCCN)C(=O)O", "K")
    assert sorted(names.values()) == sorted("N CA C O OXT CB CG CD NE".split())
    methylated, names = named("N[C@@H](CCCCN(C)C)C(=O)O", "K")
    assert bonded(methylated, names, "NZ") == {"CE", "CH1", "CH2"}
    acetylated, names = named("CC(=O)N[C@@H](C)C(=O)O", "A")
    assert bonded(acetylated, names, "CBN") == {"N", "OGN", "CGN"}


@pytest.mark.parametrize("smiles", [
    "N[C@@H](CC(N)=O)C(=O)O", "CC(=O)N[C@@H](CC(=O)O)C(=O)O", "N[C@@H](Cc1ccc(OS(=O)(=O)O)cc1)C(=O)O",
    "N[C@@H](CS(=O)(=O)O)C(=O)O", "O=C(O)[C@@H]1C[C@H](O)CN1", "N[C@@H](Cc1ccc(Cl)cc1)C(=O)O", "N[C@@H](CCCCCCCCCC)C(=O)O",
])
def test_names_stay_unique_and_short(smiles: str) -> None:
    mol = Chem.MolFromSmiles(smiles)
    names = pdb_atom_names(mol, find_residue_backbone_topology(mol), "X").values()
    assert len(set(names)) == len(names)
    assert all(len(name) <= 4 for name in names)


def test_a_branch_longer_than_the_greek_alphabet_is_refused() -> None:
    mol = Chem.MolFromSmiles("N[C@@H](CCCCCCCCCCCCC)C(=O)O")
    with pytest.raises(ValueError, match="PDB nomenclature"):
        pdb_atom_names(mol, find_residue_backbone_topology(mol), "A")


def test_renaming_keeps_both_vocabularies_on_the_molecule() -> None:
    mol = build_custom_ccd_mol("N[C@@](C)(CCC/C=C\\C)C(=O)O", kind="residue", base_residue="A")
    assert mol.atom_map["C8"] == 8 and "CB1" not in mol.atom_map
    assert adopt_pdb_atom_names(mol) is mol
    names = atom_name_map(mol)
    assert names == {"N": "N", "CA": "CA", "C2": "CB2", "C3": "CB1", "C4": "CG", "C5": "CD", "C6": "CE",
                     "C7": "CZ", "C8": "CH", "C": "C", "O": "O", "OXT": "OXT"}
    assert set(mol.atom_map) == set(names.values())
    assert mol.GetAtomWithIdx(mol.atom_map["CH"]).GetProp("name") == "CH"
