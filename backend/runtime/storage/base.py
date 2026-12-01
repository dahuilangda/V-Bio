from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class StorageArea(ABC):
    @abstractmethod
    def root(self) -> Path:
        raise NotImplementedError

    def path(self, *parts: str) -> Path:
        return self.root().joinpath(*parts)

    def ensure(self, *parts: str) -> Path:
        path = self.path(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return path


class ResultsArea(StorageArea):
    ARCHIVE_KINDS = ("results", "affinity_results", "lead_optimization_results")
    QUARANTINE_DIR = "_quarantined_uploads"

    @classmethod
    def archive_suffix(cls, kind: str) -> str:
        return f"_{kind}.zip"

    @classmethod
    def archive_name(cls, task_id: str, kind: str = "results") -> str:
        return f"{task_id}{cls.archive_suffix(kind)}"

    @classmethod
    def archive_names(cls, task_id: str) -> tuple[str, ...]:
        return tuple(cls.archive_name(task_id, kind) for kind in cls.ARCHIVE_KINDS)

    def archive_path(self, task_id: str, kind: str = "results") -> Path:
        return self.path(self.archive_name(task_id, kind))

    def work_dir(self, task_dir: Path) -> Path:
        work_dir = task_dir / "runtime"
        work_dir.mkdir(parents=True, exist_ok=True)
        return work_dir

    def quarantine_dir(self) -> Path:
        return self.ensure(self.QUARANTINE_DIR)

    @abstractmethod
    def task_dir(self, engine: str, runtime_token: str) -> Path:
        raise NotImplementedError


class ScratchArea(StorageArea):
    DEFAULT_DIRNAME = "_runtime_tmp"

    def task_path(self, task_id: str, label: str = "task") -> Path:
        return self.path(f"{label}_{task_id}")

    @abstractmethod
    def task_dir(self, task_id: str, label: str = "task", *, unique: bool = True) -> Path:
        raise NotImplementedError

    @abstractmethod
    def shared_dir(self, name: str) -> Path:
        raise NotImplementedError

    @abstractmethod
    def release(self, path: Path) -> None:
        raise NotImplementedError


class StateArea(StorageArea):
    DEFAULT_DIRNAME = "_runtime_state"

    @abstractmethod
    def keyed_dir(self, namespace: str, *parts: str) -> Path:
        raise NotImplementedError


class AssetArea(StorageArea):
    @abstractmethod
    def capability(self, name: str) -> Path:
        raise NotImplementedError


class RunOutputArea(StorageArea):
    def run_name(self, name: str) -> str:
        clean = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(name).strip())
        return clean or "run"

    @abstractmethod
    def run_dir(self, tool: str, name: str) -> Path:
        raise NotImplementedError


class TaskStorage(ABC):
    @property
    @abstractmethod
    def results(self) -> ResultsArea:
        raise NotImplementedError

    @property
    @abstractmethod
    def scratch(self) -> ScratchArea:
        raise NotImplementedError

    @property
    @abstractmethod
    def assets(self) -> AssetArea:
        raise NotImplementedError

    @property
    @abstractmethod
    def state(self) -> StateArea:
        raise NotImplementedError

    @property
    @abstractmethod
    def run_output(self) -> RunOutputArea:
        raise NotImplementedError
