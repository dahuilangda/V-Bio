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
