import sys
from pathlib import Path

import gemmi
import numpy as np
import pytest

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / "capabilities/protenix2dock"))
sys.path.insert(0, str(root / "vendor/protenix-source"))

from core.ccd import component
from core.geometry_tables import STD_AA_BONDS
from core.induced_fit import (
    check_docked_geometry,
    peptide_stereo,
    receptor_template,
    receptor_torsions,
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
    return path, {"coords": coords, "info": info, "receptor_mask": chain == 0, "peptide_entity": 1}


@pytest.mark.parametrize("name,mirror", [("native", False), ("mirror", True)])
def test_template_is_receptor_only_and_requires_the_expected_handedness(name, mirror):
    path, state = fixture(name)
    coords, info, mask = state["coords"], state["info"], state["receptor_mask"]
    template = receptor_template(info, coords, mask, d_target=mirror)
    assert template["template_atom_mask"].shape == (1, 94, 24)
    assert np.all(template["template_atom_mask"][0, :83].sum(-1) >= 3)
    assert not template["template_atom_mask"][0, 83:].any()
    assert not template["template_atom_positions"][0, 83:].any()
    if mirror:
        np.testing.assert_array_equal(template["receptor_tokens"], np.arange(83))
    else:
        assert "receptor_tokens" not in template
    with pytest.raises(ValueError, match="chirality"):
        receptor_template(info, coords, mask, d_target=not mirror)
    assert check_docked_geometry(path, state, induced_fit=not mirror) is None
    assert check_docked_geometry(path, state, induced_fit=mirror) == "peptide_chirality"


def test_stereochemistry_uses_only_peptide_atoms():
    _, state = fixture("mirror")
    info = state["info"]
    rows = info["entity_rows"][1]
    data = peptide_stereo(info, rows)
    assert data["d_chiral_index"].shape == (4, 11)
    assert np.all(data["d_chiral_orientation"] == 1)
    assert np.array_equal(data["invert_reference"], ~state["receptor_mask"])
    info["ref_pos"][:] = 0
    with pytest.raises(ValueError, match="Degenerate"):
        peptide_stereo(info, rows)


def test_sidechain_graph_matches_chemical_components():
    for code, edges in STD_AA_BONDS.items():
        bonds = {frozenset(bond) for bond in component(code).bonds}
        assert all(frozenset(edge) in bonds for edge in edges), code
    _, state = fixture("native")
    info = state["info"]
    levels = receptor_torsions(info, state["coords"], state["receptor_mask"])
    moving = levels["chi_branch_0"][0]
    assert moving.size and state["receptor_mask"][moving].all()
    assert not set(info["atom_names"][moving]) & {"N", "CA", "C", "O", "CB"}
    assert "PRO" not in info["comp_ids"][moving]


def test_sidechain_projection_preserves_bonds_and_distant_residues():
    torch = pytest.importorskip("torch")
    from protenix.tfg.induced_fit import fit_sidechains

    ref = torch.tensor([[0., 1., 0.], [0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [2., 0., 0.]])
    prediction = ref.repeat(2, 1, 1)
    prediction[:, 3] = torch.tensor([1., 0., 1.])
    prediction[1, 4, 0] = 20
    feats = {
        "p2d_ref": ref, "p2d_peptide": torch.tensor([4]),
        "p2d_sidechains": [(torch.tensor([[0, 1, 2, 3, 2]]).T, torch.tensor([[3], [0]]))],
    }
    fitted = fit_sidechains(prediction, ref.repeat(2, 1, 1), feats)
    torch.testing.assert_close(fitted[0], prediction[0])
    torch.testing.assert_close(fitted[1], ref)


def test_pocket_preserves_receptor_chain_identity():
    job = {"sequences": [{"proteinChain": {"sequence": "AAAA"}}] * 3}
    pocket = peptide_pocket(job, ["X", "Y", "Z"], "Z", "Y:2,X:3,Y:2")
    assert pocket["binder_chain"]["entity"] == 3
    assert [r["entity"] for r in pocket["contact_residues"]] == [2, 1]
    for bad in ("Y:0", "X:5", "Z:1", "A:3", "3"):
        with pytest.raises(ValueError):
            peptide_pocket(job, ["X", "Y", "Z"], "Z", bad)


def test_docking_modes_are_opt_in_and_exclusive():
    args = ["--mode", "peptide", "--input", "pose.pdb", "--output_dir", "out"]
    default = parse_args(args)
    assert not default.d_target_template and not default.induced_fit
    for flags in (["--blind_peptide", "--score_only"],
                  ["--d_target_template", "--induced_fit"], ["--score_only", "--induced_fit"],
                  ["--d_target_template", "--no_guidance"], ["--peptide_pocket", "A:3"]):
        with pytest.raises(SystemExit):
            parse_args(args + flags)


def test_fixed_receptor_rejects_uniform_translation():
    path, state = fixture("mirror")
    state["coords"][state["receptor_mask"]] += [0.5, 0., 0.]
    assert check_docked_geometry(path, state, induced_fit=False) == "receptor_drift"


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
    assert check_docked_geometry(path, state, induced_fit=False) is None
    if reason.startswith("bond_"):
        bounds["pairwise_distance_upper_bound"][0] = length - 0.05
    else:
        bounds["pairwise_distance_lower_bound"][0] = length + 0.05
    assert check_docked_geometry(path, state, induced_fit=False) == reason
