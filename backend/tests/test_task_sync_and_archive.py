from __future__ import annotations

import io
from datetime import datetime, timezone
import json
import logging
import zipfile
from types import SimpleNamespace

from flask import Flask
from werkzeug.datastructures import FileStorage

from backend.routes import task as task_routes
from backend.services.result_archive import ResultArchiveService


class FakeStore:
    def __init__(self, row=None, rowcount=1):
        self.executed = []
        self.row = row
        self.rowcount = rowcount
        self.closed = False

    def connect(self, *_args, **_kwargs):
        return self

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchone(self):
        return self.row

    def statements(self):
        return [sql for sql, _ in self.executed]


def _store(monkeypatch, row=None):
    store = FakeStore(row=row)
    monkeypatch.setenv("VBIO_MONITOR_DATABASE_URL", "postgres://fake")
    monkeypatch.setattr("psycopg2.connect", store.connect)
    return store


def _archive(path, members):
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in members.items():
            zf.writestr(name, text)
    return str(path)


def test_terminal_sync_writes_nonempty_structure_name_and_closes_conn(tmp_path, monkeypatch):
    zip_path = _archive(tmp_path / "t1_results.zip", {"model_0.cif": "data_m\n"})
    store = _store(monkeypatch, row=("2026-01-01T00:00:00+00:00",))

    task_routes._sync_project_task_terminal_state(
        "t1", zip_path, logging.getLogger("test"), compact_metrics={"iptm": 0.8})

    assert store.closed is True
    assert store.statements()[0] == "set local role service_role"
    update_sql = next(sql for sql in store.statements() if "task_state = 'SUCCESS'" in sql)
    assert "CASE WHEN %s <> '' THEN %s ELSE structure_name END" in update_sql
    merge_sql, merge_params = store.executed[-1]
    assert "confidence = COALESCE(confidence, '{}'::jsonb) || %s::jsonb" in merge_sql
    assert (json.loads(merge_params[0]), merge_params[1]) == ({"iptm": 0.8}, "t1")


def test_worker_lost_sync_marks_the_row_failed_under_the_writing_role(monkeypatch):
    store = _store(monkeypatch)

    task_routes._sync_project_task_worker_lost("t1", "Worker exited before the task finished.", logging.getLogger("test"))

    assert store.statements()[0] == "set local role service_role"
    assert "task_state = 'FAILURE'" in store.statements()[1]
    assert store.executed[1][1] == ("Worker exited before the task finished.", "t1")
    assert store.closed is True


def test_design_candidates_merge_into_the_existing_peptide_design_block(tmp_path, monkeypatch):
    candidates = [{"sequence": "ACDE"}]
    zip_path = _archive(tmp_path / "t2_results.zip", {"run/design_results.json": json.dumps({"candidates": candidates})})
    store = _store(monkeypatch)

    task_routes._sync_project_task_design_candidates("t2", zip_path, logging.getLogger("test"))

    assert store.statements()[:1] == ["set local role service_role"]
    sql, params = store.executed[-1]
    assert "jsonb_typeof(confidence->'peptide_design') = 'object'" in sql
    assert "confidence->'peptide_design' || jsonb_build_object('candidates', %s::jsonb)" in sql
    assert [json.loads(params[0]), json.loads(params[1]), params[2]] == [candidates, candidates, "t2"]


def test_an_archive_without_design_results_leaves_the_store_alone(tmp_path, monkeypatch):
    zip_path = _archive(tmp_path / "t3_results.zip", {"model_0.cif": "data_m\n"})
    store = _store(monkeypatch)

    task_routes._sync_project_task_design_candidates("t3", zip_path, logging.getLogger("test"))

    assert store.executed == []


def test_syncs_stay_off_without_a_monitor_store(tmp_path, monkeypatch):
    zip_path = _archive(tmp_path / "t4_results.zip", {"design_results.json": "[]"})
    monkeypatch.delenv("VBIO_MONITOR_DATABASE_URL", raising=False)
    logger = logging.getLogger("test")

    def refuse(*_args, **_kwargs):
        raise AssertionError("no connection expected")

    monkeypatch.setattr("psycopg2.connect", refuse)
    task_routes._sync_project_task_terminal_state("t4", zip_path, logger)
    task_routes._sync_project_task_worker_lost("t4", "lost", logger)
    task_routes._sync_project_task_design_candidates("t4", zip_path, logger)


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


def _task_app(tmp_path):
    app = Flask(__name__)
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    task_routes.register_task_routes(
        app,
        require_api_token=lambda handler: handler,
        celery_app=SimpleNamespace(),
        task_monitor=SimpleNamespace(),
        predict_task=SimpleNamespace(),
        logger=logging.getLogger("test"),
        find_result_archive=lambda task_id: None,
        resolve_result_archive_path=lambda task_id: (str(tmp_path / f"{task_id}_results.zip"), "results"),
        build_or_get_view_archive=lambda *args, **kwargs: "",
        get_tracker_status=lambda task_id: (None, None),
        fail_task_if_worker_lost=lambda task_id, state: None,
        get_compact_prediction_metrics=lambda *args, **kwargs: None,
        list_known_queues=lambda: [],
        get_worker_capability_snapshot=lambda: {},
    )
    return app


def test_a_failed_upload_is_reported_even_when_its_temporary_file_stays_behind(tmp_path, monkeypatch):
    def refuse_save(self, destination, *args, **kwargs):
        raise IOError("disk full")

    def refuse_removal(path):
        raise OSError("busy")

    monkeypatch.setattr(FileStorage, "save", refuse_save)
    monkeypatch.setattr(task_routes.os, "remove", refuse_removal)
    response = _task_app(tmp_path).test_client().post(
        "/upload_result/t1", data={"file": (io.BytesIO(b"zip"), "t1_results.zip")}, content_type="multipart/form-data")
    assert (response.status_code, response.get_json()["error"]) == (500, "Failed to save file.")


def test_the_celery_completion_time_takes_the_same_iso_form_as_the_other_sources():
    aware = task_routes._celery_completed_at({"date_done": datetime(2026, 12, 16, 1, 2, 3, tzinfo=timezone.utc)})
    naive = task_routes._celery_completed_at({"date_done": datetime(2026, 12, 16, 1, 2, 3)})
    assert aware == naive == "2026-12-16T01:02:03+00:00"
    assert task_routes._celery_completed_at({"date_done": "2026-12-16T01:02:03Z"}) == "2026-12-16T01:02:03Z"
    assert task_routes._celery_completed_at({"date_done": None}) is None
    assert task_routes._celery_completed_at({}) is None
