from __future__ import annotations

import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic_core import PydanticCustomError

FORMAT = "vbio.workspace"
VERSION = 1
MANIFEST_MEMBER = "workspace.json"
RESULT_MEMBER = "results.zip"
EVIDENCE_PREFIX = "evidence/"

MEDIA_TYPE = "application/vnd.vbio.workspace+zip"
FILE_SUFFIX = ".vbio"
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_EVIDENCE_BYTES = 64 * 1024 * 1024
MAX_MEMBERS = 20_000
INT32_MIN, INT32_MAX = -(2**31), 2**31 - 1
IMPORTABLE_STATE = "SUCCESS"

WorkflowName = Literal["prediction", "virtual_screening", "peptide_design", "lead_optimization", "affinity"]
ArchiveKind = Literal["results", "affinity_results", "lead_optimization_results"]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ArchiveError(ValueError):
    status_code = 400


class ArchiveSizeError(ArchiveError):
    status_code = 413


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class EvidenceFile(_StrictModel):
    name: str = Field(min_length=1, max_length=255)
    role: str = Field(min_length=1, max_length=64)
    sha256: str = Field(pattern=_SHA256_RE)
    bytes: int = Field(ge=0, le=MAX_EVIDENCE_BYTES)


class ResultArchive(_StrictModel):
    kind: ArchiveKind
    sha256: str = Field(pattern=_SHA256_RE)
    bytes: int = Field(ge=1, le=MAX_EXPANDED_BYTES)


class TaskRecord(_StrictModel):
    id: str
    task_id: str = Field(min_length=1, max_length=128)
    name: str = ""
    summary: str = ""
    backend: str = Field(min_length=1)
    seed: int | None = Field(default=None, ge=INT32_MIN, le=INT32_MAX)
    state: str = Field(min_length=1)
    status_text: str = ""
    error_text: str = ""
    protein_sequence: str = ""
    ligand_smiles: str = ""
    submitted_at: str | None = None
    completed_at: str | None = None
    duration_seconds: int | float | None = Field(default=None, allow_inf_nan=False)
    structure_name: str = ""
    confidence: dict[str, Any] = Field(default_factory=dict)
    affinity: dict[str, Any] = Field(default_factory=dict)

    @field_validator("submitted_at", "completed_at")
    @classmethod
    def _iso_timestamp(cls, value: str | None) -> str | None:
        return _iso8601(value)


class Workspace(_StrictModel):
    format: Literal["vbio.workspace"] = FORMAT
    version: Literal[1] = VERSION
    exported_at: str
    workflow: WorkflowName
    task: TaskRecord
    inputs: dict[str, Any]
    result: ResultArchive
    evidence: list[EvidenceFile] = Field(default_factory=list)

    @field_validator("exported_at")
    @classmethod
    def _iso_exported_at(cls, value: str) -> str:
        return _iso8601(value)


