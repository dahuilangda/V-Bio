from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.worker import protenix2dock_task as p2d  # noqa: E402

PHENYLGLYCINE = {"ccd": "U6B44E61", "smiles": "N[C@@H](Cc1ccccc1)C(=O)O", "base_residue": "F", "kind": "residue"}
CODES = {"B": {"12": {"ccd": "NLE", "base": "L"}}}


def test_residue_codes_are_handed_to_the_engine_as_a_file(tmp_path):
    arguments = p2d._resolve_residue_arguments({"residue_codes": CODES}, str(tmp_path))

    assert arguments[0] == "--residue_codes"
    assert json.loads(Path(arguments[1]).read_text(encoding="utf-8")) == CODES


def test_an_unmodified_candidate_adds_no_engine_argument(tmp_path):
    assert p2d._resolve_residue_arguments({}, str(tmp_path)) == []
    assert p2d._resolve_residue_arguments({"residue_codes": {}}, str(tmp_path)) == []


def test_custom_residue_definitions_become_a_cache_overlay(monkeypatch, tmp_path):
    from backend.runtime import run_single_prediction

    calls = []
    monkeypatch.setattr(
        run_single_prediction, "merge_custom_ccd_with_existing_cache",
        lambda source, overlay, molecules: calls.append((source, overlay, molecules)) or overlay)
    monkeypatch.setattr(p2d.config, "PROTENIX_COMMON_CACHE_DIR", str(tmp_path / "common"), raising=False)
    work_dir = tmp_path / "task" / "work"

    overlay = p2d._ccd_overlay({"custom_ccd_molecules": [PHENYLGLYCINE]}, str(work_dir))

    assert overlay == work_dir / "common_overlay"
    assert calls == [(tmp_path / "common", overlay, [PHENYLGLYCINE])]


def test_the_overlay_is_mounted_into_the_refine_container(monkeypatch):
    mounted = {}
    monkeypatch.setattr(p2d, "build_task_docker_skeleton", lambda **kwargs: (["docker", "run"], "container"))
    monkeypatch.setattr(
        p2d, "protenix_runtime_mounts",
        lambda command, cache_overlay=None: mounted.update(overlay=cache_overlay))

    p2d._build_protenix2dock_command(
        task_id="task-1", gpu_id=0, task_temp_dir="/tmp/task-1", entry_args=[], cache_overlay=Path("/overlay"))

    assert mounted == {"overlay": Path("/overlay")}
