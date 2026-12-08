"""mol1_predict 的单元测试：输入转换、键校验、平台输入挂载与汇总。

不依赖 GPU 与 Mol-1 包（仅 yaml/json）；引擎的 Mol-1 调用路径由
README 里的冒烟脚本覆盖。
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mol1_predict import (  # noqa: E402
    _to_mol_bonds,
    _to_mol_modifications,
    _to_mol_sequences,
    attach_msa,
    attach_templates,
    collect_summaries,
    yaml_to_mol_jobs,
)


# ------------------------------------------------------------ yaml 转换

def test_cyclic_yaml_adds_headtail_bond(tmp_path):
    yaml_text = """
name: t
sequences:
  - protein:
      id: A
      sequence: IVGGWECEK
  - protein:
      id: B
      sequence: ACDEFGHIKL
      cyclic: true
constraints:
  - bond:
      atom1: [B, 2, N]
      atom2: [A, 189, OD1]
"""
    p = tmp_path / "t.yaml"
    p.write_text(yaml_text)
    job = yaml_to_mol_jobs(p)[0]
    bonds = job["covalent_bonds"]
    # 环肽头尾键：entity 2, pos 1 N <-> pos 10 C
    assert {"entity1": "2", "copy1": 1, "position1": "1", "atom1": "N",
            "entity2": "2", "copy2": 1, "position2": "10", "atom2": "C"} in bonds
    # 跨链键 entity 换算
    assert {"entity1": "2", "copy1": 1, "position1": "2", "atom1": "N",
            "entity2": "1", "copy2": 1, "position2": "189", "atom2": "OD1"} in bonds


def test_cyclic_chain_needs_an_explicit_id(tmp_path):
    yaml_text = """
name: t
sequences:
  - protein:
      sequence: ACDEFGHIKL
      cyclic: true
"""
    p = tmp_path / "t.yaml"
    p.write_text(yaml_text)
    with pytest.raises(ValueError, match="chain id"):
        yaml_to_mol_jobs(p)


def test_modifications_get_ccd_prefix(tmp_path):
    yaml_text = """
name: t
sequences:
  - protein:
      id: B
      sequence: ACDEFGHIKL
      cyclic: true
      modifications:
        - ccd: PCA
          position: 1
"""
    p = tmp_path / "t.yaml"
    p.write_text(yaml_text)
    job = yaml_to_mol_jobs(p)[0]
    assert job["sequences"][0]["proteinChain"]["modifications"] == [
        {"ptmType": "CCD_PCA", "ptmPosition": 1}]


def test_ligand_and_ion_mapping():
    seqs = _to_mol_sequences([
        {"ligand": {"id": "L", "ccd": "ATP"}},
        {"ligand": {"id": "S", "smiles": "CCO"}},
        {"ion": {"id": "I", "ccd": "MG"}},
    ])
    assert seqs[0]["ligand"]["ligand"] == "CCD_ATP"
    assert seqs[1]["ligand"]["ligand"] == "CCO"
    assert seqs[2]["ion"]["ion"] == "MG"


# ------------------------------------------------------------ 键与修饰校验

def test_bicyclic_bond_payload_passthrough():
    bonds = _to_mol_bonds([
        {"entity1": 2, "copy1": 1, "position1": 1, "atom1": "SG",
         "entity2": 3, "copy2": 1, "position2": 1, "atom2": "CD"}])
    assert bonds[0]["atom1"] == "SG" and bonds[0]["entity2"] == "3"


def test_bond_missing_required_key_raises():
    with pytest.raises(ValueError, match="missing required keys"):
        _to_mol_bonds([{"entity1": 2, "position1": 1, "atom1": "SG",
                        "entity2": 3, "position2": 1}])


def test_modification_missing_field_raises():
    with pytest.raises(ValueError, match="missing ccd/position"):
        _to_mol_modifications([{"position": 1}])
    with pytest.raises(ValueError, match="must be a mapping"):
        _to_mol_modifications(["PCA"])


def test_cyclic_multi_id_closes_every_chain(tmp_path):
    yaml_text = """
