from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

import yaml
from rdkit import Chem

from backend.core.errors import UserInputError
from backend.runtime.backends import structure_backend
from backend.runtime.backends.af3 import Af3Backend
from backend.runtime.backends.base import CyclicMode
from backend.runtime.backends.request import PredictionRequest, with_cyclic_bonds
from backend.runtime.af3_cyclic import cyclic_chains
from backend.runtime.af3_adapter import build_af3_json, load_unpaired_msa, parse_yaml_for_af3
from backend.runtime.cyclic_peptide import build_cyclic_peptide
from backend.services.common_utils import ProteinMsaMode
from backend.tests.test_ccd_plan import StubCatalog, _register_predict_app

ROOT = Path(__file__).resolve().parents[2]

MODIFICATIONS = [
    {"position": 1, "ccd": "STT"},
    {"position": 2, "ccd": "HTR"},
    {"position": 6, "ccd": "MSO"},
    {"position": 8, "ccd": "HYPX"},
]
MOLECULES = [
    {"ccd": "STT", "smiles": "C[C@H]([C@H](N)C(=O)O)[C@@H](O)CO", "base_residue": "I"},
    {"ccd": "HTR", "smiles": "N[C@@H](Cc1c[nH]c2cc(O)ccc12)C(=O)O", "base_residue": "W"},
    {"ccd": "MSO", "smiles": "N[C@@H](CS=O)C(=O)O", "base_residue": "C"},
    {"ccd": "HYPX", "smiles": "O=C(O)[C@@H]1C[C@@H](O)CN1", "base_residue": "P"},
]


def cyclic_request(sequence: str = "IWGIGCNP", *, kind: str = "protein", chain="A", modifications=None, extra: str = ""):
    body = {"id": chain, "sequence": sequence, "cyclic": True}
    if modifications:
        body["modifications"] = modifications
    return yaml.safe_dump({"version": 1, "sequences": [{kind: body}], **({"constraints": yaml.safe_load(extra)} if extra else {})}, sort_keys=False)


def bond(request: PredictionRequest):
    return [(b.chain1, b.residue1, b.atom1, b.chain2, b.residue2, b.atom2) for b in request.bonds]


class CyclicModeTests(unittest.TestCase):
    def test_cyclic_chain_combines_dictionary_and_custom_residues(self):
        codes = ["MLE", "MVA", "BMT", "ABA", "SAR", "MLE", "MSO"]
        protein = {"sequence": "LVTAGLC", "modifications": [
            {"position": i, "ccd": code} for i, code in enumerate(codes, 1)
        ]}
        smiles, sizes = build_cyclic_peptide(protein, [MOLECULES[2]])
        mol = Chem.MolFromSmiles(smiles)
        self.assertEqual(mol.GetNumAtoms(), sum(sizes))
        self.assertEqual(sizes, [9, 8, 13, 6, 5, 9, 7])
        self.assertEqual(len(Chem.GetMolFrags(mol)), 1)
        self.assertEqual(mol.GetRingInfo().NumRings(), 1)

    def test_explicit_definition_overrides_dictionary(self):
        protein = {"sequence": "GLG", "modifications": [{"position": 2, "ccd": "MLE"}]}
        _, sizes = build_cyclic_peptide(protein, [{"ccd": "MLE", "smiles": "NCC(=O)O"}])
        self.assertEqual(sizes, [4, 4, 4])

    def test_unknown_ccd_is_not_replaced_by_base_residue(self):
        protein = {"sequence": "GLG", "modifications": [{"position": 2, "ccd": "UNKNOWN"}]}
        with self.assertRaisesRegex(UserInputError, "UNKNOWN"):
            build_cyclic_peptide(protein, [])

    def test_each_engine_declares_how_it_closes_a_ring(self):
        modes = {name: structure_backend(name).cyclic_mode for name in
                 ("boltz", "protenix", "esmfold2", "mol1", "alphafold3", "protenix2dock")}
        self.assertEqual(modes, {
            "boltz": CyclicMode.NATIVE,
            "protenix": CyclicMode.BOND,
            "protenix2dock": CyclicMode.BOND,
            "esmfold2": CyclicMode.BOND,
            "mol1": CyclicMode.BOND,
            "alphafold3": CyclicMode.BOND,
        })

    def test_native_engine_keeps_the_cyclic_flag(self):
        source = cyclic_request()
        self.assertEqual(structure_backend("boltz").resolve_cyclic(PredictionRequest.from_yaml(source)).source_yaml, source)

    def test_bond_engines_close_every_copy_of_the_chain(self):
        source = cyclic_request(chain=["A", "B"])
        for name in ("protenix", "esmfold2", "mol1", "alphafold3"):
            with self.subTest(name):
                prepared = structure_backend(name).resolve_cyclic(PredictionRequest.from_yaml(source))
                self.assertEqual(bond(prepared), [("A", 1, "N", "A", 8, "C"), ("B", 1, "N", "B", 8, "C")])
                self.assertNotIn("cyclic", prepared.source_yaml)

    def test_user_bonds_survive_next_to_the_closure_bond(self):
        source = cyclic_request(extra="- bond:\n    atom1: [A, 3, SG]\n    atom2: [A, 5, SG]\n")
        prepared = structure_backend("protenix").resolve_cyclic(PredictionRequest.from_yaml(source))
        self.assertEqual(bond(prepared)[:1], [("A", 3, "SG", "A", 5, "SG")])
        self.assertEqual(bond(prepared)[-1], ("A", 1, "N", "A", 8, "C"))

    def test_a_ring_needs_two_residues_and_a_chain_id(self):
        for source in (cyclic_request("W"), cyclic_request().replace("id: A\n", "id: ''\n")):
            with self.subTest(source=source), self.assertRaises(ValueError):
                structure_backend("protenix").resolve_cyclic(PredictionRequest.from_yaml(source))

    def test_only_protein_rings_are_closed_by_the_platform(self):
        source = cyclic_request("AUGCAUGC", kind="rna")
        for name in ("protenix", "esmfold2", "mol1", "alphafold3"):
            with self.subTest(name), self.assertRaisesRegex(UserInputError, "蛋白链"):
                structure_backend(name).resolve_cyclic(PredictionRequest.from_yaml(source))
        self.assertEqual(structure_backend("boltz").resolve_cyclic(PredictionRequest.from_yaml(source)).source_yaml, source)

    def test_input_without_cyclic_entities_is_untouched(self):
        source = "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: GAG\n"
        for name in ("boltz", "protenix", "alphafold3"):
            with self.subTest(name):
                self.assertEqual(structure_backend(name).resolve_cyclic(PredictionRequest.from_yaml(source)).source_yaml, source)

    def test_with_cyclic_bonds_replaces_the_flag_in_place(self):
        data = yaml.safe_load(cyclic_request(chain=["A", "B"]))
        with_cyclic_bonds(data)
        self.assertEqual([c["bond"]["atom2"] for c in data["constraints"]], [["A", 8, "C"], ["B", 8, "C"]])
        self.assertNotIn("cyclic", data["sequences"][0]["protein"])


