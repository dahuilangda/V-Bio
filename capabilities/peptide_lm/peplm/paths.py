"""Location policy for peptide_lm data."""
from __future__ import annotations

from pathlib import Path

from backend.runtime.storage import task_storage

CAPABILITY = "peptide_lm"


def asset_dir() -> Path:
    return task_storage().assets.capability(CAPABILITY)


def asset_path(*parts: str) -> Path:
    return asset_dir().joinpath(*parts)


def esm3_checkpoint() -> Path:
    return asset_path("esm3_sm_open_v1.pth")


def esm3_sdk_dir() -> Path:
    """Folder holding the data tables the ESM SDK ships beside the model."""
    return asset_path("esm3_sdk")


def esm3_adapter_dir(project_id: str, adapter_key: str) -> Path:
    return task_storage().state.keyed_dir("esm3_adapters", project_id, adapter_key)


def default_run_dir(name: str) -> Path:
    """Default run directory for a tool, namespaced under the run-output area."""
    return task_storage().run_output.run_dir(CAPABILITY, name)
