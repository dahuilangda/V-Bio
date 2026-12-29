from pathlib import Path

import numpy as np
import pytest


@pytest.mark.parametrize("batch", [1, 5])
def test_fit_uses_the_same_coordinates_for_both_predictions(monkeypatch, batch):
    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    from protenix.tfg.peptide import merge_predictions

    device = "cuda" if torch.cuda.is_available() else "cpu"
    native = torch.randn(batch, 12, 3, device=device)
    reflected = torch.randn_like(native) + 100
    mobile = torch.tensor([0, 2, 4, 9, 10, 11], device=device)
    receptor = torch.tensor([1, 3, 5, 6, 7, 8], device=device)
    output = merge_predictions(native, reflected, mobile)
    assert torch.equal(output[:, mobile], reflected[:, mobile])
    assert torch.equal(output[:, receptor], native[:, receptor])
    rotation, _ = torch.linalg.qr(torch.randn(3, 3, device=device))
    offset = torch.randn(batch, 1, 3, device=device)
    moved = merge_predictions(native @ rotation + offset, reflected @ rotation + offset, mobile)
    torch.testing.assert_close(moved, output @ rotation + offset)


def test_fixed_has_no_reflected_predictions(monkeypatch):
    pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    from protenix.tfg.peptide import reflected_features

    assert reflected_features({"p2d_receptor_tokens": [0, 1]}) is None


@pytest.fixture
def projector(monkeypatch):
    pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    from protenix.tfg.geometry import project_geometry

    return project_geometry


def geometry(mobile):
    return {
        "pairwise_distance_index": np.empty((2, 0), dtype=int),
        "pairwise_distance_lower_bound": np.empty(0),
        "pairwise_distance_is_bond": np.empty(0),
        "pairwise_distance_is_angle": np.empty(0),
        "motion": np.asarray(mobile),
        "local_index": np.empty((2, 0), dtype=int),
        "local_lower": np.empty(0),
        "local_upper": np.empty(0),
        "peptide_chiral_index": np.empty((4, 0), dtype=int),
        "peptide_volume_sign": np.empty(0),
    }


@pytest.mark.parametrize("sign", [-1, 1])
def test_projection_recovers_flat_centers_and_preserves_fixed_atoms(projector, sign):
    import torch
    from protenix.tfg.peptide import prepare_chirality
    from protenix.tfg.potentials import _dihedral_value_and_grad

    data = geometry([0, 1, 1, 1, 1])
    data.update(peptide_chiral_index=np.arange(1, 5).reshape(4, 1), peptide_volume_sign=np.array([sign]))
    inputs = torch.tensor([[[9., 8., 7.], [1.4, 0., 0.], [0., 1.4, 0.], [-1., -1., -0.1 * sign], [0., 0., 0.]]])
    points = projector(inputs, data)
    assert torch.equal(inputs[:, 0], points[:, 0])
    assert torch.linalg.det(points[:, 1:4] - points[:, 4:5]).item() * sign > 1.4
    features = {}
    prepare_chirality(features, data, points.device)
    torsions, _ = _dihedral_value_and_grad(points, features["chiral_index"], False)
    assert (torsions * features["chiral_orientation"] > 0).all()


def test_fit_resolves_only_new_nonlocal_contacts(projector):
    import torch

    data = geometry([0, 0, 0, 0, 1])
    reference = np.array([[-1.3, 0, 0], [0, 0, 0], [3.1, 0, 0], [4.4, 0, 0]])
    data.update(
        flexible_receptor=np.array([True, True, True, True, False]), receptor_reference=reference,
        receptor_chiral_index=np.empty((4, 0), dtype=int), receptor_volume_sign=np.empty(0),
        receptor_clearance=2.2, receptor_local_index=np.array([[0, 2], [1, 3]]),
        asym=np.array([0, 0, 0, 0, 1]), res_id=np.array([4, 4, 7, 7, 1]),
    )
    x = torch.tensor(np.vstack([reference, [8, 4, -7]])).repeat(2, 1, 1)
    x[0, 2:4, 0] -= 1.33
    result = projector(x, data)
    assert torch.equal(result[1], x[1])
    assert torch.equal(result[:, -1], x[:, -1])
    assert torch.dist(result[0, 1], result[0, 2]) >= 2.2
    for i in (0, 2):
        assert torch.dist(result[0, i], result[0, i + 1]).item() == pytest.approx(1.3, abs=0.001)
    data["receptor_reference"] = x[0, :4].numpy()
    assert torch.equal(projector(x, data), x)


