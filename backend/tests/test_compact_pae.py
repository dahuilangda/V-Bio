from __future__ import annotations

import io
import json
import logging
import zipfile

import numpy as np
from flask import Flask

from backend.services.result_archive import ResultArchiveService

PAE = [[1.0, 3.0], [3.0, 1.0]]


def _service(monkeypatch) -> ResultArchiveService:
    monkeypatch.setattr(ResultArchiveService, "_extract_pair_ipsae", staticmethod(lambda _zip: None))
    app = Flask(__name__)
    return ResultArchiveService(
        app=app, celery_app=None, logger=logging.getLogger("test"), get_redis_client_fn=lambda: None)


def _compact(tmp_path, monkeypatch, members: dict[str, object]) -> dict:
    zip_path = tmp_path / "t1_results.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for name, payload in members.items():
            if isinstance(payload, bytes):
                archive.writestr(name, payload)
            else:
                archive.writestr(name, json.dumps(payload))
    compact = _service(monkeypatch).get_compact_prediction_metrics("t1", source_zip_path=str(zip_path))
    assert compact is not None
    return compact


def test_pae_is_the_mean_of_the_token_pair_matrix_and_the_engine_scalar_keeps_its_key(tmp_path, monkeypatch):
    prefix = "esmfold2/output/input/seed_101/predictions/input_"
    compact = _compact(tmp_path, monkeypatch, {
        prefix + "full_data_sample_0.json": {"token_pair_pae": PAE, "token_asym_id": [0, 0, 1, 1]},
        prefix + "summary_confidence_sample_0.json": {
            "iptm": 0.7, "ptm": 0.7, "plddt": 80.0, "ranking_score": 0.7, "gpde": 0.5},
        prefix + "sample_0.cif": "data_x\n",
    })
    assert (compact["pae"], compact["complex_pae"]) == (2.0, 2.0)
    assert compact["pair_pae"] == 0.5
    assert "complex_pde" not in compact


def test_a_distance_error_is_not_reported_as_pae(tmp_path, monkeypatch):
    buffer = io.BytesIO()
    np.savez(buffer, pae=np.asarray(PAE))
    compact = _compact(tmp_path, monkeypatch, {
        "confidence_data_model_0.json": {"iptm": 0.5, "ptm": 0.6, "complex_pde": 1.4, "confidence_score": 0.6},
        "pae_data_model_0.npz": buffer.getvalue(),
        "data_model_0.cif": "data_x\n",
    })
    assert compact["pair_pae"] == 1.4
    assert (compact["pae"], compact["complex_pae"]) == (2.0, 2.0)
