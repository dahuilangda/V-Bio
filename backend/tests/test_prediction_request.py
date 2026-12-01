import pytest

from backend.runtime.backends.request import PredictionRequest

PROTEIN = "  - protein:\n      id: A\n      sequence: ACDEFG\n"


def document(*entities: str) -> str:
    return "version: 1\nsequences:\n" + "".join(entities)


@pytest.mark.parametrize("entities, message", [
    ((PROTEIN, "  - ligand:\n      id: A\n      smiles: CCO\n"), "chain id A is used more than once"),
    (("  - protein:\n      id: [A, B]\n      sequence: ACDE\n", PROTEIN), "chain id A is used more than once"),
    (("  - protein:\n      sequence: ACDE\n",), "needs a chain id"),
    (("  - protein:\n      id: A\n      sequence: ACXDEZ\n",), "non-standard residue XZ"),
    (("  - dna:\n      id: D\n      sequence: ACNX\n",), "non-standard residue NX"),
    (("  - rna:\n      id: R\n      sequence: ACGUX\n",), "non-standard residue X"),
    (("  - protein:\n      id: A\n      sequence: ACDE\n", "  - ligand:\n      id: B\n      smiles: CCO\n      ccd: LIG\n"), "exactly one of smiles or ccd"),
    (("  - ligand:\n      id: B\n",), "exactly one of smiles or ccd"),
])
def test_invalid_documents_are_rejected_when_parsed(entities, message):
    with pytest.raises(ValueError, match=message):
        PredictionRequest.from_yaml(document(*entities))


def test_a_valid_document_keeps_its_entities():
    request = PredictionRequest.from_yaml(document(
        PROTEIN, "  - protein:\n      id: [B, C]\n      sequence: ACDEFG\n      cyclic: true\n",
        "  - dna:\n      id: D\n      sequence: ACGT\n", "  - ligand:\n      id: L\n      smiles: CCO\n"))

    assert [(e.kind, e.ids) for e in request.entities] == [
        ("protein", ["A"]), ("protein", ["B", "C"]), ("dna", ["D"]), ("ligand", ["L"])]


def test_a_declared_modification_is_the_way_to_name_a_non_standard_residue():
    text = document("  - protein:\n      id: A\n      sequence: ACDEFG\n      modifications:\n        - {position: 3, ccd: MSE}\n")

    request = PredictionRequest.from_yaml(text)

    assert [(m.position, m.ccd) for m in request.entities[0].modifications] == [(3, "MSE")]


@pytest.mark.parametrize("document, message", [
    ("version: 1\nsequences: []\n", "non-empty sequences list"),
    ("version: 1\n", "non-empty sequences list"),
    (document(PROTEIN, "  - drug:\n      id: D\n      smiles: CCO\n"), r"sequences\[2\]: unknown entity type 'drug'"),
    ("version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: ACDE\n    ligand:\n      id: B\n      smiles: CCO\n", "exactly one entity"),
    ("version: 1\nsequences:\n  - ACDEFG\n", "exactly one entity"),
    ("- ACDEFG\n- GHIKLM\n", "must be a mapping"),
])
def test_malformed_sequence_lists_are_rejected(document, message):
    with pytest.raises(ValueError, match=message):
        PredictionRequest.from_yaml(document)


def test_an_empty_request_exists_for_code_that_only_needs_an_engine_check():
    request = PredictionRequest.empty()

    assert (request.entities, request.bonds, request.other_constraints) == ([], [], [])
