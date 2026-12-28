from pathlib import Path

import pytest


@pytest.fixture
def geometry(monkeypatch):
    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    from protenix.tfg.receptor_frame import ReceptorFrame

    device = "cuda" if torch.cuda.is_available() else "cpu"
    receptor = torch.tensor([
        [0., 0., 0.], [5., 0., 0.], [1., 4., 0.], [2., 1., 4.], [2., 1., 1.]
    ], device=device)
    binder = torch.tensor([
        [1., 1., 4.], [4., 3., 4.], [1., 6., 4.], [3., 2., 4.], [1., 1., 6.]
    ], device=device)
    features = {
        "p2d_pin": torch.tensor([True] * 5 + [False] * 5, device=device),
        "distogram_rep_atom_mask": torch.tensor([1, 1, 1, 1, 0] * 2, device=device),
        "p2d_ref": torch.cat((receptor, torch.zeros_like(binder))),
    }
    return torch, ReceptorFrame, features, torch.cat((receptor, binder))


def test_frame_corrects_only_mirrored_samples_and_preserves_ligand_chirality(geometry):
    torch, frame_type, features, expected = geometry
    frame = frame_type.from_features(features)
    reflection = expected.new_tensor([1., 1., -1.])
    displacement = expected.new_tensor([4., -1., -2.])
    moved = expected + displacement
    mirrored = expected * reflection + displacement
    mirrored[-1, 2] += 4
    batch = torch.stack([moved, mirrored])
    original = batch.clone()
    aligned = frame.align_binder(batch)
    torch.testing.assert_close(batch, original)
    torch.testing.assert_close(aligned[0], moved, rtol=0, atol=0)
    torch.testing.assert_close(aligned[1, 5:], expected[5:], rtol=1e-5, atol=1e-5)
    torch.testing.assert_close(torch.cdist(aligned[1], aligned[1]), torch.cdist(mirrored, mirrored))


def test_frame_preserves_rigid_geometry_for_nonplanar_binders(geometry):
    torch, frame_type, features, expected = geometry
    features["distogram_rep_atom_mask"][-1] = 1
    frame = frame_type.from_features(features)
    x = expected * expected.new_tensor([-1., 1., 1.])
    result = frame.align_binder(x[None, None])[0, 0]
    torch.testing.assert_close(result[5:].mean(0), expected[5:].mean(0))
    torch.testing.assert_close(torch.cdist(result, result), torch.cdist(x, x))
    directions = torch.tensor([6, 7, 9], device=x.device)
    for points in (result, x):
        assert torch.linalg.det(points[directions] - points[5]) < 0


def test_short_binder_translates_without_reorientation(geometry):
    torch, frame_type, features, expected = geometry
    features["distogram_rep_atom_mask"][6:] = 0
    frame = frame_type.from_features(features)
    x = expected * expected.new_tensor([1., -1., 1.])
    aligned = frame.align_binder(x)
    torch.testing.assert_close(aligned[5], expected[5])
    torch.testing.assert_close(aligned[5:] - aligned[5], x[5:] - x[5])


def test_ambiguous_or_missing_anchors_do_not_move_the_binder(geometry):
    torch, frame_type, features, x = geometry
    x[:, 2] = 0
    frame = frame_type.from_features(features)
    torch.testing.assert_close(frame.align_binder(x), x, rtol=0, atol=0)
    features["distogram_rep_atom_mask"][0] = 0
    assert frame_type.from_features(features) is None
    features["distogram_rep_atom_mask"][0] = 1
    features["distogram_rep_atom_mask"][5:] = 0
    assert frame_type.from_features(features) is None


def test_registration_commutes_with_global_rotation_and_translation(geometry):
    torch, frame_type, features, x = geometry
    x = x * x.new_tensor([1., 1., -1.])
    aligned = frame_type.from_features(features).align_binder(x)
    rotation = x.new_tensor([[0., 1., 0.], [0., 0., 1.], [1., 0., 0.]])
    offset = x.new_tensor([-3., 4., 7.])
    features["p2d_ref"] = features["p2d_ref"] @ rotation + offset
    moved = frame_type.from_features(features).align_binder(x @ rotation + offset)
    torch.testing.assert_close(moved, aligned @ rotation + offset, rtol=1e-5, atol=1e-5)
