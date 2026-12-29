import sys
from pathlib import Path

import gemmi
import numpy as np
import pytest

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / "capabilities/protenix2dock"))
sys.path.insert(0, str(root / "vendor/protenix-source"))

from core.peptide_geometry import (
    check_docked_geometry,
    peptide_stereo,
    receptor_template,
)
from core.peptide_engine import peptide_pocket
from protenix2dock.protenix2dock import parse_args


def fixture(name):
    path = root / f"capabilities/peptide_lm/tests/fixtures/3LNJ_{name}.pdb"
    structure = gemmi.read_structure(str(path))
    atoms = [(i, r, a) for i, c in enumerate(structure[0]) for r in c for a in r]
    coords = np.array([a.pos.tolist() for _, _, a in atoms])
    chain = np.array([i for i, _, _ in atoms])
    pos = np.array([r.seqid.num for _, r, _ in atoms])
    tokens = np.cumsum(np.r_[False, (np.diff(pos) != 0) | (np.diff(chain) != 0)])
    info = {
        "atom_names": np.array([a.name for _, _, a in atoms]),
        "comp_ids": np.array([r.name for _, r, _ in atoms]),
        "asym": chain, "res_id": pos, "atom_to_token_idx": tokens,
        "entity_rows": {i: np.flatnonzero(chain == i) for i in (0, 1)},
        "ref_pos": coords.copy(),
    }
    return path, {"mode": "fixed" if name == "mirror" else "fit", "coords": coords, "info": info, "receptor_mask": chain == 0, "peptide_entity": 1}


@pytest.mark.parametrize("name,mirror", [("native", False), ("mirror", True)])
def test_template_is_receptor_only_and_requires_the_expected_handedness(name, mirror):
    path, state = fixture(name)
    coords, info, mask = state["coords"], state["info"], state["receptor_mask"]
    template = receptor_template(info, coords, mask, d_target=mirror)
    assert template["template_atom_mask"].shape == (1, 94, 24)
    assert np.all(template["template_atom_mask"][0, :83].sum(-1) >= 3)
    assert not template["template_atom_mask"][0, 83:].any()
    assert not template["template_atom_positions"][0, 83:].any()
    with pytest.raises(ValueError, match="chirality"):
        receptor_template(info, coords, mask, d_target=not mirror)
    assert check_docked_geometry(path, state) is None
    assert check_docked_geometry(path, {**state, "mode": "fit" if mirror else "fixed"}) == "peptide_chirality"


def test_stereochemistry_uses_only_peptide_atoms():
    _, state = fixture("mirror")
    info = state["info"]
    rows = info["entity_rows"][1]
    data = peptide_stereo(info, rows)
    assert data["center_index"].shape == (4, 11)
    assert np.all(data["volume_sign"] == 1)
    assert np.array_equal(data["invert_reference"], ~state["receptor_mask"])
    info["ref_pos"][:] = 0
    with pytest.raises(ValueError, match="Degenerate"):
        peptide_stereo(info, rows)


def test_pocket_preserves_receptor_chain_identity():
    job = {"sequences": [{"proteinChain": {"sequence": "AAAA"}}] * 3}
    pocket = peptide_pocket(job, ["X", "Y", "Z"], "Z", "Y:2,X:3,Y:2")
    assert pocket["binder_chain"]["entity"] == 3
    assert [r["entity"] for r in pocket["contact_residues"]] == [2, 1]
    for bad in ("Y:0", "X:5", "Z:1", "A:3", "3"):
        with pytest.raises(ValueError):
            peptide_pocket(job, ["X", "Y", "Z"], "Z", bad)


@pytest.mark.parametrize("mode", ["fixed", "fit", "score"])
def test_peptide_modes(mode):
    args = ["--mode", mode, "--input", "pose.pdb", "--peptide_chain", "B", "--output_dir", "out"]
    assert parse_args(args).mode == mode
    if mode == "score":
        assert parse_args(args).score_only
        with pytest.raises(SystemExit):
            parse_args(args + ["--blind_peptide"])
    else:
        assert parse_args(args + ["--blind_peptide", "--peptide_pocket", "A:3"]).blind_peptide
        with pytest.raises(SystemExit):
            parse_args(args + ["--no_guidance"])


