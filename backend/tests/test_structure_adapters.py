import json

import pytest

from backend.runtime.af3_adapter import build_af3_json, load_unpaired_msa, parse_yaml_for_af3
from backend.runtime.protenix_adapter import parse_yaml_for_protenix

PROTEIN = "  - protein:\n      id: A\n      sequence: ACDEFG\n      msa: empty\n"
LIGAND = "  - ligand:\n      id: L\n      smiles: CCO\n"
ION = "  - ion:\n      id: NA\n      ccd: NA\n"


def af3_sequences(document: str) -> list[dict]:
    prep = parse_yaml_for_af3(document)
    return build_af3_json(prep, load_unpaired_msa(prep, {}))["sequences"]


def test_af3_keeps_each_entity_kind_in_its_engine_form():
    sequences = af3_sequences("version: 1\nsequences:\n" + PROTEIN + LIGAND + ION)

    assert sequences == [
        {"protein": {"id": ["A"], "sequence": "ACDEFG", "modifications": [],
                     "templates": [], "unpairedMsa": ">query\nACDEFG\n", "pairedMsa": ""}},
        {"ligand": {"id": ["L"], "smiles": "CCO"}},
        {"ligand": {"id": ["NA"], "ccdCodes": ["NA"]}},
    ]


def test_af3_expresses_an_ion_as_a_ccd_ligand_just_like_a_ccd_ligand():
    by_ccd = af3_sequences("version: 1\nsequences:\n" + PROTEIN + "  - ligand:\n      id: L\n      ccd: ATP\n")

    assert by_ccd[-1] == {"ligand": {"id": ["L"], "ccdCodes": ["ATP"]}}


def test_af3_copies_share_one_entity_and_expand_to_every_chain():
    sequences = af3_sequences("version: 1\nsequences:\n" + PROTEIN + ION.replace("id: NA", "id: [NA, CL]").replace("ccd: NA", "ccd: NA"))

    assert sequences[-1] == {"ligand": {"id": ["NA", "CL"], "ccdCodes": ["NA"]}}


def test_af3_puts_a_modification_on_its_chain():
    modified = PROTEIN.replace("      msa: empty\n", "      msa: empty\n      modifications:\n        - {position: 2, ccd: MSE}\n")

    protein = af3_sequences("version: 1\nsequences:\n" + modified + LIGAND)[0]["protein"]

    assert protein["modifications"] == [{"ptmType": "MSE", "ptmPosition": 2}]


def test_af3_reports_an_unknown_entity_instead_of_dropping_it():
    with pytest.raises(ValueError, match="Unsupported entity type 'drug'"):
        parse_yaml_for_af3("version: 1\nsequences:\n" + PROTEIN + "  - drug:\n      id: D\n      smiles: CCO\n")


def test_protenix_takes_an_ion_entity_as_a_ccd_component():
    prep = parse_yaml_for_protenix("version: 1\nsequences:\n" + PROTEIN + ION)

    assert prep.payload[0]["sequences"][-1] == {"ligand": {"ligand": "CCD_NA", "count": 1}}
    assert prep.entity_chain_ids[max(prep.entity_chain_ids)] == ["NA"]


def test_protenix_and_af3_keep_the_same_chain_ids_for_every_entity():
    document = "version: 1\nsequences:\n" + PROTEIN + LIGAND + ION

    prep = parse_yaml_for_protenix(document)

    af3_ids = [body["id"] for entity in af3_sequences(document) for body in entity.values()]
    protenix_ids = [prep.entity_chain_ids[index] for index in sorted(prep.entity_chain_ids)]

    assert af3_ids == protenix_ids == [["A"], ["L"], ["NA"]]
