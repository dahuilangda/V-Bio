"""CPU tests for the score-mode complex split."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import gemmi
import pytest
from rdkit import Chem

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import importlib.util

_spec = importlib.util.spec_from_file_location(
    "protenix2dock_cli", Path(__file__).resolve().parents[1] / "protenix2dock.py")
protenix2dock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(protenix2dock)


def _polymer(chain_id: str, residues: int) -> gemmi.Chain:
    chain = gemmi.Chain(chain_id)
    for index in range(residues):
        residue = gemmi.Residue()
        residue.name, residue.seqid.num = "ALA", index + 1
        for name, element, x in (("N", "N", 0.0), ("CA", "C", 1.5), ("C", "C", 2.5), ("O", "O", 3.6)):
            atom = gemmi.Atom()
            atom.name, atom.element = name, gemmi.Element(element)
            atom.pos = gemmi.Position(x + index * 3.8, 0.0, 0.0)
            residue.add_atom(atom)
        chain.add_residue(residue)
    return chain


def _hetero(chain_id: str, name: str, element: str) -> gemmi.Chain:
    chain = gemmi.Chain(chain_id)
    residue = gemmi.Residue()
    residue.name, residue.het_flag = name, "H"
    atom = gemmi.Atom()
    atom.name, atom.element = element, gemmi.Element(element)
    atom.pos = gemmi.Position(20.0, 20.0, 20.0)
    residue.add_atom(atom)
    chain.add_residue(residue)
    return chain


def _benzene() -> gemmi.Chain:
    chain = gemmi.Chain("B")
    residue = gemmi.Residue()
    residue.name, residue.het_flag = "BEN", "H"
    for k in range(6):
        atom = gemmi.Atom()
        atom.name, atom.element = f"C{k + 1}", gemmi.Element("C")
        atom.pos = gemmi.Position(20 + 1.39 * math.cos(k * math.pi / 3), 20 + 1.39 * math.sin(k * math.pi / 3), 20)
        residue.add_atom(atom)
    chain.add_residue(residue)
    return chain


def _write(structure: gemmi.Structure, tmp_path: Path) -> Path:
    path = tmp_path / "complex.pdb"
    structure.write_pdb(str(path))
    return path


@pytest.fixture(autouse=True)
def _skip_bond_order_restoration(monkeypatch):
    monkeypatch.setattr(protenix2dock, "_restore_ligand_bond_orders", lambda mol, ligand: None)


def test_water_and_ions_stay_out_of_both_sides(tmp_path):
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    structure[0].add_chain(_polymer("A", 5))
    structure[0].add_chain(_benzene())
    structure[0].add_chain(_hetero("C", "HOH", "O"))
    structure[0].add_chain(_hetero("D", "NA", "Na"))

    protein, ligand_sdf, mol = protenix2dock.split_complex_file(_write(structure, tmp_path), tmp_path)

    assert len(gemmi.read_structure(str(protein))[0][0]) == 5
    assert [residue.name for residue in gemmi.read_structure(str(tmp_path / "input_ligand.pdb"))[0][0]] == ["BEN"]
    assert mol.GetNumAtoms() == 6 and len(Chem.GetMolFrags(mol)) == 1


def test_a_complex_without_a_ligand_is_rejected(tmp_path):
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    structure[0].add_chain(_polymer("A", 5))
    structure[0].add_chain(_hetero("B", "HOH", "O"))
    structure[0].add_chain(_hetero("C", "NA", "Na"))

    with pytest.raises(ValueError, match="no parseable ligand chain"):
        protenix2dock.split_complex_file(_write(structure, tmp_path), tmp_path)
