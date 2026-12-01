"""Location policy for peptide_lm data.

Weights, corpora and trained heads are capability assets under the platform
asset root, run outputs go to the run-output area, and learned ESM3 adapters
are service state shared across restarts. Nothing is stored in the repository.
"""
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


def esm3_adapter_dir(project_id: str, adapter_key: str) -> Path:
    return task_storage().state.keyed_dir("esm3_adapters", project_id, adapter_key)


def default_run_dir(name: str) -> Path:
    """Default run directory for a tool, namespaced under the run-output area."""
    return task_storage().run_output.run_dir(CAPABILITY, name)


def boltz2score_venv() -> Path:
    from backend.core import config

    return Path(config.BOLTZ2SCORE_VENV_DIR)


def boltz2score_python() -> Path:
    return boltz2score_venv() / "bin" / "python"


def boltz2score_site_packages() -> Path:
    venv = boltz2score_venv()
    versions = sorted(venv.glob("lib/python3.*"))
    if len(versions) != 1:
        raise RuntimeError(f"{venv} 必须恰好包含一个 lib/python3.* 目录")
    return versions[0] / "site-packages"