def test_projection_enforces_angle_and_steric_bounds_in_one_frame(projector):
    import torch

    data = geometry([0, 1, 1])
    data.update(
        local_index=np.array([[1], [2]]), local_lower=np.array([2.4]), local_upper=np.array([2.6]),
        pairwise_distance_index=np.array([[0], [1]]), pairwise_distance_lower_bound=np.array([2.8]),
        pairwise_distance_is_bond=np.zeros(1), pairwise_distance_is_angle=np.zeros(1),
    )
    x = torch.tensor([[[0., 0., 0.], [2.76, 0., 0.], [5.12, 0., 0.]]])
    output = projector(x, data)
    assert torch.equal(output[:, 0], x[:, 0])
    assert torch.dist(output[0, 0], output[0, 1]) >= 2.799
    assert 2.399 < torch.dist(output[0, 1], output[0, 2]) < 2.601
    rotation = torch.tensor([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
    torch.testing.assert_close(projector(x @ rotation + 4, data), output @ rotation + 4)


def test_geometry_chunk_boundaries_do_not_change_the_result(projector, monkeypatch):
    import torch
    from protenix.tfg import geometry as constraints

    data = geometry([0, 1, 1, 1])
    data.update(
        pairwise_distance_index=np.array([[0, 0, 0], [1, 2, 3]]),
        pairwise_distance_lower_bound=np.full(3, 2.8),
        pairwise_distance_is_bond=np.zeros(3), pairwise_distance_is_angle=np.zeros(3),
    )
    x = torch.tensor([[[0., 0., 0.], [2.7, 0., 0.], [0., 2.6, 0.], [0., 0., 2.5]]])
    whole = projector(x, data)
    monkeypatch.setattr(constraints, "_PAIR_CHUNK_SIZE", 2)
    assert torch.equal(whole, projector(x, data))
    assert torch.all(torch.linalg.norm(whole[:, 1:], dim=-1) > 2.799)


def test_impossible_restraint_cannot_move_a_fixed_target_or_drag_the_peptide(projector):
    import torch

    data = geometry([0, 1])
    data.update(local_index=np.array([[0], [1]]), local_lower=np.array([2.3]), local_upper=np.array([2.5]))
    x = torch.tensor([[[0., 1., 0.], [14., 1., 0.]]])
    assert torch.equal(projector(x, data), x)


@pytest.mark.parametrize("direction", [-1, 1, 0])
def test_joint_projection_keeps_amide_and_aromatic_planes(projector, direction):
    import torch

    data = geometry([0, 0, 0, 1])
    index = np.arange(4).reshape(4, 1)
    if direction:
        data.update(stereo_bond_index=index, stereo_bond_orientation=np.array([direction < 0]))
    else:
        data["planar_dihedral_index"] = index
    side = direction or -1
    data.update(local_index=np.array([[2], [3]]), local_lower=np.array([1.31]), local_upper=np.array([1.39]))
    x = torch.tensor([[[0., 1., 0.], [0., 0., 0.], [1., 0., 0.], [1., side * 1.19, 0.42]]])
    output = projector(x, data)
    assert torch.equal(output[:, :3], x[:, :3])
    assert output[0, 3, 1] * side > 1.30
    assert abs(output[0, 3, 2]) < 0.026
    torch.testing.assert_close(projector(output, data), output)


def test_torsion_gradient_with_shared_atoms(projector):
    from protenix.tfg.geometry import _torsion_errors

    rng = np.random.default_rng(13)
    x = rng.normal(size=(6, 3))
    terms = (np.array([[0, 1, 2, 3], [1, 2, 3, 4], [2, 3, 4, 5]]).T, np.array([-1, 1, 0]))
    gradient = np.zeros_like(x)
    _torsion_errors(x, terms, gradient)
    assert np.linalg.norm(gradient.sum(axis=0)) < 1e-10
    assert np.linalg.norm(np.cross(x, gradient).sum(axis=0)) < 1e-10
    for step in np.eye(x.size):
        delta = 1e-6 * step.reshape(x.shape)
        plus = _torsion_errors(x + delta, terms)
        minus = _torsion_errors(x - delta, terms)
        numeric = (plus @ plus - minus @ minus) / 4e-6
        assert numeric == pytest.approx(gradient.ravel() @ step, abs=1e-7)


def test_fixed_relaxes_only_clashing_sidechains(projector):
    import torch

    channels = geometry([0, 0, 0, 0, 0, 1])
    channels["sidechain_axes"] = np.array([[0, 1, 2], [0, 1, 3]])
    channels["contact_radii"] = np.ones(6)
    start = torch.tensor([[0., 0., 0.], [1., 0., 0.], [1., 1., 0.], [2., 1., 1.],
                          [0., 9., 0.], [1., 1., -1.7]], dtype=torch.double)
    result = projector(start.clone(), channels)
    assert torch.equal(result[[0, 1, 4, 5]], start[[0, 1, 4, 5]])
    assert torch.dist(result[2], result[5]) > torch.dist(start[2], start[5])
    torch.testing.assert_close(torch.cdist(result[:4], result[:4]), torch.cdist(start[:4], start[:4]))
    torch.testing.assert_close(torch.linalg.det(result[1:4]), torch.linalg.det(start[1:4]))
    start[4] = torch.tensor([1., 1., 2.])
    assert torch.equal(projector(start.clone(), channels), start)
    start[5, 2] = -8
    assert torch.equal(projector(start.clone(), channels), start)
