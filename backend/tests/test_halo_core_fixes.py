from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import gemmi
import numpy as np
from rdkit import Chem

CAP_DIR = Path(__file__).resolve().parents[2] / "capabilities"
if str(CAP_DIR) not in sys.path:
    sys.path.insert(0, str(CAP_DIR))

from halo.oracle.boltz_client import BoltzOracle
from halo.oracle.pose import centroid_place, dummy_ref, embed_conformers
from halo.oracle.predict_oracle import extract_protein_sequence_from_pdb


def test_dummy_ref_and_centroid_place_preserve_chirality_and_coordinates():
    ref = dummy_ref((10.0, 20.0, 30.0))
    assert ref.GetNumConformers() == 1
    pos = np.array(ref.GetConformer().GetPositions())
    assert np.allclose(pos.mean(0), [10.0, 20.0, 30.0])

    chiral_smiles = "N[C@@H](C)C(=O)O"
    mol = embed_conformers(chiral_smiles, 1)
    assert mol is not None
    before_tag = Chem.MolToSmiles(Chem.RemoveHs(mol), isomericSmiles=True)

    placed = centroid_place(mol, ref)
    assert placed.GetNumConformers() == 1
    placed_pos = np.array(placed.GetConformer().GetPositions())
    assert np.allclose(placed_pos.mean(0), [10.0, 20.0, 30.0], atol=1e-4)
    Chem.AssignStereochemistryFrom3D(placed)
    after_tag = Chem.MolToSmiles(Chem.RemoveHs(placed), isomericSmiles=True)
    assert after_tag == before_tag


def test_boltz_client_parses_smiles_order_plddts_and_preserves_retry_args(tmp_path, monkeypatch):
    score_dir = tmp_path / "score"
    rec = score_dir / "cand__0001_x"
    rec.mkdir(parents=True)
    (rec / "best_confidence.json").write_text(
        json.dumps({
            "ipsae_dom": 0.7,
            "ligand_plddt_mean": 82.0,
            "ligand_atom_smiles_order_plddts": [85.0, 55.0, 90.0],
        }),
        encoding="utf-8",
    )
    client = BoltzOracle.__new__(BoltzOracle)
    client.target = SimpleNamespace(protein_pdb=tmp_path / "p.pdb", target_chain="A", ligand_chain="L")
    client.recycling_steps = 1
    client.affinity_recycling_steps = 1
    client.precision = "bf16-mixed"
    client.timeout_s = 60
    rows = client._parse_output([{"smiles": "CCO", "method": "mcs", "rmsd": 0.5}], score_dir)
    assert rows[0]["atom_plddts_smiles_order"] == "[85.0, 55.0, 90.0]"
    assert rows[0]["low_plddt_atoms"] == "[1]"

    seen_cmds = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(cmd)
        return SimpleNamespace(returncode=1, stdout="err")

    monkeypatch.setattr("halo.oracle.boltz_client.subprocess.run", fake_run)
    (tmp_path / "out").mkdir(exist_ok=True)
    client._invoke_cli(tmp_path / "lig.sdf", tmp_path / "out", gpu=0, expect=1)
    assert len(seen_cmds) == 2
    assert "--trainer_precision" in seen_cmds[1]
    assert seen_cmds[1][seen_cmds[1].index("--trainer_precision") + 1] == "32"
    assert "--accelerator" in seen_cmds[1] and "--seed" in seen_cmds[1]


def test_extract_protein_sequence_from_cif(tmp_path):
    st = gemmi.Structure()
    model = gemmi.Model("1")
    ch = gemmi.Chain("A")
    for i, name in enumerate(("ALA", "GLY", "VAL"), 1):
        res = gemmi.Residue()
        res.name = name
        res.seqid = gemmi.SeqId(str(i))
        atom = gemmi.Atom()
        atom.name = "CA"
        atom.element = gemmi.Element("C")
        atom.pos = gemmi.Position(float(i), 0.0, 0.0)
        res.add_atom(atom)
        ch.add_residue(res)
    model.add_chain(ch)
    st.add_model(model)
    cif = tmp_path / "target.cif"
    st.make_mmcif_document().write_file(str(cif))

    assert extract_protein_sequence_from_pdb(cif, chain="A") == "AGV"
