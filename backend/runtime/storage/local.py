from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from backend.runtime.storage.base import (
    AssetArea,
    ResultsArea,
    RunOutputArea,
    ScratchArea,
    StateArea,
    StorageArea,
    TaskStorage,
)


class LocalArea(StorageArea):
    def __init__(self, root: Path) -> None:
        self._root = Path(root).expanduser()

    def root(self) -> Path:
        return self._root


class LocalResultsArea(LocalArea, ResultsArea):
    def task_dir(self, engine: str, runtime_token: str) -> Path:
        return self.ensure(engine, runtime_token)


class LocalScratchArea(LocalArea, ScratchArea):
    def task_dir(self, task_id: str, label: str = "task", *, unique: bool = True) -> Path:
        if not unique:
            return Path(self.ensure(f"{label}_{task_id}"))
        return Path(tempfile.mkdtemp(prefix=f"{label}_{task_id}_", dir=self.ensure()))

    def shared_dir(self, name: str) -> Path:
        return self.ensure(name)

    def release(self, path: Path) -> None:
        if path.exists():
            shutil.rmtree(path)


class LocalStateArea(LocalArea, StateArea):
    def keyed_dir(self, namespace: str, *parts: str) -> Path:
        return self.path(namespace, *parts)


class LocalAssetArea(LocalArea, AssetArea):
    def capability(self, name: str) -> Path:
        return self.path(name)


class LocalRunOutputArea(LocalArea, RunOutputArea):
    def run_dir(self, tool: str, name: str) -> Path:
        return self.ensure(self.run_name(tool), self.run_name(name))


class LocalTaskStorage(TaskStorage):
    def __init__(self, *, results: Path, scratch: Path, state: Path, assets: Path,
                 run_output: Path) -> None:
        self._results = LocalResultsArea(results)
        self._scratch = LocalScratchArea(scratch)
        self._state = LocalStateArea(state)
        self._assets = LocalAssetArea(assets)
        self._run_output = LocalRunOutputArea(run_output)

    @property
    def results(self) -> ResultsArea:
        return self._results

    @property
    def scratch(self) -> ScratchArea:
        return self._scratch

    @property
    def state(self) -> StateArea:
        return self._state

    @property
    def assets(self) -> AssetArea:
        return self._assets

    @property
    def run_output(self) -> RunOutputArea:
        return self._run_output


def task_storage() -> TaskStorage:
    from backend.core import config

    results = str(config.RESULTS_BASE_DIR or "").strip()
    if not results:
        raise RuntimeError("RESULTS_BASE_DIR is not configured.")
    shared_tmp = str(config.WORKER_SHARED_TMP_ROOT or "").strip()
    state_dir = str(config.VBIO_STATE_DIR or "").strip()
    results_path = Path(results)
    return LocalTaskStorage(
        results=results_path,
        scratch=Path(shared_tmp) if shared_tmp else results_path / ScratchArea.DEFAULT_DIRNAME,
        state=Path(state_dir) if state_dir else results_path / StateArea.DEFAULT_DIRNAME,
        assets=Path(str(config.VBIO_ASSET_DIR).strip()),
        run_output=Path(str(config.VBIO_RUNS_DIR).strip()),
    )
