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


@pytest.fixture
def interface(geometry):
    from protenix.tfg.receptor_frame import InterfaceContacts

    torch, frame_type, features, x = geometry
    bins = torch.tensor([3., 6., 8., 10.])
    probabilities = x.new_tensor([.1, .1, .2, .6]).expand(4, 4, 4).clone()
    probabilities[0, 0] = x.new_tensor([.6, .2, .1, .1])
    probabilities[1, 1] = x.new_tensor([.3, .4, .1, .2])
    probabilities[2, 2] = x.new_tensor([.2, .4, .2, .2])

    def build():
        frame = frame_type.from_features(features)
        return InterfaceContacts.from_distogram(frame, probabilities.log(), bins, 16.)

    return build, probabilities


def test_contacts_use_medians_and_normalized_probability_margins(geometry, interface):
    torch, _, features, x = geometry
    build, probabilities = interface
    contacts = build()
    torch.testing.assert_close(contacts.anchor, features["p2d_ref"][:3])
    torch.testing.assert_close(contacts.mobile, torch.arange(5, 8, device=x.device))
    torch.testing.assert_close(contacts.distance[:, 0], x.new_tensor([3., 6., 6.]))
    torch.testing.assert_close(contacts.weight[:, 0], x.new_tensor([3., 2., 1.]) / 6)
    probabilities[2, 2] = .25
    assert build() is None


@pytest.mark.parametrize("axis", [0, 1])
def test_contacts_require_three_distinct_anchors_on_each_side(interface, axis):
    build, probabilities = interface
    probabilities.select(axis, 2)[:] = .25
    probabilities.select(axis, 0)[:] = probabilities[1, 1].clone()
    assert build() is None


def test_contact_fit_preserves_chirality_and_anneals_per_sample(geometry, interface):
    torch, _, _, x = geometry
    contacts = interface[0]()
    x[5:] += 12
    batch = x.expand(3, 10, 3).clone()
    moved = contacts.align(batch, x.new_tensor([0., 16., 1024.], dtype=torch.float16))
    torch.testing.assert_close(moved[0], x, rtol=0, atol=0)
    torch.testing.assert_close(batch, x.expand_as(batch), rtol=0, atol=0)
    torch.testing.assert_close(torch.cdist(moved[:, 5:], moved[:, 5:]), torch.cdist(batch[:, 5:], batch[:, 5:]))
    volumes = torch.linalg.det(moved[:, [6, 7, 9]] - moved[:, 5:6])
    torch.testing.assert_close(volumes, volumes[0].expand_as(volumes), rtol=1e-5, atol=1e-5)
    distances = (moved[:, contacts.mobile] - contacts.anchor).norm(dim=-1, keepdim=True)
    loss = ((distances - contacts.distance).relu().square() * contacts.weight).sum(dim=(-2, -1))
    assert loss[0] > loss[1] > loss[2]


def test_contact_fit_skips_satisfied_contacts_and_handles_collinear_points(geometry, interface):
    torch, _, _, x = geometry
    contacts = interface[0]()
    x[contacts.mobile] = contacts.anchor
    sigma = x.new_tensor(32.)
    torch.testing.assert_close(contacts.align(x, sigma), x, rtol=0, atol=0)
    x[contacts.mobile] = x.new_tensor([[0., 0., 15.], [0., 0., 16.], [0., 0., 17.]])
    shift = contacts.align(x, sigma) - x
    assert shift[0, 2] < 0
    torch.testing.assert_close(shift, shift[0].expand_as(shift))


def test_contact_fit_commutes_with_global_rotation_and_translation(geometry, interface):
    torch, _, features, x = geometry
    build, _ = interface
    x[5:] += x.new_tensor([-4., 6., 9.])
    rotation = x.new_tensor([[0., 1., 0.], [0., 0., 1.], [1., 0., 0.]])
    offset = x.new_tensor([3., 1., -5.])
    sigma = x.new_tensor(16.)
    aligned = build().align(x, sigma)
    features["p2d_ref"] = features["p2d_ref"] @ rotation + offset
    moved = build().align(x @ rotation + offset, sigma)
    torch.testing.assert_close(moved, aligned @ rotation + offset, rtol=1e-5, atol=1e-5)


@pytest.mark.parametrize("offload", [False, True])
def test_contacts_follow_both_token_directions_and_defer_to_user_pocket(geometry, offload):
    from types import SimpleNamespace

    torch, frame_type, features, x = geometry
    protenix = pytest.importorskip("protenix.model.protenix")
    frame = frame_type.from_features(features)
    for size in (7, 41):
        outside = frame._replace(binder=torch.arange(size, device=x.device))
        assert protenix.Protenix._interface_contacts(None, {}, None, outside) is None
    frame = frame._replace(binder=torch.arange(5, 13, device=x.device))
    features["atom_to_token_idx"] = torch.tensor([4, 2, 6, 0, 0, 5, 1, 3, 7, 8, 9, 10, 11], device=x.device)
    pocket = x.new_zeros(12, 12, 1)
    features["constraint_feature"] = {"pocket": pocket}
    bins = SimpleNamespace(min_bin=0., max_bin=12., no_bins=4)
    model = SimpleNamespace(
        configs=SimpleNamespace(loss=SimpleNamespace(distogram=bins)),
        distogram_head=SimpleNamespace(linear=torch.nn.Identity()),
        inference_noise_scheduler=SimpleNamespace(sigma_data=16.),
    )
    z = x.new_zeros(12, 12, 4)
    z[..., -1] = 4.
    z[4, 5, 0] = 12.
    z[1, 2, 1] = 12.
    z[6, 3, 2] = z[3, 6, 2] = 6.
    if offload:
        z = z.cpu()
    contacts = protenix.Protenix._interface_contacts(model, features, z, frame)
    torch.testing.assert_close(contacts.mobile, torch.arange(5, 8, device=x.device))
    torch.testing.assert_close(contacts.anchor, x[:3])
    torch.testing.assert_close(contacts.distance[:, 0], x.new_tensor([1.5, 4.5, 7.5]))
    pocket[5, 4, 0] = 8.
    assert protenix.Protenix._interface_contacts(model, features, z, frame) is None
