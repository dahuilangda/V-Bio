import json
import re

import pytest

from backend.runtime.af3_adapter import MolType, build_af3_json, load_unpaired_msa, parse_yaml_for_af3, safe_filename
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


def test_an_unknown_entity_is_rejected_when_the_document_is_parsed():
    with pytest.raises(ValueError, match=r"sequences\[2\]: unknown entity type 'drug'"):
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


RICH = """version: 1
name: my job!
sequences:
  - protein:
      id: [A, B]
      sequence: ACDEFG
  - protein:
      id: C
      sequence: ACDEFG
      msa: empty
  - protein:
      id: D
      sequence: ACDEFG
  - dna:
      id: E
      sequence: ACGT
  - rna:
      id: [F, G]
      sequence: ACGU
      msa: |
        >x
        ACGU
  - ligand:
      id: L
      smiles: CCO
constraints:
  - bond:
      atom1: [A, 1, N]
      atom2: [L, 1, C1]
"""


def test_af3_groups_copies_by_sequence_and_msa_policy():
    prep = parse_yaml_for_af3(RICH)

    assert prep.query_sequences_unique == ["ACDEFG", "ACDEFG"]
    assert prep.query_sequences_cardinality == [3, 1]
    assert [mode.value for mode in prep.query_msa_modes] == ["external", "disabled"]
    assert prep.query_group_to_chain_ids == {
        "ACDEFG|msa=external": ["A", "B", "D"], "ACDEFG|msa=disabled": ["C"]}


def test_af3_passes_the_user_chain_ids_to_the_engine_unchanged():
    prep = parse_yaml_for_af3(RICH)

    assert prep.jobname == "my_job"
    assert prep.chain_id_label_map == {c: c for c in "ABCDEFG"} | {"L": "L"}
    assert prep.header_labels == ["A", "B", "C", "D", "E", "F", "L"]


def test_af3_keeps_bond_atoms_on_the_user_chain_ids():
    prep = parse_yaml_for_af3(RICH)

    assert prep.bond_constraints == [(("A", 1, "N"), ("L", 1, "C1"))]


def test_af3_reads_a_provided_rna_alignment_and_keeps_nucleic_acids_as_molecules():
    prep = parse_yaml_for_af3(RICH)

    rna = next(m for m in prep.other_molecules if m.moltype is MolType.RNA)

    assert rna.ids == ["F", "G"]
    assert rna.payload == "ACGU"
    assert rna.unpaired_msa == ">x\nACGU"


def test_af3_refuses_a_chain_whose_alignment_is_missing():
    prep = parse_yaml_for_af3(RICH)

    with pytest.raises(RuntimeError, match="A, B, D"):
        load_unpaired_msa(prep, {})


def ids_sent_to_af3(document: str) -> list[str]:
    return [ids for entity in af3_sequences(document) for body in entity.values() for ids in [body["id"]]]


@pytest.mark.parametrize("chain_id", ["L#", "target-1", "na+", "A1", "lowercase"])
def test_af3_rejects_a_chain_id_the_engine_cannot_take(chain_id):
    document = f"version: 1\nsequences:\n  - protein:\n      id: {chain_id}\n      sequence: ACDE\n      msa: empty\n"

    with pytest.raises(ValueError, match=re.escape(f"'{chain_id}' is not one")):
        parse_yaml_for_af3(document)


def test_af3_job_names_follow_the_engine_rule_of_lower_case_file_names():
    assert parse_yaml_for_af3("version: 1\nname: My Job!\nsequences:\n" + PROTEIN).jobname == "my_job"
    assert parse_yaml_for_af3("version: 1\nname: Run_2-final.v1\nsequences:\n" + PROTEIN).jobname == "run_2-final.v1"
    assert parse_yaml_for_af3("version: 1\nname: '!!!'\nsequences:\n" + PROTEIN).jobname == "boltz_af3"


def test_file_names_keep_their_case_for_every_engine():
    assert safe_filename("ChainA_1") == "ChainA_1"
    assert safe_filename("b#2") == "b_2"


def test_protenix_groups_copies_and_keeps_the_chain_ids_the_user_wrote():
    document = ("version: 1\nsequences:\n"
                "  - protein:\n      id: [A1, A2]\n      sequence: ACDEFG\n"
                "  - protein:\n      id: C\n      sequence: ACDEFG\n      msa: empty\n"
                "  - ligand:\n      id: L#\n      smiles: CCO\n")
    prep = parse_yaml_for_protenix(document)

    assert prep.entity_chain_ids == {1: ["A1", "A2"], 2: ["C"], 3: ["L#"]}
    assert prep.entity_kinds == {1: "protein", 2: "protein", 3: "ligand"}
    assert prep.chain_alias_map["l#"] == "L#"
    protein = prep.payload[0]["sequences"][0]["proteinChain"]
    assert (protein["sequence"], protein["count"]) == ("ACDEFG", 2)


def test_protenix_resolves_bond_chains_case_insensitively():
    document = ("version: 1\nsequences:\n"
                "  - protein:\n      id: A\n      sequence: ACDEFG\n      msa: empty\n"
                "  - ligand:\n      id: L\n      smiles: CCO\n"
                "constraints:\n  - bond:\n      atom1: [a, 1, N]\n      atom2: [l, 1, C1]\n")
    prep = parse_yaml_for_protenix(document)

    assert prep.payload[0]["covalent_bonds"] == [{
        "entity1": 1, "copy1": 1, "position1": 1, "atom1": "N",
        "entity2": 2, "copy2": 1, "position2": 1, "atom2": "C1"}]


def test_af3_rejects_an_unusable_chain_id_at_submit_time_not_on_the_gpu():
    from backend.core.errors import UserInputError
    from backend.runtime.backends import validate_prediction_input

    document = "version: 1\nsequences:\n  - protein:\n      id: [L#, A1, ok]\n      sequence: ACDE\n      msa: empty\n"
    with pytest.raises(UserInputError, match="A1, L#"):
        validate_prediction_input("alphafold3", document, [])
    for engine in ("protenix", "boltz"):
        validate_prediction_input(engine, document, [])


def test_capabilities_report_each_engine_delivery_and_chain_id_requirement():
    from backend.routes.capabilities import engine_capabilities

    af3 = engine_capabilities("alphafold3")
    assert af3["chain_id_requirement"] == "upper-case letters"
    assert (af3["cyclic_mode"], af3["template_mode"], af3["msa_mode"]) == ("molecule", "payload", "payload")
    assert af3["features"]["affinity"] == "postprocess"
    assert engine_capabilities("protenix")["chain_id_requirement"] is None
    assert engine_capabilities("rfd4")["chain_id_requirement"] is None
