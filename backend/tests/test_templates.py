from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

import pytest
import yaml

from backend.core.errors import UserInputError
from backend.runtime.backends import structure_backend
from backend.runtime.backends.request import PredictionRequest
from backend.runtime.constraints_pipeline import remap_constraints_by_template_alignment
from backend.runtime.templates import build_templates, with_document_templates

_PDB_OFFSET = """\
ATOM      1  N   ASN A 241      11.104  13.207   9.551  1.00 20.00           N
ATOM      2  CA  ASN A 241      12.560  13.207   9.551  1.00 20.00           C
ATOM      3  C   ASN A 241      13.020  14.650   9.551  1.00 20.00           C
ATOM      4  O   ASN A 241      12.300  15.600   9.551  1.00 20.00           O
ATOM      5  N   GLY A 242      14.300  14.800   9.551  1.00 20.00           N
ATOM      6  CA  GLY A 242      14.900  16.120   9.551  1.00 20.00           C
ATOM      7  C   GLY A 242      16.410  16.050   9.551  1.00 20.00           C
ATOM      8  O   GLY A 242      17.020  15.000   9.551  1.00 20.00           O
TER
END
"""
def _pdb_chain(chain: str, residues: tuple[str, str]) -> str:
    text = _PDB_OFFSET.replace("ASN A 241", f"{residues[0]} A 241").replace("GLY A 242", f"{residues[1]} A 242")
    return text.replace(" A 241", f" {chain} 241").replace(" A 242", f" {chain} 242").replace("END\n", "")


_PDB_CHAINS_AB = _pdb_chain("A", ("ASN", "GLY")) + _pdb_chain("B", ("ALA", "VAL")) + "END\n"
_PDB_CHAINS_CD = _pdb_chain("C", ("ASN", "GLY")) + _pdb_chain("D", ("ALA", "VAL")) + "END\n"
_TWO_TARGETS = ("version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: NG\n"
                "  - protein:\n      id: B\n      sequence: AV\n")
_DOCUMENT = "version: 1\nsequences:\n  - protein:\n      id: T\n      sequence: NG\n"


def _upload(name="template.pdb", targets=("T",), content=_PDB_OFFSET, **extra):
    return {"file_name": name, "format": "pdb", "target_chain_ids": list(targets),
            "content_base64": base64.b64encode(content.encode()).decode(), **extra}


def test_an_upload_becomes_one_payload_and_one_document_entry(tmp_path):
    document, bundle = build_templates(_DOCUMENT, [_upload()], str(tmp_path))

    assert "templates" not in yaml.safe_load(document)
    payload = bundle.payloads[0]
    assert (payload["target_chain_ids"], payload["template_chain_id"]) == (["T"], "A")
    assert (payload["queryIndices"], payload["templateIndices"]) == ([0, 1], [0, 1])
    assert "_atom_site.label_seq_id" in payload["mmcif"]
    assert Path(payload["cif_path"]).is_file() and Path(payload["author_path"]).is_file()
    assert bundle.document == [{"cif": payload["cif_path"], "author_pdb": payload["author_path"],
                                "chain_id": ["T"]}]


def test_a_declared_entry_names_the_targets_of_its_upload(tmp_path):
    declared = _DOCUMENT + "templates:\n  - pdb: template.pdb\n    chain_id: T\n"
    upload = _upload()
    del upload["target_chain_ids"]

    _, bundle = build_templates(declared, [upload], str(tmp_path))

    assert [payload["target_chain_ids"] for payload in bundle.payloads] == [["T"]]
    assert bundle.document[0]["chain_id"] == ["T"]


def test_a_declared_file_on_disk_keeps_its_entry_and_is_aligned(tmp_path):
    source = tmp_path / "source.pdb"
    source.write_text(_PDB_OFFSET)
    declared = _DOCUMENT + f"templates:\n  - pdb: {source.name}\n    chain_id: T\n"

    document, bundle = build_templates(declared, [], str(tmp_path))

    assert bundle.document == [{"pdb": str(source), "chain_id": "T"}]
    assert bundle.payloads[0]["author_path"] == str(source)
    assert bundle.payloads[0]["queryIndices"] == [0, 1]


