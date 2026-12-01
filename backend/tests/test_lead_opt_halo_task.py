from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "capabilities"))

_TASK_ID = "11111111-2222-3333-4444-555555555555"


def _storage():
    from backend.runtime.storage import task_storage

    return task_storage()


def _run(monkeypatch, *, upload, loop):
    from backend.worker import lead_opt_halo_task as module
    from backend.worker import tasks as worker_tasks

    monkeypatch.setattr(module, "get_redis_client", lambda: None)
    monkeypatch.setattr(worker_tasks.TaskProgressTracker, "start_heartbeat", lambda self: None)
    monkeypatch.setattr(worker_tasks.TaskProgressTracker, "stop_heartbeat", lambda self: None)
    monkeypatch.setattr(worker_tasks.TaskProgressTracker, "update_status", lambda self, *_, **__: None)
    monkeypatch.setattr(worker_tasks, "upload_result_to_central_api", upload)
    monkeypatch.setattr("halo.vbio_runner.run_halo_optimization", loop)
    request = SimpleNamespace(id=_TASK_ID)
    task = module.lead_optimization_halo_task.run.__func__
    return task(SimpleNamespace(request=request), {
        "backend": "protenix2dock", "protein_path": "/targets/receptor.pdb", "mode": "fragment",
    })


def _loop(payload, run_dir, progress_cb, log):
    (run_dir / "candidates.csv").write_text("round,smiles,final_reward\n1,CCO,0.5\n")
    (run_dir / "agent.pt").write_bytes(b"weights")
    (run_dir / "oracle_work").mkdir()
    (run_dir / "oracle_work" / "pose.pdb").write_text("ATOM\n")
    return {"mode": "fragment", "backend": "mock", "rounds_completed": 1, "total_rounds": 1}


def test_result_archive_is_uploaded_from_the_task_workspace(monkeypatch):
    uploads = []

    def upload(task_id, path, name):
        with zipfile.ZipFile(path) as zipped:
            uploads.append((task_id, Path(path), name, sorted(zipped.namelist()),
                            json.loads(zipped.read("halo_results.json"))))
        return {"ok": True}

    result = _run(monkeypatch, loop=_loop, upload=upload)

    task_id, archive, name, members, halo_results = uploads[0]
    assert result["result_file"] == f"{_TASK_ID}_lead_optimization_results.zip"
    assert (task_id, archive.name, name) == (_TASK_ID, result["result_file"], result["result_file"])
    assert archive.parent.parent == _storage().scratch.root()
    assert archive.parent.name.startswith(f"halo_task_{_TASK_ID}_")
    assert members == ["candidates.csv", "halo_results.json"]
    assert halo_results["candidates"] == [{"round": 1, "smiles": "CCO", "final_reward": 0.5}]
    assert list(_storage().scratch.root().iterdir()) == []


def test_unuploaded_archive_is_quarantined(monkeypatch):
    def upload(task_id, path, name):
        raise OSError("central api unreachable")

    with pytest.raises(OSError, match="central api unreachable"):
        _run(monkeypatch, loop=_loop, upload=upload)

    quarantine = _storage().results.path(_storage().results.QUARANTINE_DIR)
    assert (quarantine / f"{_TASK_ID}_{_TASK_ID}_lead_optimization_results.zip").is_file()
    assert list(_storage().scratch.root().iterdir()) == []

