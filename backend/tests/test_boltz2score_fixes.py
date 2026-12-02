from __future__ import annotations

import sys
from pathlib import Path

import gemmi

B2S_DIR = Path(__file__).resolve().parents[2] / "capabilities" / "boltz2score"
if str(B2S_DIR) not in sys.path:
    sys.path.insert(0, str(B2S_DIR))

from metrics.dockq import load_reference
from utils.writer_compat import _normalize_pdb_duplicate_atom_ids_for_writer


def test_dockq_load_reference_accumulates_multi_chain_offsets(tmp_path):
    st = gemmi.Structure()
    model = gemmi.Model("1")
    for name in ("A", "D", "E"):
        ch = gemmi.Chain(name)
        for i in range(1, 4):
            r = gemmi.Residue()
            r.name = "ALA"
            r.seqid = gemmi.SeqId(str(i))
            a = gemmi.Atom()
            a.name = "CA"
            a.element = gemmi.Element("C")
            a.pos = gemmi.Position(float(i), 0.0, 0.0)
            r.add_atom(a)
            ch.add_residue(r)
        model.add_chain(ch)
    st.add_model(model)
    pdb = tmp_path / "multi.pdb"
    st.write_pdb(str(pdb))

    rec, _ = load_reference(str(pdb), receptor=("A", "D", "E"), peptide="B")
    positions = [pos for pos, _, _ in rec]
    assert positions == [1, 2, 3, 4, 5, 6, 7, 8, 9]


def test_writer_compat_preserves_altloc_backbone_atoms(tmp_path):
    pdb = tmp_path / "alt.pdb"
    pdb.write_text(
        "ATOM      1  CA AALA A   1       1.000   2.000   3.000  0.50 20.00           C\n"
        "ATOM      2  CA BALA A   1       1.100   2.100   3.100  0.50 20.00           C\n",
        encoding="utf-8",
    )
    renamed = _normalize_pdb_duplicate_atom_ids_for_writer(pdb)
    assert renamed == 0
    assert pdb.read_text(encoding="utf-8").count(" CA ") == 2