class CompletedMoleculeTests(unittest.TestCase):
    def test_af3_keeps_modified_residues_on_the_protein(self):
        source = cyclic_request(modifications=MODIFICATIONS)
        prepared = structure_backend("alphafold3").resolve_cyclic(PredictionRequest.from_yaml(source), MOLECULES)
        document = build_af3_json(parse_yaml_for_af3(prepared.source_yaml), None, use_external_msa=False)
        protein = document["sequences"][0]["protein"]
        self.assertEqual(protein["sequence"], "IWGIGCNP")
        self.assertEqual(protein["modifications"], [
            {"ptmType": m["ccd"], "ptmPosition": m["position"]} for m in MODIFICATIONS
        ])
        self.assertEqual(cyclic_chains(document), {"A": 8})

    def test_residue_sizes_cover_every_heavy_atom_of_the_molecule_in_order(self):
        protein = {"sequence": "IWGIGCNP", "modifications": [{"position": 1, "ccd": "HTR"}]}
        smiles, sizes = build_cyclic_peptide(protein, [MOLECULES[1]])
        atoms = [a.GetSymbol() for a in Chem.MolFromSmiles(smiles).GetAtoms()]
        self.assertEqual(sizes, [15, 14, 4, 8, 4, 6, 8, 7])
        self.assertEqual(atoms[15:19], ["N", "C", "C", "C"])
        self.assertEqual(atoms[29:33], ["N", "C", "C", "O"])

    def test_platform_presets_are_reduced_to_molecules(self):
        protein = {"sequence": "GA", "modifications": [{"position": 2, "ccd": "NLE"}]}
        smiles, sizes = build_cyclic_peptide(protein, [])
        self.assertEqual(sizes, [4, 8])

    def test_af3_uses_presets_only_for_missing_residues(self):
        source = cyclic_request(modifications=[{"position": 1, "ccd": "DAL"}, {"position": 2, "ccd": "NLE"}])
        backend = Af3Backend()
        backend._catalog = StubCatalog({"DAL"})
        request = backend.resolve_cyclic(PredictionRequest.from_yaml(source))
        resolution = backend.ccd_resolution(request, {})
        self.assertEqual([m["ccd"] for m in resolution.molecules], ["NLE"])
        self.assertEqual(resolution.remap, {})

    def test_codes_without_a_structure_are_rejected(self):
        source = cyclic_request(modifications=[{"position": 3, "ccd": "ZZ999"}])
        with self.assertRaisesRegex(UserInputError, "ZZ999"):
            backend = Af3Backend()
            backend._catalog = StubCatalog({"ALA"})
            request = backend.resolve_cyclic(PredictionRequest.from_yaml(source))
            backend.ccd_resolution(request, {})

    def test_a_closed_chain_cannot_take_another_bond(self):
        source = cyclic_request(chain=["A", "B"], extra="- bond:\n    atom1: [A, 1, N]\n    atom2: [B, 2, CA]\n")
        with self.assertRaisesRegex(UserInputError, "其他共价键"):
            structure_backend("alphafold3").resolve_cyclic(PredictionRequest.from_yaml(source))

    def test_an_amidated_terminus_cannot_close_a_ring(self):
        amidated = [dict(MOLECULES[3], cTerminalAmidated=True, smiles="O=C(N)[C@@H]1C[C@@H](O)CN1")]
        source = cyclic_request(modifications=[{"position": 8, "ccd": "HYPX"}])
        with self.assertRaisesRegex(ValueError, "环肽"):
            structure_backend("alphafold3").resolve_cyclic(PredictionRequest.from_yaml(source), amidated)
        with self.assertRaisesRegex(ValueError, "环肽"):
            structure_backend("protenix").resolve_cyclic(PredictionRequest.from_yaml(source), amidated)


