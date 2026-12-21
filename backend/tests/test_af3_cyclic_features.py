import importlib.util
import json
import unittest


@unittest.skipUnless(
    importlib.util.find_spec("alphafold3") and importlib.util.find_spec("alphafold3.cpp"),
    "Requires the AF3 runtime",
)
class CyclicFeaturesTest(unittest.TestCase):
    def test_modified_ring_and_linear_chain(self):
        from alphafold3.common import folding_input
        from alphafold3.constants import chemical_components
        from alphafold3.data import featurisation
        from alphafold3.model import feat_batch
        from alphafold3.model.diffusion import featurization

        from backend.runtime.af3_cyclic import cyclic_chains, install

        protein = {"sequence": "AGGA", "unpairedMsa": "", "pairedMsa": "", "templates": []}
        document = {
            "name": "cyclic",
            "dialect": "alphafold3",
            "version": 1,
            "modelSeeds": [1],
            "sequences": [
                {"protein": dict(protein, id="A")},
                {"protein": dict(protein, id="B", modifications=[{"ptmType": "DAL", "ptmPosition": 1}])},
            ],
            "bondedAtomPairs": [[["B", 1, "N"], ["B", 4, "C"]]],
        }
        install(cyclic_chains(document))
        fold = folding_input.Input.from_json(json.dumps(document))
        data, = featurisation.featurise_input(fold, chemical_components.cached_ccd(), buckets=None)
        batch = feat_batch.Batch.from_data_dict(data)
        output = batch.convert_model_output
        layout = output.flat_output_layout
        self.assertEqual(layout.chain_id[layout.atom_name == "OXT"].tolist(), ["A"])
        self.assertEqual(len(output.empty_output_struc.bonds), 1)
        bonds = batch.polymer_ligand_bond_info.tokens_to_polymer_ligand_bonds
        self.assertTrue(bonds.gather_mask[0].all())
        first, last = bonds.gather_idxs[0]
        self.assertEqual(output.token_atoms_layout.atom_name[first, 0], "N")
        relative = featurization.create_relative_encoding(batch.token_features, 8, 2)
        offsets = relative[..., :18].argmax(-1) - 8
        self.assertEqual(int(offsets[first, last]), 1)
        self.assertEqual(int(offsets[last, first]), -1)
        self.assertEqual(int(offsets[0, 3]), -3)
        self.assertEqual(int(offsets[0, last]), 9)
