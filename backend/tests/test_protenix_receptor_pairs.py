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
    from protenix.tfg.induced_fit import condition_reference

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
    torch.testing.assert_close(mirrored["template_unit_vector"], direction * torch.tensor([1., 1., -1.]))
    for key in ("template_pseudo_beta_mask", "template_backbone_frame_mask", "template_unit_vector", "template_distogram"):
        assert not mirrored[key][:, 1].any()
        assert not mirrored[key][:, :, 1].any()
