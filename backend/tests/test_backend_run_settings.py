from __future__ import annotations

import unittest

import yaml

from backend.runtime.backends import structure_backend


def _document(msa: str | None) -> str:
    protein = {"id": "A", "sequence": "ACDEFGHIK"}
    if msa is not None:
        protein["msa"] = msa
    return yaml.safe_dump({"sequences": [{"protein": protein}]})


class BackendRunSettingsTests(unittest.TestCase):
    def test_each_engine_declares_the_seed_it_runs_with(self):
        seeds = {name: structure_backend(name).default_seed
                 for name in ("boltz", "alphafold3", "mol1", "esmfold2", "protenix", "protenix2dock", "nesso")}
        self.assertEqual(seeds, {"boltz": 101, "alphafold3": 101, "mol1": 101, "esmfold2": 101,
                                 "protenix": 42, "protenix2dock": 42, "nesso": 42})
        boltz = structure_backend("boltz")
        self.assertEqual((boltz.resolve_seed(None), boltz.resolve_seed(7)), (101, 7))

    def test_msa_mode_label_follows_the_engine_and_the_document(self):
        boltz = structure_backend("boltz")
        self.assertEqual(boltz.msa_mode_label(_document("empty"), "env"), "none")
        self.assertEqual(boltz.msa_mode_label(_document("/work/A_msa.a3m"), "auto"), "provided")
        self.assertEqual(boltz.msa_mode_label(_document(None), "auto"), "auto")
        self.assertEqual(boltz.msa_mode_label(_document(None), "env"), "env")
        self.assertEqual(boltz.msa_mode_label(_document(None), "none"), "none")
        self.assertEqual(structure_backend("esmfold2").msa_mode_label(_document(None), "env"), "none")


if __name__ == "__main__":
    unittest.main()