def test_fixed_receptor_rejects_uniform_translation():
    path, state = fixture("mirror")
    state["coords"][state["receptor_mask"]] += [0.5, 0., 0.]
    assert check_docked_geometry(path, state) == "receptor_drift"


@pytest.mark.parametrize("code,branch", [("ILE", "CG1"), ("THR", "OG1")])
def test_receptor_template_rejects_inverted_beta_centers(code, branch):
    _, state = fixture("mirror")
    info, coords = state["info"], state["coords"]
    rows = np.flatnonzero((info["comp_ids"] == code) & state["receptor_mask"])
    atoms = {info["atom_names"][i]: i for i in rows if info["res_id"][i] == info["res_id"][rows[0]]}
    a, b = atoms[branch], atoms["CG2"]
    coords[[a, b]] = coords[[b, a]]
    with pytest.raises(ValueError, match="beta chirality"):
        receptor_template(info, coords, state["receptor_mask"], d_target=True)


@pytest.mark.parametrize("reason", ["interface_clash", "internal_clash", "bond_length", "bond_angle"])
def test_fixed_template_checks_the_supplied_distance_bounds(reason):
    path, state = fixture("mirror")
    rows = state["info"]["entity_rows"][1]
    a, b = (0 if reason == "interface_clash" else rows[-1]), rows[0]
    length = np.linalg.norm(state["coords"][a] - state["coords"][b])
    bounds = {
        "pairwise_distance_index": np.array([[a], [b]]),
        "pairwise_distance_lower_bound": np.array([length - 0.1]),
        "pairwise_distance_upper_bound": np.array([length + 0.1]),
        "pairwise_distance_is_bond": np.array([reason == "bond_length"]),
        "pairwise_distance_is_angle": np.array([reason == "bond_angle"]),
    }
    state["distance_bounds"] = bounds
    assert check_docked_geometry(path, state) is None
    if reason.startswith("bond_"):
        bounds["pairwise_distance_upper_bound"][0] = length - 0.05
    else:
        bounds["pairwise_distance_lower_bound"][0] = length + 0.05
    assert check_docked_geometry(path, state) == reason


def test_fit_checks_both_chains_without_pinning_the_receptor(tmp_path):
    path, state = fixture("native")
    model = gemmi.read_structure(str(path))
    output = tmp_path / "mobile.pdb"
    for chain in model[0]:
        for residue in chain:
            for atom in residue:
                atom.pos.x += 5
    model.write_pdb(str(output))
    assert check_docked_geometry(output, state) is None
    for i, reason in enumerate(("receptor_chirality", "peptide_chirality")):
        sample = model.clone()
        residue = next(res for res in sample[0][i] if res.find_atom("CB", "*"))
        residue["CB"][0].pos = residue["CA"][0].pos
        sample.write_pdb(str(output))
        assert check_docked_geometry(output, state) == reason


def test_custom_residue_tracks_alpha_and_side_chain_stereochemistry(monkeypatch):
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from core import peptide_geometry

    mol = Chem.AddHs(Chem.MolFromSmiles("N[C@@H]([C@H](O)CC)C(=O)O"))
    assert AllChem.EmbedMolecule(mol, randomSeed=42) == 0
    names = "N CA C2 O1 C3 C4 C O OXT".split()
    mol.atom_map = {name: index for index, name in enumerate(names)}
    monkeypatch.setattr(peptide_geometry, "template", lambda code: mol)
    info = {
        "atom_names": names, "comp_ids": ["CUSTOM"] * len(names),
        "asym": np.zeros(len(names)), "res_id": np.ones(len(names)),
        "ref_pos": mol.GetConformer().GetPositions()[:len(names)],
    }
    stereo = peptide_stereo(info, range(len(names)))
    assert stereo["center_index"][3].tolist() == [1, 2]
    assert stereo["volume_sign"].tolist() == [1, 1]
    info["ref_pos"] *= -1
    mirror = peptide_stereo(info, range(len(names)))
    np.testing.assert_array_equal(stereo["volume_sign"], mirror["volume_sign"])
    np.testing.assert_array_equal(stereo["invert_reference"], ~mirror["invert_reference"])


