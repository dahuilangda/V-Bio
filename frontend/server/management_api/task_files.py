"""Locators for the files a task keeps under the results root."""

from __future__ import annotations

import os
import re
from pathlib import Path

RESULTS_ROOT = os.environ.get("VBIO_RESULTS_ROOT", "/data/boltz_central_results")
WORKSPACES_DIR = "workspaces"

_SAFE_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def results_root() -> Path:
    return Path(RESULTS_ROOT).resolve()


def safe_task_id(task_id: str) -> str | None:
    tid = str(task_id or "").strip()
    if not tid or ".." in tid or not _SAFE_TASK_ID_RE.match(tid):
        return None
    return tid


def task_dir(results_root: Path, group: str, task_id: str) -> Path | None:
    base = (results_root / group).resolve()
    candidate = (base / task_id).resolve()
    if not candidate.is_relative_to(base):
        return None
    return candidate if candidate.is_dir() else None
