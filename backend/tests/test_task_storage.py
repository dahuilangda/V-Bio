from __future__ import annotations

from pathlib import Path

import pytest

from backend.core import config
from backend.runtime import storage
from backend.runtime.storage import LocalTaskStorage, task_storage


def _roots():
    current = task_storage()
    return tuple(area.root() for area in (current.results, current.scratch, current.state, current.assets, current.run_output))


def test_roots_follow_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(tmp_path / "r"))
    monkeypatch.setattr(config, "VBIO_ASSET_DIR", str(tmp_path / "a"))
    monkeypatch.setattr(config, "VBIO_RUNS_DIR", str(tmp_path / "o"))

    assert _roots() == (tmp_path / "r", tmp_path / "r" / "_runtime_tmp", tmp_path / "r" / "_runtime_state",
                        tmp_path / "a", tmp_path / "o")


def test_state_root_moves_with_its_own_setting(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(tmp_path / "r"))
    monkeypatch.setattr(config, "VBIO_STATE_DIR", str(tmp_path / "state"))

    assert task_storage().state.root() == tmp_path / "state"


def test_shared_state_is_addressed_by_namespace_without_creation():
    state = task_storage().state

    assert state.keyed_dir("esm3_adapters", "project", "peptide-l-key") == state.root() / "esm3_adapters" / "project" / "peptide-l-key"
    assert not state.root().exists()


def test_shared_tmp_root_moves_the_scratch_area_out_of_results(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", str(tmp_path / "r"))
    monkeypatch.setattr(config, "WORKER_SHARED_TMP_ROOT", str(tmp_path / "shared"))

    assert task_storage().scratch.root() == tmp_path / "shared"


def test_blank_results_dir_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "RESULTS_BASE_DIR", " ")

    with pytest.raises(RuntimeError, match="RESULTS_BASE_DIR"):
        task_storage()


def test_archive_names_have_a_single_source():
    assert storage.ResultsArea.archive_names("t1") == (
        "t1_results.zip", "t1_affinity_results.zip", "t1_lead_optimization_results.zip")
    assert task_storage().results.archive_path("t1", "affinity_results").name == "t1_affinity_results.zip"


def test_engine_task_dir_is_created_under_its_engine():
    results = task_storage().results

    task_dir = results.task_dir("boltz", "abc")

    assert task_dir == results.root() / "boltz" / "abc"
    assert task_dir.is_dir()
    assert results.work_dir(task_dir) == task_dir / "runtime"


def test_unique_task_dirs_never_collide():
    scratch = task_storage().scratch

    first, second = scratch.task_dir("t1", "boltz_task"), scratch.task_dir("t1", "boltz_task")

    assert first != second
    assert first.parent == second.parent == scratch.root()
    assert first.name.startswith("boltz_task_t1_")
    assert second.name.startswith("boltz_task_t1_")


def test_named_task_dir_is_stable_and_created():
    scratch = task_storage().scratch

    first = scratch.task_dir("t1", "p2d_task", unique=False)
    (first / "keep.txt").write_text("x")

    assert scratch.task_dir("t1", "p2d_task", unique=False) == first == scratch.task_path("t1", "p2d_task")
    assert (first / "keep.txt").read_text() == "x"


def test_handoff_paths_resolve_without_creating_them():
    scratch = task_storage().scratch

    assert scratch.task_path("t1", "dpeptide_task") == scratch.root() / "dpeptide_task_t1"
    assert not scratch.root().exists()
    assert scratch.ensure("dpeptide_keep_t1_gen_001_cand_001").is_dir()


def test_release_removes_a_task_dir_and_tolerates_an_absent_one():
    scratch = task_storage().scratch
    task_dir = scratch.task_dir("t1")
    (task_dir / "f").write_text("x")

    scratch.release(task_dir)
    scratch.release(task_dir)

    assert not task_dir.exists()
    assert scratch.root().is_dir()


def test_shared_dir_is_created_once():
    assert task_storage().scratch.shared_dir("peptide_checkpoints") == task_storage().scratch.root() / "peptide_checkpoints"
    assert task_storage().scratch.shared_dir("peptide_checkpoints").is_dir()


def test_quarantine_dir_lives_beside_the_results():
    results = task_storage().results

    assert results.quarantine_dir() == results.root() / "_quarantined_uploads"
    assert results.quarantine_dir().is_dir()


def test_capability_assets_are_addressed_by_name_without_creation():
    assets = task_storage().assets

    assert assets.capability("halo") == assets.root() / "halo"
    assert not assets.root().exists()


def test_run_dirs_sanitize_names_and_are_created():
    run_output = task_storage().run_output

    assert run_output.run_dir("peptide_lm", "closed loop/1") == run_output.root() / "peptide_lm" / "closed_loop_1"
    assert run_output.run_dir("peptide_lm", "").is_dir()
    assert (run_output.root() / "peptide_lm" / "run").is_dir()


def test_factory_returns_a_new_local_storage_per_call():
    assert isinstance(task_storage(), LocalTaskStorage)
    assert task_storage() is not task_storage()


def test_worker_helpers_route_through_storage():
    from backend.runtime.backends.support import resolve_backend_results_root, resolve_backend_work_root
    from backend.worker import task_support

    results = task_storage().results
    task_dir = results.task_dir("protenix", "job-1")
    scratch = task_storage().scratch.task_dir("job-1")
    archive = scratch / results.archive_name("job-1")
    archive.write_bytes(b"PK")

    quarantined = task_support.quarantine_result_archive("job-1", str(archive))
    task_support.discard_task_workspace("job-1", str(scratch), str(archive), uploaded=False)

    assert Path(quarantined) == results.quarantine_dir() / "job-1_job-1_results.zip"
    assert Path(quarantined).read_bytes() == b"PK"
    assert not scratch.exists()
    assert resolve_backend_results_root("Protenix", "job-1", "ignored") == task_dir
    assert resolve_backend_work_root(task_dir) == task_dir / "runtime"


def test_uploaded_workspace_is_discarded_without_quarantine():
    from backend.worker import task_support

    results = task_storage().results
    scratch = task_storage().scratch.task_dir("job-1")
    (scratch / results.archive_name("job-1")).write_bytes(b"PK")

    task_support.discard_task_workspace("job-1", str(scratch), "", uploaded=True)

    assert not scratch.exists()
    assert not results.path(results.QUARANTINE_DIR).exists()
    task_support.discard_task_workspace("job-2", "", "", uploaded=False)


def test_shared_state_inside_results_is_reserved_from_cleanup():
    from backend.monitoring.result_cleanup import _reserved_root_dirs

    storage = task_storage()
    storage.state.keyed_dir("esm3_adapters", "p", "k").mkdir(parents=True)

    assert "_runtime_state" in _reserved_root_dirs(storage.results.root(), storage.scratch.root())
