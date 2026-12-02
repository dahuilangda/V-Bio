from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml
from rdkit import Chem

from backend.runtime import (
    ccd,
    constraints_pipeline,
    custom_ccd_builder,
    protenix_adapter,
)
from backend.runtime.backends import esmfold2 as esmfold2_backend


def test_strip_leaving_atoms_removes_leaving_group_and_its_hydrogens_cleanly():
    mol = Chem.AddHs(Chem.MolFromSmiles("NCC(=O)O"))
    carboxyl_oh = [
        a.GetIdx()
        for a in mol.GetAtoms()
        if a.GetAtomicNum() == 8 and any(n.GetAtomicNum() == 1 for n in a.GetNeighbors())
    ]
    assert len(carboxyl_oh) == 1
    mol.GetAtomWithIdx(carboxyl_oh[0]).SetBoolProp("leaving_atom", True)

    stripped = custom_ccd_builder.strip_leaving_atoms(mol)
    assert stripped.GetNumAtoms() == mol.GetNumAtoms() - 2


def test_protenix_adapter_rejects_zero_max_distance_and_null_ccd_falls_through():
    doc_zero = (
        "sequences:\n"
        "  - protein: {id: A, sequence: ACDEFGHIK, msa: empty}\n"
        "  - protein: {id: B, sequence: ACDE, msa: empty}\n"
        "constraints:\n"
        "  - pocket: {binder: B, contacts: [[A, 1]], max_distance: 0}\n"
    )
    with pytest.raises(ValueError, match="max_distance"):
        protenix_adapter.parse_yaml_for_protenix(doc_zero)

    doc_null_ccd = (
        "sequences:\n"
        "  - protein: {id: A, sequence: ACDEFGHIK, msa: empty}\n"
        "  - ligand: {id: L, ccd: null, smiles: CCO}\n"
    )
    prep = protenix_adapter.parse_yaml_for_protenix(doc_null_ccd)
    lig_entry = prep.payload[0]["sequences"][1]["ligand"]["ligand"]
    assert lig_entry == "CCO"


def test_apply_custom_ccd_code_remap_handles_lists_and_prefix():
    src = yaml.safe_dump({
        "sequences": [
            {"ligand": {"id": "L", "ccd": ["CCD_MYX", "ATP"]}},
            {"protein": {"id": "A", "sequence": "AAA", "modifications": [{"position": 1, "ccd": "MYX"}]}},
        ]
    })
    out = yaml.safe_load(ccd.apply_custom_ccd_code_remap(src, {"MYX": "Z001"}))
    assert out["sequences"][0]["ligand"]["ccd"] == ["CCD_Z001", "ATP"]
    assert out["sequences"][1]["protein"]["modifications"][0]["ccd"] == "Z001"


def test_empty_ccd_catalog_returns_empty_frozenset_instead_of_runtime_error():
    cat = ccd.EmptyCcdCatalog("nesso")
    assert cat.codes() == frozenset()
    assert cat.missing(["ATP"]) == ["ATP"]


def test_constraints_pipeline_validates_both_bond_atoms():
    doc = (
        "sequences:\n"
        "  - protein: {id: A, sequence: ACDE, msa: empty}\n"
        "  - protein: {id: B, sequence: ACDE, msa: empty}\n"
        "constraints:\n"
        "  - bond: {atom1: [A, 99, SG], atom2: [B, 1, SG]}\n"
    )
    with pytest.raises(ValueError, match="A:99"):
        constraints_pipeline.sanitize_constraints_for_chain_lengths(doc)


def test_esmfold2_container_name_returns_none_without_name_flag():
    assert esmfold2_backend._container_name(["docker", "run", "--rm", "img"]) is None
    assert esmfold2_backend._container_name(["docker", "run", "--name", "c1", "img"]) == "c1"


def test_mol1_predict_homodimer_bonds_and_partial_templates(tmp_path):
    mol1_dir = Path(__file__).resolve().parents[2] / "capabilities" / "mol1"
    if str(mol1_dir) not in sys.path:
        sys.path.insert(0, str(mol1_dir))
    import mol1_predict

    yml = tmp_path / "in.yaml"
    yml.write_text(
        "sequences:\n"
        "  - protein: {id: [A, B], sequence: ACDE}\n"
        "  - protein: {id: C, sequence: FGHI}\n"
        "constraints:\n"
        "  - bond: {atom1: [A, 2, SG], atom2: [B, 2, SG]}\n",
        encoding="utf-8",
    )
    jobs = mol1_predict.yaml_to_mol_jobs(yml)
    bond = jobs[0]["covalent_bonds"][0]
    assert bond["copy1"] == 1 and bond["copy2"] == 2

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"target_chain_ids": ["A", "B"], "path": "t.cif"}]), encoding="utf-8")
    mol1_predict.attach_templates(jobs, manifest)
    assert "templatesPath" in jobs[0]["sequences"][0]["proteinChain"]
    assert "templatesPath" not in jobs[0]["sequences"][1]["proteinChain"]