@pytest.mark.parametrize("side", [-1, 1])
def test_output_checks_amide_orientation_and_planarity(side):
    from core.peptide_geometry import _check_torsions

    coords = np.array([[0., 1., 0.], [0., 0., 0.], [1., 0., 0.], [1., side, 0.]])
    terms = np.arange(4).reshape(4, 1)
    planar = {"planar_dihedral_index": terms}
    stereo = {"stereo_bond_index": terms, "stereo_bond_orientation": np.array([side < 0])}
    assert _check_torsions(coords, stereo, planar) is None
    coords[-1, 2] = 0.2
    assert _check_torsions(coords, stereo, None) == "peptide_bond_stereo"
    assert _check_torsions(coords, None, planar) == "planarity"
    coords[-1, :] = [1., -side, 0.]
    assert _check_torsions(coords, stereo, planar) == "peptide_bond_stereo"
    assert _check_torsions(coords, None, planar) is None
    coords[-1, :] = [2., 0., 0.]
    assert _check_torsions(coords, None, planar) == "planarity"


def test_ccd_stereo_keeps_individual_residue_signs():
    info = {
        "asym": np.ones(8), "res_id": np.repeat([1, 2], 4),
        "atom_names": np.array(["N", "C", "CB", "CA"] * 2),
        "comp_ids": np.repeat("ALA", 8),
        "ref_pos": np.vstack([np.eye(3), np.zeros(3), -np.eye(3), np.zeros(3)]),
    }
    stereo = peptide_stereo(info, range(8), normalize_alpha=False)
    assert stereo["volume_sign"].tolist() == [1, -1]
    assert stereo["d_rows"].tolist() == [False] * 4 + [True] * 4
    assert not stereo["invert_reference"].any()


def test_sidechain_axes_exclude_linked_and_rigid_residues():
    from core.peptide_geometry import sidechain_axes

    info = {
        "asym": np.ones(12), "res_id": np.repeat([1, 2, 3, 4], 3),
        "atom_names": np.array(["CA", "CB", "OG"] * 2 + ["CA", "CB", "SG", "CA", "CB", "CG"]),
        "comp_ids": np.repeat(["SER", "SER", "CYS", "PRO"], 3),
    }
    assert sidechain_axes(info, np.ones(12), {5}).tolist() == [[0, 1, 2]]


def test_fixed_output_accepts_rotation_but_rejects_sidechain_distortion(tmp_path):
    from core.peptide_geometry import sidechain_axes

    path, state = fixture("mirror")
    axes = sidechain_axes(state["info"], state["receptor_mask"], set())
    state["sidechain_axes"] = axes
    ca, cb, tip = axes[0]
    rows = axes[axes[:, 0] == ca, 2]
    coords = state["coords"]
    axis = coords[cb] - coords[ca]
    axis /= np.linalg.norm(axis)
    offsets = coords[rows] - coords[cb]
    rotated = coords[cb] + np.outer(offsets @ axis, axis) + np.cross(axis, offsets)
    model = gemmi.read_structure(str(path))
    atoms = [atom for chain in model[0] for residue in chain for atom in residue]
    for row, point in zip(rows, rotated):
        atoms[row].pos = gemmi.Position(*point)
    output = tmp_path / "fixed.pdb"
    model.write_pdb(str(output))
    assert check_docked_geometry(output, state) is None
    atoms[tip].pos.x += 1
    model.write_pdb(str(output))
    assert check_docked_geometry(output, state) == "receptor_sidechain_geometry"
