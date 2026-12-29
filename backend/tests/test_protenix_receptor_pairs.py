from pathlib import Path

import pytest


@pytest.mark.parametrize("inplace", [False, True])
def test_cross_chain_features_update_receptor_pairs(monkeypatch, inplace):
    torch = pytest.importorskip("torch")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu":
        monkeypatch.setenv("LAYERNORM_TYPE", "torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    pairformer = pytest.importorskip("protenix.model.modules.pairformer")
    with torch.random.fork_rng(), torch.no_grad():
        torch.manual_seed(17)
        stack = pairformer.PairformerStack(n_blocks=2, n_heads=4, c_z=32, c_s=64).eval()
        for weight in stack.parameters():
            if weight.ndim > 1:
                weight.normal_(std=0.08)
        stack.to(device)
        target = torch.tensor([0, 2, 4], device=device)
        peptide = torch.tensor([1, 3], device=device)
        s = torch.randn(5, 64, device=device)
        z = torch.randn(5, 5, 32, device=device)
        mask = torch.ones(5, 5, device=device)
        mask[0, 2] = 0
        single, pair = stack(s.clone(), z.clone(), mask, inplace_safe=inplace)
        altered = z.clone()
        altered[target[:, None], peptide] = 0
        altered[peptide[:, None], target] = 0
        _, changed = stack(s.clone(), altered, mask, inplace_safe=inplace)
        assert not torch.allclose(changed[target[:, None], target], pair[target[:, None], target])

        for source, destination in ((target, peptide), (peptide, target)):
            altered = s.clone()
            altered[source] = 0
            updated, _ = stack(altered, z.clone(), mask, inplace_safe=inplace)
            assert not torch.allclose(updated[destination], single[destination])

        altered = z.clone()
        altered[peptide[:, None], peptide] = 0
        _, updated = stack(s.clone(), altered, mask, inplace_safe=inplace)
        assert not torch.allclose(updated[peptide[:, None], target], pair[peptide[:, None], target])
        assert not torch.allclose(updated[target[:, None], peptide], pair[target[:, None], peptide])


def test_template_mirroring_preserves_distances_and_reverses_local_handedness(monkeypatch):
    import numpy as np

    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    pytest.importorskip("protenix.data.template.template_featurizer")
    from protenix.data.constants import ATOM14, STD_RESIDUES_WITH_GAP
    from protenix.tfg.peptide import condition_reference, reflected_features

    coords = np.zeros((1, 3, 24, 3), dtype=np.float32)
    mask = np.zeros(coords.shape[:-1], dtype=np.float32)
    slots = [ATOM14["ALA"].index(key) for key in ("N", "CA", "C", "CB")]
    coords[0, 0, slots] = [[0, 1, 0], [0, 0, 0], [1, 0, 0], [0, 0, 1]]
    coords[0, 2, slots] = coords[0, 0, slots] + [1, 2, 5]
    mask[0, ::2, slots] = 1
    residue, gap = (STD_RESIDUES_WITH_GAP[key] for key in ("ALA", "-"))

    def encode(positions):
        features = {"ref_pos": torch.ones(3, 3), "asym_id": torch.tensor([1, 2, 1])}
        condition_reference(features, {
            "invert_reference": np.array([True, False, True]),
            "receptor_tokens": np.array([0, 2]),
            "template_aatype": np.array([[residue, gap, residue]]),
            "template_atom_mask": mask,
            "template_atom_positions": positions,
        })
        return features

    original = encode(coords)
    mirrored = encode(coords * np.array([-1, 1, 1], dtype=np.float32))
    torch.testing.assert_close(mirrored["template_distogram"], original["template_distogram"])
    assert mirrored["template_distogram"][0, 0, 2].sum() == 1
    direction = original["template_unit_vector"]
    assert direction[0, 0, 2, 2].abs() > 0.5
    original.update(p2d_mobile=torch.tensor([1]), d_lm=torch.ones(1, 3))
    reflected = reflected_features(original)
    torch.testing.assert_close(reflected["template_unit_vector"], mirrored["template_unit_vector"])
    torch.testing.assert_close(reflected["ref_pos"], -original["ref_pos"])
    torch.testing.assert_close(reflected["d_lm"], -original["d_lm"])
    torch.testing.assert_close(mirrored["template_unit_vector"], direction * torch.tensor([1., 1., -1.]))
    for key in ("template_pseudo_beta_mask", "template_backbone_frame_mask", "template_unit_vector", "template_distogram"):
        assert not mirrored[key][:, 1].any()
        assert not mirrored[key][:, :, 1].any()


@pytest.mark.parametrize("inplace", [False, True])
def test_fixed_recycles_the_same_pair_features_as_joint_inference(monkeypatch, inplace):
    from types import SimpleNamespace

    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    protenix = pytest.importorskip("protenix.model.protenix")

    inputs = []

    def msa(features, z, s, **kwargs):
        assert not kwargs.get("full_depth")
        return z + 1

    def stack(s, z, **kwargs):
        assert kwargs.get("receptor") is None
        inputs.append(z.clone())
        return s, z + z.mean(dim=0)

    identity = torch.nn.Identity()
    template = torch.nn.Identity()
    template.n_blocks = 1
    template.forward = lambda features, z, **kwargs: features["template"]
    model = SimpleNamespace(
        training=False, train_confidence_only=False,
        configs=SimpleNamespace(triangle_multiplicative="torch", triangle_attention="torch"),
        input_embedder=lambda features, **kwargs: torch.zeros(4, 2),
        linear_no_bias_sinit=identity, linear_no_bias_zinit1=identity, linear_no_bias_zinit2=identity,
        linear_no_bias_token_bond=identity, relative_position_encoding=identity,
        layernorm_z_cycle=identity, linear_no_bias_z_cycle=identity, layernorm_s=identity, linear_no_bias_s=identity,
        msa_module=msa, pairformer_stack=stack, template_embedder=template,
    )
    features = {"relp": torch.zeros(4, 4, 2), "token_bonds": torch.zeros(4, 4)}
    forward = protenix.Protenix.get_pairformer_output
    features["template"] = torch.zeros_like(features["relp"])
    features["template"][0, 2] = 1
    expected = forward(model, features, N_cycle=3, inplace_safe=inplace)
    baseline = inputs.copy()
    inputs.clear()
    features["p2d_receptor_tokens"] = torch.tensor([0, 2])
    actual = forward(model, features, N_cycle=3, inplace_safe=inplace)
    torch.testing.assert_close(actual, expected)
    torch.testing.assert_close(inputs, baseline)
    assert len(inputs) == 3
    recycled = torch.zeros_like(features["relp"])
    for pair in inputs:
        torch.testing.assert_close(pair, recycled + features["template"] + 1)
        recycled = pair + pair.mean(dim=0)
