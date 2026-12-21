import importlib.util
import os
import unittest
from pathlib import Path


@unittest.skipUnless(importlib.util.find_spec("boltz") and os.getenv("BOLTZ_CACHE"), "Requires the Boltz runtime")
class PolymerGroupTest(unittest.TestCase):
    def test_same_sequence_with_distinct_chemistry(self):
        from boltz.data.parse.schema import parse_boltz_schema

        base = {"sequence": "ALGA", "msa": "empty"}
        mods = [{"position": 2, "ccd": "MLE"}, {"position": 1, "ccd": "DAL"}]
        chains = [
            dict(base, id="A"),
            dict(base, id="B", cyclic=True),
            dict(base, id="C", modifications=mods),
            dict(base, id="D", modifications=mods, cyclic=True),
            dict(base, id="E", modifications=mods[::-1], cyclic=True),
        ]
        for order in (chains, chains[::-1]):
            schema = {"version": 1, "sequences": [{"protein": c} for c in order]}
            target = parse_boltz_schema("groups", schema, {}, Path(os.environ["BOLTZ_CACHE"]) / "mols", True)
            structure = target.structure
            entities = {}
            for chain in structure.chains:
                name = chain["name"]
                entities[name] = chain["entity_id"]
                start = chain["res_idx"]
                residues = structure.residues["name"][start:start + 4].tolist()
                self.assertEqual(residues[:2], ["DAL", "MLE"] if name in "CDE" else ["ALA", "LEU"])
                self.assertEqual(chain["cyclic_period"], 4 if name in "BDE" else 0)
            self.assertEqual(len(set(entities.values())), 4)
            self.assertEqual(entities["D"], entities["E"])
