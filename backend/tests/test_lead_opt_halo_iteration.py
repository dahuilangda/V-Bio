"""Two-round run of the HALO small-molecule design loop on CPU.

The prior is trained in-test on a small combinatorial library, so the loop
(propose, filter, oracle scoring, surrogate, GRPO update) runs end to end
without platform assets.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "capabilities"))

_PROTEIN = """\
ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00 50.00           C
ATOM      2  CA  GLY A   2       3.800   0.000   0.000  1.00 50.00           C
ATOM      3  CA  SER A   3       7.600   0.000   0.000  1.00 50.00           C
ATOM      4  CA  VAL A   4      11.400   0.000   0.000  1.00 50.00           C
ATOM      5  CA  LEU A   5      15.200   0.000   0.000  1.00 50.00           C
ATOM      6  CA  PHE A   6      19.000   0.000   0.000  1.00 50.00           C
ATOM      7  CA  GLY A   7      22.800   0.000   0.000  1.00 50.00           C
ATOM      8  CA  ALA A   8      26.600   0.000   0.000  1.00 50.00           C
END
"""
_LEFT = ("c1ccc({})cc1", "c1ccc({})nc1", "c1cc({})cs1")
_LINKS = ("NC(=O)", "C(=O)N", "O", "CN", "NC(=O)N", "C(=O)NC", "S(=O)(=O)N", "CCN", "N(C)C")
_SUBS = ("", "F", "Cl", "C", "OC", "CF3", "CO", "C(F)(F)F")
_SAFE_ALPHABET = "0123456789" + "".join(chr(c) for c in range(65, 91)) + "cnops" + "()=#-/@[]+.\\%lrb"
_META = {"model": "gpt2", "tokenizer": "digitbpe", "d_model": 64, "n_layers": 2, "n_heads": 4, "max_len": 192}


def _halo_assets() -> Path:
    from backend.runtime.storage import task_storage

    return task_storage().assets.capability("halo")


def _train_tiny_prior(name: str = "tiny") -> Path:
    import torch

    from halo.generate.gpt2_prior import GPT2Prior, pretrain_gpt2
    from halo.generate.safe_prior import SPECIALS, DigitBPEVocab
    from halo.generate.safe_tasks import safe_encode_robust

    strings = list(dict.fromkeys(s for s in (
        safe_encode_robust(f"{ring.format(link + 'c2ccc(' + sub + ')cc2')}")
        for ring in _LEFT for link in _LINKS for sub in _SUBS) if s))
    torch.manual_seed(0)
    vocab = DigitBPEVocab([*SPECIALS, *_SAFE_ALPHABET])
    prior = GPT2Prior(vocab, d_model=_META["d_model"], n_layers=_META["n_layers"], n_heads=_META["n_heads"],
                      max_len=_META["max_len"])
    pretrain_gpt2(prior, strings + ["<cont>" + s for s in strings], strings[:20], vocab, epochs=40,
                  batch_size=16, lr=1e-3, device="cpu", log=lambda *_: None)
    prior_dir = _halo_assets() / name
    prior_dir.mkdir(parents=True)
    torch.save(prior.state_dict(), prior_dir / "prior.pt")
    torch.save(prior.state_dict(), prior_dir / "agent.pt")
    vocab.save(prior_dir / "digit_bpe_tokens.json")
    (prior_dir / "model_meta.json").write_text(json.dumps(_META))
    return prior_dir


class HaloAssetTests(unittest.TestCase):
    def test_priors_resolve_under_the_capability_asset_dir(self):
        from halo import vbio_runner

        assets = _halo_assets()
        (assets / "prior_mv_rag2").mkdir(parents=True)
        (assets / "prior_mv_rag2" / "prior.pt").write_bytes(b"")
        (assets / "custom").mkdir()
        (assets / "custom" / "prior.pt").write_bytes(b"")

        self.assertEqual(vbio_runner._resolve_prior_dir(None), assets / "prior_mv_rag2")
        self.assertEqual(vbio_runner._resolve_prior_dir("custom"), assets / "custom")
        self.assertEqual(vbio_runner._resolve_prior_dir(str(assets / "custom")), assets / "custom")

    def test_a_missing_prior_names_the_asset_dir(self):
        from halo import vbio_runner

        with self.assertRaisesRegex(FileNotFoundError, "prior_mv_rag2"):
            vbio_runner._resolve_prior_dir(None)

    def test_novelty_index_reads_the_asset_corpus(self):
        import numpy as np
        from halo.score import novelty_index

        assets = _halo_assets()
        assets.mkdir(parents=True)
        fingerprint = np.zeros((2, 256), dtype=np.uint8)
        fingerprint[0, :16] = 1
        np.savez(assets / "chembl36_corpus.fp2048.npz", fps=fingerprint,
                 smiles=np.array(["CCO", "c1ccccc1"]))
        (assets / "chembl36_safe.smi").write_text("CCO\n")

        index = novelty_index.load(assets)

        self.assertTrue(index.is_known("c1ccccc1"))
        self.assertEqual(index.novelty("CCO"), 0.0)
        self.assertFalse(index.is_known("CCCC"))
        self.assertEqual(index.novelty("CCCC"), 1.0 - index.max_tanimoto("CCCC"))

    def test_novelty_index_is_absent_without_an_asset_dir_or_corpus(self):
        from halo.score import novelty_index

        self.assertIsNone(novelty_index.load(None))
        self.assertIsNone(novelty_index.load(_halo_assets()))


class HaloIterationLoopTests(unittest.TestCase):
    def test_two_round_rl_loop_with_progress_events(self):
        import tempfile

        from halo.vbio_runner import run_halo_optimization

        _train_tiny_prior()
        events: list[dict] = []
        with tempfile.TemporaryDirectory(prefix="halo_loop_") as tmp:
            root = Path(tmp)
            protein = root / "target.pdb"
            protein.write_text(_PROTEIN)
            run_dir = root / "run"

            summary = run_halo_optimization(
                {
                    "mode": "fragment",
                    "protein_path": str(protein),
                    "reference_smiles": "c1ccccc1",
                    "backend": "protenix2dock",
                    "rounds": 2,
                    "budget_per_round": 4,
                    "n_agent_samples": 6,
                    "seed": 7,
                    "mock_oracle": True,
                    "prior_dir": "tiny",
                },
                run_dir,
                progress_cb=events.append,
                log=lambda *_: None,
            )

            # The loop really iterated: both rounds landed in rounds.jsonl.
            rounds_log = [json.loads(line) for line in (run_dir / "rounds.jsonl").read_text().splitlines() if line.strip()]
            self.assertEqual([entry["round"] for entry in rounds_log], [1, 2])
            # The pretrained agent was updated by RL in both rounds.
            for entry in rounds_log:
                self.assertGreater(int(entry["oracle_calls"]), 0)

            self.assertEqual(summary["rounds_completed"], 2)
            self.assertEqual(summary["total_rounds"], 2)
            self.assertEqual(len(summary["rounds_log"]), 2)
            self.assertTrue((run_dir / "candidates.csv").exists())
            self.assertEqual(json.loads((run_dir / "config.json").read_text())["asset_dir"], str(_halo_assets()))

            # Peptide-style progress streamed: scoring phase + round events + done.
            stages = [event["stage"] for event in events]
            self.assertIn("init", stages)
            self.assertIn("loop", stages)
            self.assertEqual(stages.count("scoring"), 2)
            self.assertIn("done", stages)
            round_events = [event for event in events if event["stage"] == "round"]
            self.assertEqual([event["round"] for event in round_events], [1, 2])
            for event in round_events:
                self.assertEqual(event["total_rounds"], 2)
                self.assertIn("top_candidates", event)
                self.assertIn("stats", event)


if __name__ == "__main__":
    unittest.main()
