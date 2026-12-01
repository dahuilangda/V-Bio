from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import yaml
from unittest import mock

from backend.runtime.af3_adapter import build_af3_json, load_unpaired_msa, parse_yaml_for_af3
from backend.runtime.protenix_adapter import (
    apply_protein_msa_paths,
    parse_yaml_for_protenix,
)
from backend.runtime.msa_pipeline import (
    MSA_CACHE_CONFIG,
    build_alignments,
    get_sequence_hash,
    with_alignment_paths,
)
from backend.services.common_utils import (
    ProteinMsaMode,
    classify_protein_msa,
    extract_protein_msa_policies,
)


_DISABLED_MSA_YAML = """\
version: 1
sequences:
  - protein:
      id: A
      sequence: ACDEFG
      msa: empty
"""

_MIXED_MSA_YAML = """\
version: 1
sequences:
  - protein:
      id: A
      sequence: ACDEFG
      msa: empty
  - protein:
      id: B
      sequence: ACDEFG
"""

_EXTERNAL_MSA_YAML = """\
version: 1
sequences:
  - protein:
      id: A
      sequence: ACDEFG
"""

_MULTI_TYPE_YAML = """\
version: 1
sequences:
  - protein:
      id: P
      sequence: ACDEFG
  - dna:
      id: D
      sequence: ACGT
  - rna:
      id: R
      sequence: ACGU
  - ligand:
      id: L
      smiles: CCO
"""


