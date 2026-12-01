"""Run-output location policy for offline (non-web) peptide_lm tooling.

Web-app task results live under the platform storage; the offline CLIs
(closed loop, benchmarks) write run outputs to the same storage's run-output
area, outside the repo.
"""
from __future__ import annotations

from pathlib import Path

from backend.runtime.storage import task_storage


def default_run_dir(name: str) -> Path:
    """Default run directory for a tool, namespaced under the run-output area."""
    return task_storage().run_output.run_dir("peptide_lm", name)