def test_a_declared_file_that_exists_nowhere_fails(tmp_path):
    declared = _DOCUMENT + "templates:\n  - cif: missing.cif\n    chain_id: T\n"

    with pytest.raises(FileNotFoundError, match="missing.cif"):
        build_templates(declared, [], str(tmp_path))


def test_a_structure_without_protein_fails(tmp_path):
    het_only = "HETATM    1  O   HOH A 241      11.104  13.207   9.551  1.00 20.00           O\nEND\n"
    with pytest.raises(ValueError, match="未解析出蛋白链"):
        build_templates(_DOCUMENT, [_upload(content=het_only)], str(tmp_path))


def test_waters_are_not_counted_as_template_residues(tmp_path):
    from backend.runtime.templates import _extract_chain_sequences_from_pdb_text

    water = "HETATM    9  O   HOH A 300      11.104  13.207   9.551  1.00 20.00           O\n"
    assert _extract_chain_sequences_from_pdb_text(_PDB_OFFSET + water) == ({"A": "NG"}, "A")


@pytest.mark.parametrize("targets, message", [((), "未指定目标链"), (("Z",), "不在输入的蛋白序列中")])
def test_targets_must_name_an_input_protein_chain(tmp_path, targets, message):
    with pytest.raises(ValueError, match=message):
        build_templates(_DOCUMENT, [_upload(targets=targets)], str(tmp_path))


def test_a_target_without_sequence_takes_it_from_the_template(tmp_path):
    document, bundle = build_templates(
        "version: 1\nsequences:\n  - protein:\n      id: T\n", [_upload()], str(tmp_path))

    assert yaml.safe_load(document)["sequences"][0]["protein"]["sequence"] == "NG"
    assert bundle.payloads[0]["queryIndices"] == [0, 1]


def test_targets_with_different_sequences_each_take_their_own_template_chain(tmp_path):
    upload = _upload(content=_PDB_CHAINS_AB, targets=("A", "B"), template_chain_id=["A", "B"])

    _, bundle = build_templates(_TWO_TARGETS, [upload], str(tmp_path))

    assert [(payload["target_chain_ids"], payload["template_chain_id"], payload["queryIndices"], payload["templateIndices"])
            for payload in bundle.payloads] == [(["A"], "A", [0, 1], [0, 1]), (["B"], "B", [0, 1], [0, 1])]
    assert bundle.document == [{"cif": bundle.payloads[0]["cif_path"], "author_pdb": bundle.payloads[0]["author_path"],
                                "chain_id": ["A", "B"]}]


def test_template_chains_listed_for_several_targets_pair_up_in_order(tmp_path):
    upload = _upload(content=_PDB_CHAINS_CD, targets=("A", "B"), template_chain_id=["C", "D"])

    _, bundle = build_templates(_TWO_TARGETS, [upload], str(tmp_path))

    assert [(payload["target_chain_ids"], payload["template_chain_id"], payload["templateSequence"])
            for payload in bundle.payloads] == [(["A"], "C", "NG"), (["B"], "D", "AV")]


def test_a_single_named_template_chain_serves_every_target(tmp_path):
    upload = _upload(content=_PDB_CHAINS_CD, targets=("A", "B"), template_chain_id="C")

    _, bundle = build_templates(_TWO_TARGETS, [upload], str(tmp_path))

    assert [(payload["target_chain_ids"], payload["template_chain_id"]) for payload in bundle.payloads] == [
        (["A"], "C"), (["B"], "C")]


def test_template_chain_ids_survive_the_submission_metadata_as_a_list():
    from backend.services.common_utils import extract_template_meta_from_yaml

    document = ("templates:\n"
                "  - cif: a.cif\n    chain_id: [A, B]\n    template_id: [C, D]\n"
                "  - pdb: b.pdb\n    chain_id: A\n    template_id: E\n"
                "  - pdb: d.pdb\n    chain_id: A\n    template_id: \"['C', 'D']\"\n"
                "  - pdb: c.pdb\n    chain_id: A\n")

    meta = extract_template_meta_from_yaml(document)

    assert {name: entry["template_chain_id"] for name, entry in meta.items()} == {
        "a.cif": ["C", "D"], "b.pdb": ["E"], "d.pdb": ["C", "D"], "c.pdb": None}
    assert meta["a.cif"]["target_chain_ids"] == ["A", "B"]