class ProteinMsaPolicyTests(unittest.TestCase):
    def test_policy_classification_is_explicit(self) -> None:
        policies = extract_protein_msa_policies(_MIXED_MSA_YAML)

        self.assertEqual(
            [policy.mode for policy in policies],
            [ProteinMsaMode.DISABLED, ProteinMsaMode.EXTERNAL],
        )
        self.assertIs(classify_protein_msa(True), ProteinMsaMode.EXTERNAL)
        self.assertIs(classify_protein_msa(False), ProteinMsaMode.DISABLED)
        self.assertIs(classify_protein_msa("input.a3m"), ProteinMsaMode.PROVIDED)

    @mock.patch("backend.runtime.msa_pipeline.request_msa_from_server",
                return_value={"a3m_content": ">B\nACDEFG\n"})
    def test_af3_keeps_different_msa_policies_as_separate_entities(self, request_msa) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, \
                mock.patch.dict(MSA_CACHE_CONFIG, {"enable_cache": False}):
            prep = parse_yaml_for_af3(_MIXED_MSA_YAML)
            unpaired_msa = load_unpaired_msa(prep, build_alignments(_MIXED_MSA_YAML, temp_dir).paths)
            payload = build_af3_json(prep, unpaired_msa)

        proteins = {
            tuple(entry["protein"]["id"]): entry["protein"]
            for entry in payload["sequences"]
            if "protein" in entry
        }
        self.assertEqual(set(proteins), {("A",), ("B",)})
        self.assertEqual(proteins[("A",)]["unpairedMsa"], ">query\nACDEFG\n")
        self.assertEqual(proteins[("A",)]["pairedMsa"], "")
        self.assertIn("ACDEFG", proteins[("B",)]["unpairedMsa"])

    @mock.patch("backend.runtime.msa_pipeline.request_msa_from_server",
                return_value={"a3m_content": ">P\nACDEFG\n"})
    def test_af3_msa_collection_uses_the_protein_policy_domain(self, request_msa) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, \
                mock.patch.dict(MSA_CACHE_CONFIG, {"enable_cache": False}):
            prep = parse_yaml_for_af3(_MULTI_TYPE_YAML)
            bundle = build_alignments(_MULTI_TYPE_YAML, temp_dir)

        self.assertEqual(set(prep.chain_id_to_sequence), {"P", "D", "R", "L"})
        self.assertEqual(set(prep.chain_id_to_msa_mode), {"P"})
        self.assertEqual(set(bundle.paths), {"P"})
        request_msa.assert_called_once()

    @mock.patch("backend.runtime.msa_pipeline.request_msa_from_server")
    def test_disabled_msa_does_not_call_the_server(self, request_msa: mock.Mock) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            bundle = build_alignments(_DISABLED_MSA_YAML, temp_dir)
            self.assertEqual((bundle.paths, bundle.fetched), ({}, False))
            self.assertEqual(list(Path(temp_dir).iterdir()), [])

        request_msa.assert_not_called()

    @mock.patch("backend.runtime.msa_pipeline.request_msa_from_server",
                return_value={"a3m_content": ">A\nACDEFG\n"})
    def test_fetched_alignments_are_cached_by_sequence_and_search_tier(self, request_msa: mock.Mock) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            cache_dir = Path(temp_dir) / "cache"
            config = {"enable_cache": True, "cache_dir": str(cache_dir)}
            with mock.patch.dict(MSA_CACHE_CONFIG, config, clear=False):
                for msa_mode in ("uniref", "env"):
                    work_dir = Path(temp_dir) / msa_mode
                    work_dir.mkdir()
                    build_alignments(_EXTERNAL_MSA_YAML, str(work_dir), msa_mode=msa_mode)

            stem = f"msa_{get_sequence_hash('ACDEFG')}"
            self.assertEqual((cache_dir / f"{stem}_uniref.a3m").read_text(), ">A\nACDEFG\n")
            self.assertEqual((cache_dir / f"{stem}.a3m").read_text(), ">A\nACDEFG\n")
            self.assertEqual(
                [call.kwargs["msa_mode"] for call in request_msa.call_args_list], ["uniref", "env"])

            again = Path(temp_dir) / "again"
            again.mkdir()
            with mock.patch.dict(MSA_CACHE_CONFIG, config, clear=False):
                build_alignments(_EXTERNAL_MSA_YAML, str(again), msa_mode="uniref")
            self.assertEqual(request_msa.call_count, 2)

    def test_provided_alignments_resolve_against_the_work_dir(self) -> None:
        provided = "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: ACDEFG\n      msa: given.a3m\n"
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(FileNotFoundError, "given.a3m"):
                build_alignments(provided, temp_dir)
            (Path(temp_dir) / "given.a3m").write_text(">A\nACDEFG\n")

            bundle = build_alignments(provided, temp_dir)

        self.assertEqual(bundle.paths, {"A": Path(temp_dir) / "given.a3m"})
        self.assertFalse(bundle.fetched)

    def test_external_chains_are_written_into_the_document(self) -> None:
        from backend.runtime.backends import structure_backend
        from backend.runtime.backends.request import PredictionRequest
        from backend.runtime.msa_pipeline import AlignmentBundle

        alignments = AlignmentBundle(paths={"B": Path("/msa/B_msa.a3m")}, fetched=True)
        document = with_alignment_paths(_MIXED_MSA_YAML, alignments)

        self.assertEqual(
            [item["protein"]["msa"] for item in yaml.safe_load(document)["sequences"]],
            ["empty", "/msa/B_msa.a3m"])

        request = PredictionRequest.from_yaml(_MIXED_MSA_YAML)
        prepared = structure_backend("boltz").prepare(request, [], None, alignments)
        self.assertEqual(prepared.alignments, alignments)
        self.assertIs(structure_backend("protenix").prepare(request, [], None, alignments).source_yaml,
                      _MIXED_MSA_YAML)

    def test_an_engine_without_msa_rejects_alignments(self) -> None:
        from backend.core.errors import UserInputError
        from backend.runtime.backends import structure_backend
        from backend.runtime.backends.request import PredictionRequest
        from backend.runtime.msa_pipeline import AlignmentBundle

        request = PredictionRequest.from_yaml(_EXTERNAL_MSA_YAML)
        alignments = AlignmentBundle(paths={"A": Path("/msa/A_msa.a3m")}, fetched=True)
        with self.assertRaisesRegex(UserInputError, "不支持 MSA"):
            structure_backend("esmfold2").prepare(request, [], None, alignments)

    def test_protenix_assigns_msa_only_to_enabled_entities(self) -> None:
        prep = parse_yaml_for_protenix(_MIXED_MSA_YAML)

        assigned = apply_protein_msa_paths(
            prep,
            {"B": "/workspace/msa/B.a3m"},
            disabled_msa_path="/workspace/msa/disabled.a3m",
        )

        protein_entries = [
            entry["proteinChain"]
            for entry in prep.payload[0]["sequences"]
            if "proteinChain" in entry
        ]
        self.assertEqual(assigned, 1)
        self.assertEqual(
            protein_entries[0]["unpairedMsaPath"],
            "/workspace/msa/disabled.a3m",
        )
        self.assertEqual(
            protein_entries[1]["unpairedMsaPath"],
            "/workspace/msa/B.a3m",
        )


if __name__ == "__main__":
    unittest.main()