name: t
sequences:
  - protein:
      id: [B, C]
      count: 2
      sequence: ACDEFGHIKL
      cyclic: true
"""
    p = tmp_path / "t.yaml"
    p.write_text(yaml_text)
    job = yaml_to_mol_jobs(p)[0]

    assert [bond["entity1"] for bond in job["covalent_bonds"]] == ["1", "1"]
    assert sorted((bond["position1"], bond["position2"]) for bond in job["covalent_bonds"]) == [("1", "10")] * 2


# ------------------------------------------------------------ 平台输入

def _jobs():
    return [{"name": "t", "sequences": [
        {"proteinChain": {"sequence": "ACDEFG", "count": 1, "id": ["A", "B"]}},
        {"proteinChain": {"sequence": "GGGG", "count": 1, "id": ["C"]}}], "covalent_bonds": []}]


def test_msa_manifest_fills_every_entity_that_has_an_alignment(tmp_path):
    manifest = tmp_path / "msa" / "manifest.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps([
        {"chain_id": "B", "path": str(tmp_path / "msa" / "B.a3m")},
        {"chain_id": "C", "path": str(tmp_path / "msa" / "C.a3m")}]))

    jobs = _jobs()
    attach_msa(jobs, manifest)

    chains = [entry["proteinChain"] for entry in jobs[0]["sequences"]]
    assert chains[0]["unpairedMsaPath"] == str(tmp_path / "msa" / "B.a3m")
    assert chains[1]["unpairedMsaPath"] == str(tmp_path / "msa" / "C.a3m")


def test_msa_manifest_leaves_chains_without_an_alignment_alone(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"chain_id": "C", "path": "/msa/C.a3m"}]))

    jobs = _jobs()
    attach_msa(jobs, manifest)

    assert "unpairedMsaPath" not in jobs[0]["sequences"][0]["proteinChain"]


def test_template_manifest_paths_resolve_next_to_the_manifest(tmp_path):
    (tmp_path / "entity_00.json").write_text("[]")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"target_chain_ids": ["A"], "path": "entity_00.json"},
        {"target_chain_ids": ["C"], "path": "entity_00.json"}]))

    jobs = _jobs()
    attach_templates(jobs, manifest)

    assert jobs[0]["sequences"][0]["proteinChain"]["templatesPath"] == str(tmp_path / "entity_00.json")
    assert jobs[0]["sequences"][1]["proteinChain"]["templatesPath"] == str(tmp_path / "entity_00.json")


def test_template_manifest_leaves_entities_without_templates_alone(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([{"target_chain_ids": ["C"], "path": "entity_00.json"}]))

    jobs = _jobs()
    attach_templates(jobs, manifest)

    assert "templatesPath" not in jobs[0]["sequences"][0]["proteinChain"]
    assert jobs[0]["sequences"][1]["proteinChain"]["templatesPath"] == str(tmp_path / "entity_00.json")


def test_template_manifest_refuses_an_entity_covered_by_two_groups(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps([
        {"target_chain_ids": ["A"], "path": "entity_00.json"},
        {"target_chain_ids": ["B"], "path": "entity_01.json"}]))
    with pytest.raises(ValueError, match=r"templates match 2 groups for chains \['A', 'B'\]"):
        attach_templates(_jobs(), manifest)


# ------------------------------------------------------------ 汇总

def test_collect_summaries_reports_skipped(tmp_path):
    out = tmp_path / "out" / "job" / "seed_101" / "predictions"
    out.mkdir(parents=True)
    conf = {"ranking_score": 0.9, "iptm": 0.8, "ptm": 0.7, "plddt": 90.0}
    (out / "job_sample_0.cif").write_text("data_x\n")
    (out / "job_summary_confidence_sample_0.json").write_text(json.dumps(conf))
    broken = out / "job_summary_confidence_sample_1.json"
    broken.write_text("{not json")
    summaries, skipped = collect_summaries(tmp_path / "out")
    assert len(summaries) == 1
    assert summaries[0]["confidence"]["ranking_score"] == 0.9
    assert summaries[0]["cif"].endswith("job_sample_0.cif")
    assert skipped == [str(broken)]
