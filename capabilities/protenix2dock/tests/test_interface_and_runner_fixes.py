from __future__ import annotations

import json

import gemmi

from core.interface_metrics import cif_interface_geometry
from core.runner import collect_results
from core.structure import _CCD_MODIFICATIONS


def test_cif_interface_geometry_includes_hetatm_small_molecule_ligand(tmp_path):
    st = gemmi.Structure()
    model = gemmi.Model("1")
    rec = gemmi.Chain("A")
    res = gemmi.Residue()
    res.name = "ALA"
    res.seqid = gemmi.SeqId("1")
    a = gemmi.Atom()
    a.name = "CA"
    a.element = gemmi.Element("C")
    a.pos = gemmi.Position(0.0, 0.0, 0.0)
    res.add_atom(a)
    rec.add_residue(res)
    model.add_chain(rec)

    lig = gemmi.Chain("B")
    lres = gemmi.Residue()
    lres.name = "LIG"
    lres.het_flag = "H"
    lres.seqid = gemmi.SeqId("1")
    la = gemmi.Atom()
    la.name = "C1"
    la.element = gemmi.Element("C")
    la.pos = gemmi.Position(3.5, 0.0, 0.0)
    lres.add_atom(la)
    lig.add_residue(lres)
    model.add_chain(lig)
    st.add_model(model)
    cif = tmp_path / "complex.cif"
    st.make_mmcif_document().write_file(str(cif))

    geom = cif_interface_geometry(cif, "B")
    assert geom is not None
    assert abs(geom[0] - 3.5) < 1e-3
    assert geom[1] == 0


def test_p2d_runner_seed_and_mans_mapping(tmp_path):
    pred_dir = tmp_path / "job" / "seed_101" / "predictions"
    pred_dir.mkdir(parents=True)
    (pred_dir / "job_summary_confidence_sample_0.json").write_text(
        json.dumps({"ranking_score": 0.85, "iptm": 0.7}), encoding="utf-8"
    )
    out = collect_results(tmp_path)
    assert out["confidences"][0]["seed"] == "seed_101"
    assert _CCD_MODIFICATIONS["MANS"] == "S"
