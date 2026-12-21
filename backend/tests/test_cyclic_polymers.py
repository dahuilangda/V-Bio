import os
from pathlib import Path

import pytest
import yaml

from backend.runtime.backends import structure_backend
from backend.runtime.backends.request import PredictionRequest, cyclic_lengths

BACKENDS = ("boltz", "protenix", "mol1", "esmfold2", "alphafold3")


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("modified, cyclic", [(False, False), (True, False), (True, True)])
def test_peptide_identity(backend, modified, cyclic):
    mods = [{"position": 1, "ccd": "DAL"}, {"position": 2, "ccd": "MLE"}] if modified else []
    linear = {"id": "A", "sequence": "ALGA"}
    peptide = dict(linear, id="B", modifications=mods, cyclic=cyclic)
    source = yaml.safe_dump({"sequences": [{"protein": linear}, {"protein": peptide}]})
    prepared = structure_backend(backend).prepare(PredictionRequest.from_yaml(source))
    linear_chain, peptide_chain = prepared.entities
    assert linear_chain.kind == peptide_chain.kind == "protein"
    assert linear_chain.sequence == peptide_chain.sequence == "ALGA"
    assert not linear_chain.cyclic and not linear_chain.modifications
    assert [vars(m) for m in peptide_chain.modifications] == mods
    assert peptide_chain.cyclic == (cyclic and backend == "boltz")
    pairs = [((b.chain1, b.residue1, b.atom1), (b.chain2, b.residue2, b.atom2)) for b in prepared.bonds]
    expected = {"B": 4} if cyclic and backend != "boltz" else {}
    assert len(pairs) == len(expected)
    assert cyclic_lengths(prepared.sequence_lengths(), pairs) == expected


def test_only_terminal_backbone_bonds_define_a_ring():
    pairs = [
        (("A", 4, "C"), ("A", 1, "N")),
        (("B", 1, "N"), ("A", 4, "C")),
        (("B", 1, "N"), ("B", 3, "C")),
        (("B", 1, "SG"), ("B", 4, "SG")),
    ]
    assert cyclic_lengths({"A": 4, "B": 4}, pairs) == {"A": 4}


@pytest.mark.skipif(not os.getenv("VBIO_1CWA_STRUCTURES"), reason="Requires 1CWA prediction outputs")
@pytest.mark.parametrize("backend", BACKENDS)
def test_1cwa_ring_geometry(backend):
    import gemmi

    path = Path(os.environ["VBIO_1CWA_STRUCTURES"]) / f"{backend}.cif"
    chain = gemmi.read_structure(str(path))[0]["B"]
    assert [r.seqid.num for r in chain] == list(range(1, 12))
    assert chain[0].name in {"DAL", "Z001"}
    assert [r.name for r in chain][1:] == "MLE MLE MVA BMT ABA SAR MLE VAL MLE ALA".split()
    assert not chain[-1].find_atom("OXT", "*")
    distance = chain[0]["N"][0].pos.dist(chain[-1]["C"][0].pos)
    assert 1.1 < distance < 1.7
