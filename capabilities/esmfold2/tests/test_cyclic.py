import importlib.util
import unittest

import torch

from capabilities.esmfold2.cyclic import CyclicRelativePosition


@unittest.skipUnless(importlib.util.find_spec("esm"), "Requires the ESMFold2 runtime")
class CyclicPositionTest(unittest.TestCase):
    def test_only_ring_residue_bins_change(self):
        from esm.models.esmfold2.layers import ResIdxAsymIdSymIdEntityIdEncoding

        encoder = ResIdxAsymIdSymIdEntityIdEncoding(d_pair=139)
        with torch.no_grad():
            encoder.embed.weight.copy_(torch.eye(139))
        cyclic = CyclicRelativePosition(encoder, {1: 5})
        chain = torch.tensor([[0, 0, 0, 1, 1, 1, 1, 1, 1, 1]])
        residue = torch.tensor([[0, 1, 2, 0, 0, 0, 1, 2, 3, 4]])
        args = (residue, chain, torch.zeros_like(chain), chain, torch.arange(10)[None])
        baseline = encoder(*args)
        output = cyclic(*args)
        self.assertTrue(torch.equal(output[..., 66:], baseline[..., 66:]))
        self.assertTrue(torch.equal(output[:, :3], baseline[:, :3]))
        self.assertTrue(torch.equal(output[:, :, :3], baseline[:, :, :3]))
        self.assertEqual(output[0, 3, -1, :66].argmax().item(), 33)
        self.assertEqual(output[0, -1, 3, :66].argmax().item(), 31)
        self.assertTrue(torch.all(output[..., :66].sum(-1) == 1))
        self.assertTrue(torch.equal(cyclic(*args, rows=(2, 7)), output[:, 2:7]))
        self.assertTrue(torch.equal(encoder(*args), baseline))