def _iso8601(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise PydanticCustomError("iso8601", "Input must be an ISO-8601 timestamp") from exc
    return value


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def evidence_member(name: str) -> str:
    return f"{EVIDENCE_PREFIX}{name}"


def valid_member_name(name: str) -> bool:
    return (
        bool(name)
        and len(name) <= 255
        and "/" not in name
        and "\\" not in name
        and name not in (".", "..")
        and not name.startswith(".")
        and "\x00" not in name
    )


def validate_manifest(payload: Any) -> Workspace:
    if not isinstance(payload, dict):
        raise ArchiveError("Workspace manifest must be an object.")
    if payload.get("format") != FORMAT:
        raise ArchiveError("Unsupported workspace format.")
    if payload.get("version") != VERSION:
        raise ArchiveError("Unsupported workspace version.")
    try:
        workspace = Workspace.model_validate(payload)
    except ValidationError as exc:
        error = exc.errors()[0]
        field = ".".join(str(part) for part in error["loc"])
        raise ArchiveError(f"Invalid workspace manifest: {field}: {error['msg']}") from exc
    if workspace.task.state != IMPORTABLE_STATE:
        raise ArchiveError(f"Invalid workspace manifest: task.state: Only {IMPORTABLE_STATE} workspaces can be imported.")
    return workspace


class WorkspaceWriter:
    def __init__(self) -> None:
        self._sources: dict[str, Path] = {}
        self.evidence: list[EvidenceFile] = []

    def add_evidence(self, *, role: str, name: str, source: Path) -> EvidenceFile:
        if not valid_member_name(name):
            raise ArchiveError(f"Evidence file name is not portable: {name}")
        if name in self._sources:
            raise ArchiveError(f"Duplicate evidence file name: {name}")
        if not source.is_file():
            raise ArchiveError(f"Evidence file is missing: {name}")
        size = source.stat().st_size
        if size > MAX_EVIDENCE_BYTES:
            raise ArchiveSizeError(f"Evidence file exceeds size limit: {name}")
        entry = EvidenceFile(name=name, role=role, sha256=file_sha256(source), bytes=size)
        self._sources[name] = source
        self.evidence.append(entry)
        return entry

    def write(self, destination: Path, workspace: Workspace, result_zip: Path) -> None:
        if not result_zip.is_file():
            raise ArchiveError("Result archive is missing.")
        manifest_bytes = workspace.model_dump_json().encode("utf-8")
        if len(manifest_bytes) > MAX_MANIFEST_BYTES:
            raise ArchiveSizeError("Workspace manifest exceeds the size limit.")
        total = (
            len(manifest_bytes)
            + result_zip.stat().st_size
            + sum(path.stat().st_size for path in self._sources.values())
        )
        if total > MAX_ARCHIVE_BYTES:
            raise ArchiveSizeError("Workspace exceeds the download size limit.")
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(MANIFEST_MEMBER, manifest_bytes)
            archive.write(result_zip, RESULT_MEMBER, compress_type=zipfile.ZIP_STORED)
            for name, source in sorted(self._sources.items()):
                archive.write(source, evidence_member(name), compress_type=zipfile.ZIP_STORED)
        if destination.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ArchiveSizeError("Workspace exceeds the download size limit.")


def read_workspace(path: Path, staging: Path) -> tuple[Workspace, Path, Path]:
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            names = [item.filename for item in entries]
            if len(entries) > MAX_MEMBERS or len(set(names)) != len(names):
                raise ArchiveError("Invalid workspace archive members.")
            if sum(item.file_size for item in entries) > MAX_EXPANDED_BYTES:
                raise ArchiveSizeError("Workspace exceeds the expanded size limit.")
            if MANIFEST_MEMBER not in names:
                raise ArchiveError("Workspace manifest is missing.")
            manifest_info = archive.getinfo(MANIFEST_MEMBER)
            if manifest_info.file_size > MAX_MANIFEST_BYTES:
                raise ArchiveSizeError("Workspace manifest exceeds the size limit.")
            workspace = validate_manifest(json.loads(archive.read(manifest_info)))

            evidence_names = [item.name for item in workspace.evidence]
            if len(set(evidence_names)) != len(evidence_names):
                raise ArchiveError("Duplicate evidence entries in manifest.")
            expected = {MANIFEST_MEMBER, RESULT_MEMBER} | {evidence_member(name) for name in evidence_names}
            if set(names) != expected:
                raise ArchiveError("Workspace members do not match the manifest.")

            staging.mkdir(parents=True, exist_ok=False)
            result_zip = staging / RESULT_MEMBER
            with archive.open(RESULT_MEMBER) as src, result_zip.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if result_zip.stat().st_size != workspace.result.bytes or file_sha256(result_zip) != workspace.result.sha256:
                raise ArchiveError("Result archive checksum mismatch.")

            evidence_dir = staging / "evidence"
            evidence_dir.mkdir()
            for item in workspace.evidence:
                if not valid_member_name(item.name):
                    raise ArchiveError(f"Invalid evidence file name: {item.name}")
                target = evidence_dir / item.name
                with archive.open(evidence_member(item.name)) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                if target.stat().st_size != item.bytes or file_sha256(target) != item.sha256:
                    raise ArchiveError(f"Evidence checksum mismatch: {item.name}")
            return workspace, result_zip, evidence_dir
    except ArchiveError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (OSError, KeyError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise ArchiveError("Invalid workspace archive.") from exc