def test_targets_sharing_a_sequence_share_one_template(tmp_path):
    document = "version: 1\nsequences:\n  - protein:\n      id: [A, B]\n      sequence: NG\n"

    _, bundle = build_templates(document, [_upload(targets=("A", "B"))], str(tmp_path))

    assert [(payload["target_chain_ids"], payload["template_chain_id"]) for payload in bundle.payloads] == [(["A", "B"], "A")]


def test_a_target_without_sequence_takes_it_from_its_own_template_chain(tmp_path):
    document = "version: 1\nsequences:\n  - protein:\n      id: A\n  - protein:\n      id: B\n"
    upload = _upload(content=_PDB_CHAINS_CD, targets=("A", "B"), template_chain_id=["C", "D"])

    processed, bundle = build_templates(document, [upload], str(tmp_path))

    assert [item["protein"]["sequence"] for item in yaml.safe_load(processed)["sequences"]] == ["NG", "AV"]
    assert [payload["templateSequence"] for payload in bundle.payloads] == ["NG", "AV"]


def test_document_templates_are_written_for_the_engine_that_reads_them():
    document = with_document_templates(_DOCUMENT, [{"cif": "/tmp/a.cif", "chain_id": ["T"]}])
    assert yaml.safe_load(document)["templates"] == [{"cif": "/tmp/a.cif", "chain_id": ["T"]}]
    assert with_document_templates(_DOCUMENT, []) == _DOCUMENT


def test_submit_rejects_templates_an_engine_cannot_take_or_that_miss_their_chain():
    esmfold2 = structure_backend("esmfold2")
    request = PredictionRequest.from_yaml(_DOCUMENT)
    with pytest.raises(UserInputError, match="不支持结构模板"):
        esmfold2.prepare(request, [], type("Bundle", (), {"payloads": [{}]})())

    protenix = structure_backend("protenix")
    with pytest.raises(UserInputError, match="未指定目标链"):
        protenix.validate_templates(request, [_upload(targets=())])
    with pytest.raises(UserInputError, match="目标链 \\['Z'\\]"):
        protenix.validate_templates(request, [_upload(targets=("Z",))])
    protenix.validate_templates(request, [_upload()])


def test_the_document_engine_receives_templates_in_its_input(tmp_path):
    _, bundle = build_templates(_DOCUMENT, [_upload()], str(tmp_path))
    request = PredictionRequest.from_yaml(_DOCUMENT)

    prepared = structure_backend("boltz").prepare(request, [], bundle)

    assert yaml.safe_load(prepared.source_yaml)["templates"] == bundle.document
    assert prepared.templates is bundle
    assert "templates" not in yaml.safe_load(
        structure_backend("alphafold3").prepare(request, [], bundle).source_yaml)


def test_pocket_contacts_are_remapped_from_author_numbering(tmp_path):
    document = (
        "version: 1\nsequences:\n  - protein:\n      id: T\n      sequence: NG\n"
        "  - ligand:\n      id: L\n      smiles: CCO\n"
        "constraints:\n  - pocket:\n      binder: L\n      contacts: [[T, 241], [T, 242]]\n")
    _, bundle = build_templates(document, [_upload()], str(tmp_path))

    remapped = yaml.safe_load(remap_constraints_by_template_alignment(document, bundle.payloads))

    assert remapped["constraints"][0]["pocket"]["contacts"] == [["T", 1], ["T", 2]]


def test_payloads_are_written_once_per_target_group_with_paths_next_to_the_manifest(tmp_path):
    from backend.runtime.templates import payload_path_for_chains, write_template_payloads

    _, bundle = build_templates(_DOCUMENT, [_upload(), _upload(name="second.pdb")], str(tmp_path / "work"))

    manifest_path = write_template_payloads(bundle.payloads, tmp_path / "work")

    manifest = json.loads(manifest_path.read_text())
    assert [(group["target_chain_ids"], group["path"]) for group in manifest] == [(["T"], "entity_00.json")]
    entries = json.loads((manifest_path.parent / "entity_00.json").read_text())
    assert [entry["queryIndices"] for entry in entries] == [[0, 1], [0, 1]]
    assert payload_path_for_chains(manifest, ["T"]) == "entity_00.json"
    assert payload_path_for_chains(manifest, ["U"]) is None
    assert write_template_payloads([], tmp_path / "work") is None


