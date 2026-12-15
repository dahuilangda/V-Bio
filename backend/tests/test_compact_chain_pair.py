from __future__ import annotations

import io
import json
import logging
import zipfile

import gemmi
import numpy as np
from flask import Flask

from backend.services.result_archive import ResultArchiveService


def _structure_cif(*chain_names: str) -> str:
    structure = gemmi.Structure()
    model = gemmi.Model("1")
    for index, name in enumerate(chain_names):
        residue = gemmi.Residue()
        residue.name = "ALA"
        residue.seqid = gemmi.SeqId("1", " ")
        atom = gemmi.Atom()
        atom.name = "CA"
        atom.element = gemmi.Element("C")
        atom.pos = gemmi.Position(5.0 * index, 0.0, 0.0)
        residue.add_atom(atom)
        chain = gemmi.Chain(name)
        chain.add_residue(residue)
        model.add_chain(chain)
    structure.add_model(model)
    structure.setup_entities()
    return structure.make_mmcif_document().as_string()


def _compact(tmp_path, monkeypatch, summary: dict, cif: str) -> dict:
    monkeypatch.setattr(ResultArchiveService, "_extract_pair_ipsae", staticmethod(lambda _zip: None))
    buffer = io.BytesIO()
    np.savez(buffer, pae=np.asarray([[1.0, 3.0], [3.0, 1.0]]))
    zip_path = tmp_path / "t1_results.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("confidence_data_model_0.json", json.dumps(summary))
        archive.writestr("pae_data_model_0.npz", buffer.getvalue())
        archive.writestr("data_model_0.cif", cif)
    app = Flask(__name__)
    svc = ResultArchiveService(
        app=app, celery_app=None, logger=logging.getLogger("test"), get_redis_client_fn=lambda: None)
    compact = svc.get_compact_prediction_metrics("t1", source_zip_path=str(zip_path))
    assert compact is not None
    return compact


def test_pairs_written_by_chain_index_come_with_the_chain_labels_of_the_structure(tmp_path, monkeypatch):
    compact = _compact(tmp_path, monkeypatch, {
        "iptm": 0.55, "pair_chains_iptm": {"0": {"0": 0.77, "1": 0.54}, "1": {"0": 0.55, "1": 0.80}},
    }, _structure_cif("A", "B"))
    assert compact["chain_ids"] == ["A", "B"]
    assert compact["chain_pair_iptm"] == [[0.77, 0.54], [0.55, 0.80]]


def test_pairs_are_left_out_when_the_structure_does_not_have_one_chain_per_row(tmp_path, monkeypatch):
    compact = _compact(tmp_path, monkeypatch, {
        "iptm": 0.55, "chain_pair_iptm": [[0.77, 0.54], [0.55, 0.80]],
    }, _structure_cif("A"))
    assert "chain_pair_iptm" not in compact
    assert "chain_ids" not in compact


def test_an_unreadable_structure_is_reported_and_the_other_metrics_stay(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.ERROR, logger="backend.services.result_archive"):
        compact = _compact(tmp_path, monkeypatch, {
            "iptm": 0.55, "chain_pair_iptm": [[0.77, 0.54], [0.55, 0.80]],
        }, "data_x\nnot a structure")
    assert compact["iptm"] == 0.55
    assert "chain_ids" not in compact
    assert "unreadable structure data_model_0.cif" in caplog.text


def test_a_pair_table_that_cannot_be_read_is_reported(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.WARNING, logger="backend.services.result_archive"):
        compact = _compact(tmp_path, monkeypatch, {
            "iptm": 0.55, "pair_chains_iptm": {"A": {"A": 0.77}},
        }, _structure_cif("A"))
    assert "chain_pair_iptm" not in compact
    assert "unreadable pair table in confidence_data_model_0.json" in caplog.text
