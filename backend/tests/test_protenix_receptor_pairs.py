from pathlib import Path

import pytest


@pytest.mark.parametrize("inplace", [False, True])
def test_receptor_pairs_follow_each_block_without_isolating_chains(monkeypatch, inplace):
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
        capture = pairformer.ReceptorPairs.capture
        reference = capture(z, target)
        original = reference.values.clone()
        expected = []
        pairs = original.clone()
        for block in stack.blocks:
            _, pairs = block(None, pairs, pair_mask=mask[target[:, None], target], inplace_safe=inplace)
            expected.append(pairs.clone())

        observed = []

        def record(block, args, result):
            if args[0] is not None:
                observed.append(capture(result[1], target).values)

        for block in stack.blocks:
            block.register_forward_hook(record)

        def run(single, pair):
            observed.clear()
            output = stack(single.clone(), pair.clone(), mask, inplace_safe=inplace, receptor=reference)
            assert len(observed) == len(expected)
            for actual, fixed in zip(observed, expected):
                torch.testing.assert_close(actual, fixed, rtol=0, atol=0)
            return output

        single, pair = run(s, z)
        recycled = z.clone()
        recycled[target[:, None], target] = 0
        rerun = run(s, recycled)
        torch.testing.assert_close(rerun[0], single)
        torch.testing.assert_close(rerun[1], pair)
        for source, destination in ((target, peptide), (peptide, target)):
            altered = s.clone()
            altered[source] = 0
            updated, _ = run(altered, z)
            assert not torch.allclose(updated[destination], single[destination])

        altered = z.clone()
        altered[peptide[:, None], peptide] = 0
        _, updated = run(s, altered)
        assert not torch.allclose(updated[peptide[:, None], target], pair[peptide[:, None], target])
        assert not torch.allclose(updated[target[:, None], peptide], pair[target[:, None], peptide])
        torch.testing.assert_close(reference.values, original, rtol=0, atol=0)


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
    original.update(p2d_flexible_tokens=torch.tensor([0, 2]), d_lm=torch.ones(1, 3))
    reflected = reflected_features(original)
    torch.testing.assert_close(reflected["template_unit_vector"], mirrored["template_unit_vector"])
    torch.testing.assert_close(reflected["ref_pos"], -original["ref_pos"])
    torch.testing.assert_close(reflected["d_lm"], -original["d_lm"])
    torch.testing.assert_close(mirrored["template_unit_vector"], direction * torch.tensor([1., 1., -1.]))
    for key in ("template_pseudo_beta_mask", "template_backbone_frame_mask", "template_unit_vector", "template_distogram"):
        assert not mirrored[key][:, 1].any()
        assert not mirrored[key][:, :, 1].any()


@pytest.mark.parametrize("cutoff, depth", [(0, 7), (3, 3), (16, 7)])
def test_receptor_msa_depth_respects_budget_and_preserves_recycle_sampling(monkeypatch, cutoff, depth):
    torch = pytest.importorskip("torch")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cpu":
        monkeypatch.setenv("LAYERNORM_TYPE", "torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    pairformer = pytest.importorskip("protenix.model.modules.pairformer")
    sample = pairformer.sample_msa_feature_dict_random_without_replacement
    observed = []

    def record(**kwargs):
        rows = sample(**kwargs)
        observed.append(rows["msa"][:, 0].clone())
        torch.testing.assert_close(rows["msa"].float(), rows["deletion_value"])
        return rows

    monkeypatch.setattr(pairformer, "sample_msa_feature_dict_random_without_replacement", record)
    with torch.random.fork_rng(), torch.no_grad():
        module = pairformer.MSAModule(
            n_blocks=1,
            c_m=16,
            c_z=32,
            c_s_inputs=16,
            msa_configs={"min_size": {"test": 1}, "sample_cutoff": {"test": cutoff}},
        ).eval().to(device)
        msa = torch.arange(7, device=device).unsqueeze(1).expand(7, 4)
        inputs = {"msa": msa, "has_deletion": msa.bool(), "deletion_value": msa.float()}
        z = torch.randn(4, 4, 32, device=device)
        s = torch.randn(4, 16, device=device)
        torch.manual_seed(13)
        module(inputs, z, s, None, full_depth=True)
        module(inputs, z, s, None)
        torch.manual_seed(13)
        module(inputs, z, s, None)
        module(inputs, z, s, None)
        assert observed[0].unique().numel() == depth
        torch.testing.assert_close(observed[1], observed[3])
        torch.testing.assert_close(module({}, z, s, None, full_depth=True), z)


@pytest.mark.parametrize("inplace", [False, True])
def test_full_msa_only_for_receptor_capture(monkeypatch, inplace):
    from types import SimpleNamespace

    torch = pytest.importorskip("torch")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "vendor" / "protenix-source"))
    protenix = pytest.importorskip("protenix.model.protenix")
    depths = []
    references = []

    def msa(features, z, s, *, full_depth, **kwargs):
        depths.append(full_depth)
        return z + len(depths)

    def stack(s, z, *, receptor, **kwargs):
        references.append(receptor)
        return s, z

    identity = torch.nn.Identity()
    template = torch.nn.Identity()
    template.n_blocks = 1
    template.forward = lambda features, z, **kwargs: torch.ones_like(z)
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
    forward(model, features, N_cycle=2, inplace_safe=inplace)
    assert depths == [False, False]
    assert references == [None, None]
    depths.clear()
    references.clear()
    features["p2d_receptor_tokens"] = torch.tensor([0, 2])
    forward(model, features, N_cycle=3, inplace_safe=inplace)
    assert depths == [True, False, False]
    assert references[0] is references[1] is references[2]
    torch.testing.assert_close(references[0].values, torch.full((2, 2, 2), 2.0))
