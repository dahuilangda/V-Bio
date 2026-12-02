from __future__ import annotations

import json
import logging
import zipfile
from types import SimpleNamespace

from flask import Flask

from backend.routes import task as task_routes
from backend.services.result_archive import ResultArchiveService


def test_terminal_sync_writes_nonempty_structure_name_and_closes_conn(tmp_path, monkeypatch):
    zip_path = tmp_path / "t1_results.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("model_0.cif", "data_m\n")

    executed = []
    closed = {"flag": False}

    class FakeCursor:
        rowcount = 1

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            executed.append((sql, params))

        def fetchone(self):
            return ("2026-01-01T00:00:00+00:00",)

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return FakeCursor()

        def close(self):
            closed["flag"] = True

    monkeypatch.setenv("VBIO_MONITOR_DATABASE_URL", "postgres://fake")
    monkeypatch.setattr("psycopg2.connect", lambda *a, **k: FakeConn())

    task_routes._sync_project_task_terminal_state("t1", str(zip_path), logging.getLogger("test"))

    assert closed["flag"] is True
    update_sql = next(sql for sql, _ in executed if "UPDATE project_tasks SET" in sql)
    assert "CASE WHEN %s <> '' THEN %s ELSE structure_name END" in update_sql


def test_result_archive_preserves_zero_and_rejects_bool_and_nan(tmp_path):
    app = Flask(__name__)
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    svc = ResultArchiveService(
        app=app, celery_app=None, logger=logging.getLogger("test"), get_redis_client_fn=lambda: None
    )

    assert svc._extract_pair_iptm({"pair_iptm_target_binder": 0.0, "iptm": 0.9}) == 0.0
    assert svc._extract_pair_pae({"complex_pde": 0.0, "pae": 12.0}) == 0.0
    assert svc._extract_ligand_plddt({"ligand_mean_plddt": 0.0, "complex_plddt": 0.8}) == 0.0
    assert svc._sample_confidence({"iptm": True, "ptm": float("nan"), "ranking_score": 0.5}) == {"ranking_score": 0.5}
    assert svc._sample_rank({"summary": {"ranking_score": "nan", "confidence_score": 0.42}}) == 0.42


def test_compact_metrics_backfills_ligand_fields_from_secondary_json(tmp_path):
    zip_path = tmp_path / "t2_results.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "summary_confidences_0.json",
            json.dumps({
                "pair_iptm": 0.8,
                "pair_pae": 3.5,
                "ligand_plddt": 0.85,
                "ipsae_dom": 0.7,
                "confidence_score": 0.9,
            }),
        )
        zf.writestr(
            "full_confidences_0.json",
            json.dumps({
                "ligand_atom_plddts": [0.8, 0.9],
                "ligand_smiles": "CCO",
                "confidence_score": 0.5,
            }),
        )
    app = Flask(__name__)
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    svc = ResultArchiveService(
        app=app, celery_app=None, logger=logging.getLogger("test"), get_redis_client_fn=lambda: None
    )
    compact = svc.get_compact_prediction_metrics("t2", source_zip_path=str(zip_path))
    assert compact is not None
    assert compact["ligand_smiles"] == "CCO"
    assert sorted(compact["ligand_atom_plddts"]) == [80.0, 90.0]


def test_runtime_index_unwraps_scheduled_requests():
    app = Flask(__name__)
    fake_inspector = SimpleNamespace(
        active=lambda: {"w1": [{"id": "act-1"}]},
        reserved=lambda: {"w1": [{"id": "res-1"}]},
        scheduled=lambda: {"w1": [{"eta": "2026-01-01", "request": {"id": "sch-1"}}]},
    )
    fake_backend = SimpleNamespace(
        get_task_meta=lambda tid, cache=False: {"status": "PENDING", "result": None},
        remove_pending_result=lambda *a: None,
    )
    fake_celery = SimpleNamespace(
        control=SimpleNamespace(inspect=lambda timeout=1.0: fake_inspector),
        backend=fake_backend,
    )
    task_routes.register_task_routes(
        app,
        require_api_token=lambda fn: fn,
        celery_app=fake_celery,
        task_monitor=SimpleNamespace(get_task_status=lambda tid: None),
        predict_task=None,
        logger=logging.getLogger("test"),
        find_result_archive=lambda tid: None,
        resolve_result_archive_path=lambda tid: ("", ""),
        build_or_get_view_archive=lambda p: p,
        get_tracker_status=lambda tid: (None, None),
        fail_task_if_worker_lost=lambda tid, st: None,
        get_compact_prediction_metrics=lambda *a, **k: None,
        list_known_queues=lambda: [],
        get_worker_capability_snapshot=lambda: {},
    )
    with app.test_client() as client:
        resp = client.get("/tasks/runtime_index")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["scheduled_task_ids"] == ["sch-1"]
    assert "res-1" in data["reserved_task_ids"]