def test_each_target_group_gets_its_own_payload_file(tmp_path):
    from backend.runtime.templates import payload_path_for_chains, write_template_payloads

    payloads = [{"target_chain_ids": ["A"], "mmcif": "a", "queryIndices": [0], "templateIndices": [0]},
                {"target_chain_ids": ["B"], "mmcif": "b", "queryIndices": [0], "templateIndices": [0]}]
    manifest_path = write_template_payloads(payloads, tmp_path)

    manifest = json.loads(manifest_path.read_text())
    assert [(group["target_chain_ids"], group["path"]) for group in manifest] == [
        (["A"], "entity_00.json"), (["B"], "entity_01.json")]
    assert payload_path_for_chains(manifest, ["A"]) == "entity_00.json"
    assert payload_path_for_chains(manifest, ["B"]) == "entity_01.json"


def test_an_entity_covered_by_two_template_groups_is_refused(tmp_path):
    from backend.runtime.templates import payload_path_for_chains

    manifest = [{"target_chain_ids": ["T"], "path": "entity_00.json"},
                {"target_chain_ids": ["T", "U"], "path": "entity_01.json"}]

    assert payload_path_for_chains(manifest, ["U"]) == "entity_01.json"
    with pytest.raises(ValueError, match=r"templates match 2 groups for chains \['T'\]"):
        payload_path_for_chains(manifest, ["T"])


def test_mol1_gives_single_sequence_chains_their_own_alignment_when_others_use_msa(tmp_path):
    from backend.runtime.backends import structure_backend
    from backend.runtime.backends.request import PredictionRequest
    from backend.runtime.msa_pipeline import AlignmentBundle

    document = ("version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: NG\n      msa: empty\n"
                "  - protein:\n      id: B\n      sequence: NG\n")
    request = PredictionRequest.from_yaml(document)
    request.alignments = AlignmentBundle(paths={"B": tmp_path / "B_msa.a3m"}, fetched=True)
    (tmp_path / "B_msa.a3m").write_text(">query\nNG\n>other\nNG\n")

    manifest = json.loads(structure_backend("mol1")._write_alignments(request, tmp_path / "work").read_text())

    assert [(entry["chain_id"], Path(entry["path"]).name) for entry in manifest] == [
        ("B", "B.a3m"), ("A", "A.a3m")]
    assert (tmp_path / "work" / "msa" / "A.a3m").read_text() == ">query\nNG\n"
    assert (tmp_path / "work" / "msa" / "B.a3m").read_text() == ">query\nNG\n>other\nNG\n"
    assert structure_backend("mol1")._write_alignments(PredictionRequest.from_yaml(document), tmp_path) is None


def test_mol1_pocket_contacts_take_the_binder_and_source_chains(tmp_path):
    document = ("version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: NG\n"
                "  - protein:\n      id: B\n      sequence: GG\n"
                "constraints:\n  - pocket:\n      binder: B\n      contacts: [[A, 1]]\n")

    path = structure_backend("mol1")._write_pocket_site_constraints(tmp_path, document, [("A", 1)])

    assert json.loads(path.read_text()) == {"site": {
        "source_chains": ["A"], "partner_chains": ["B"], "residue_ids": [["A", 1]]}}
    assert structure_backend("mol1")._write_pocket_site_constraints(tmp_path, document, None) is None


def test_protenix_template_paths_are_relative_to_the_mounted_input_dir(tmp_path):
    from backend.runtime.backends.protenix import _attach_templates
    from backend.runtime.protenix_adapter import parse_yaml_for_protenix
    from backend.runtime.templates import write_template_payloads

    host_input = tmp_path / "input"
    manifest_path = write_template_payloads(
        [{"target_chain_ids": ["T"], "mmcif": "x", "queryIndices": [0], "templateIndices": [0]}], str(host_input))
    document = ("version: 1\nsequences:\n  - protein:\n      id: T\n      sequence: NG\n"
                "  - protein:\n      id: U\n      sequence: ACDE\n")
    prep = parse_yaml_for_protenix(document)

    _attach_templates(prep, manifest_path, str(host_input))

    templated, free = (entry["proteinChain"] for entry in prep.payload[0]["sequences"])
    assert templated["templatesPath"] == "/workspace/protenix_input/templates/entity_00.json"
    assert "templatesPath" not in free
    assert (manifest_path.parent / "entity_00.json").is_file()