class SubmitTests(unittest.TestCase):
    def test_every_engine_accepts_a_cyclic_peptide_with_non_natural_residues(self):
        app, predict_task = _register_predict_app()
        sequences = [{"protein": {"id": "A", "sequence": "IWGIGCNP", "cyclic": True, "modifications": [
            {"position": m["position"], "ccd": m["ccd"]} for m in MODIFICATIONS]}}]
        for name in ("boltz", "protenix", "esmfold2", "mol1", "alphafold3"):
            with self.subTest(name):
                data = {
                    "backend": name, "workflow": "prediction", "use_msa_server": "false",
                    "yaml_file": (io.BytesIO(yaml.safe_dump({"sequences": sequences}).encode()), "input.yaml"),
                    "custom_ccd_molecules": json.dumps(MOLECULES),
                }
                response = app.test_client().post("/predict", data=data, content_type="multipart/form-data")
                self.assertEqual(response.status_code, 202, response.get_json())

    def test_unsupported_input_is_rejected_before_queueing(self):
        app, predict_task = _register_predict_app()
        cases = [
            ("protenix", {"sequences": [{"rna": {"id": "A", "sequence": "AUGCAUGC", "cyclic": True}}]}),
            ("alphafold3", {"sequences": [{"protein": {"id": "A", "sequence": "GAGGAG"}}],
                            "constraints": [{"pocket": {"binder": "A", "contacts": [["A", 1]]}}]}),
            ("mol1", {"sequences": [{"protein": {"id": "A", "sequence": "GAG"}}],
                      "constraints": [{"bond": {"atom1": ["A", 1, "CA"], "atom2": ["Z", 1, "CA"]}}]}),
        ]
        for name, payload in cases:
            with self.subTest(name, payload=payload):
                data = {
                    "backend": name, "workflow": "prediction", "use_msa_server": "false",
                    "yaml_file": (io.BytesIO(yaml.safe_dump(payload).encode()), "input.yaml"),
                }
                response = app.test_client().post("/predict", data=data, content_type="multipart/form-data")
                self.assertEqual(response.status_code, 400, response.get_json())
                self.assertEqual(response.get_json()["backend"], name)
        predict_task.apply_async.assert_not_called()


class Af3InputTests(unittest.TestCase):
    def test_only_head_to_tail_bonds_enable_cyclic_features(self):
        document = {
            "sequences": [{"protein": {"id": ["A", "B"], "sequence": "AGGC"}}],
            "bondedAtomPairs": [
                [["A", 4, "C"], ["A", 1, "N"]],
                [["A", 1, "N"], ["B", 4, "C"]],
                [["B", 1, "N"], ["B", 3, "C"]],
                [["B", 1, "N"], ["B", 4, "SG"]],
            ],
        }
        self.assertEqual(cyclic_chains(document), {"A": 4})

    def test_a_completed_molecule_is_accepted_without_protein_chains(self):
        source = "version: 1\nsequences:\n  - ligand:\n      id: A\n      smiles: C1CCCCC1\n"
        prep = parse_yaml_for_af3(source)
        self.assertEqual(prep.proteins, [])
        self.assertEqual(len(prep.other_molecules), 1)

    def test_an_empty_input_is_still_rejected(self):
        with self.assertRaisesRegex(ValueError, "non-empty sequences list"):
            parse_yaml_for_af3("version: 1\nsequences: []\n")

    def test_a_chain_without_msa_gets_the_query_alone(self):
        prep = parse_yaml_for_af3("version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: GAG\n      msa: empty\n")
        self.assertEqual(prep.chain_id_to_msa_mode, {"A": ProteinMsaMode.DISABLED})
        self.assertEqual(load_unpaired_msa(prep, {}), [">query\nGAG\n"])


class Mol1JobTests(unittest.TestCase):
    def test_cyclic_chains_reach_mol1_as_a_head_to_tail_bond(self):
        spec = importlib.util.spec_from_file_location("mol1_predict", ROOT / "capabilities" / "mol1" / "mol1_predict.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.yaml"
            path.write_text(cyclic_request())
            job = module.yaml_to_mol_jobs(path)[0]
        self.assertEqual(job["covalent_bonds"], [{
            "entity1": "1", "copy1": 1, "position1": "1", "atom1": "N",
            "entity2": "1", "copy2": 1, "position2": "8", "atom2": "C",
        }])
        self.assertNotIn("cyclic", job["sequences"][0]["proteinChain"])


if __name__ == "__main__":
    unittest.main()
