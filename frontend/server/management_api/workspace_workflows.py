from __future__ import annotations

import copy
import os
import re
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from management_api.task_files import WORKSPACES_DIR, task_dir
from management_api.task_templates import discover_task_templates, find_template_dir, template_metadata
from management_api.workspace_archive import (
    ArchiveError,
    ArchiveKind,
    Workspace,
    WorkflowName,
    valid_member_name,
)

AFFINITY_BACKEND = "boltz2score"

_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class EvidenceSource:
    role: str
    name: str
    path: Path


@dataclass
class CapturedWorkspace:
    inputs: dict[str, Any]
    evidence: list[EvidenceSource] = field(default_factory=list)


@dataclass
class RestoredWorkspace:
    components: list[dict[str, Any]]
    constraints: list[dict[str, Any]]
    properties: dict[str, Any]
    created_paths: list[Path] = field(default_factory=list)


@dataclass(frozen=True)
class _UploadSpec:
    camel: str
    snake: str
    role: str
    directory: str
    target_name: str
    ligand_name: str


_AFFINITY_UPLOAD = _UploadSpec(
    camel="affinityUpload", snake="affinity_upload", role="affinity_upload", directory="affinity",
    target_name="target_upload.pdb", ligand_name="ligand_upload.sdf",
)
_LEAD_OPT_UPLOAD = _UploadSpec(
    camel="leadOptUpload", snake="lead_opt_upload", role="lead_opt_upload", directory="lead_opt",
    target_name="leadopt_target.pdb", ligand_name="leadopt_ligand.sdf",
)


def _portable_name(raw: str, default: str) -> str:
    cleaned = _UNSAFE_CHARS_RE.sub("_", Path(str(raw or "")).name).lstrip(".")
    if valid_member_name(cleaned):
        return cleaned
    return default


def _unique_name(base: str, used: set[str]) -> str:
    if base not in used:
        used.add(base)
        return base
    stem = Path(base).stem
    suffix = Path(base).suffix
    index = 2
    while True:
        candidate = f"{stem}_{index}{suffix}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        index += 1


def _base_inputs(row: dict[str, Any]) -> dict[str, Any]:
    components = row.get("components")
    constraints = row.get("constraints")
    properties = row.get("properties")
    return {
        "components": copy.deepcopy(components) if isinstance(components, list) else [],
        "constraints": copy.deepcopy(constraints) if isinstance(constraints, list) else [],
        "properties": copy.deepcopy(properties) if isinstance(properties, dict) else {},
    }


def _copy_readable(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o644)


def _write_staged(staging: Path, name: str, text: str) -> Path:
    dest = staging / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return dest


def _extract_upload_meta(comp: dict[str, Any], camel: str, snake: str) -> dict[str, Any] | None:
    raw = comp.get(camel)
    if isinstance(raw, dict):
        return raw
    raw = comp.get(snake)
    return raw if isinstance(raw, dict) else None


def _stage_inline_uploads(
    components: list[Any],
    spec: _UploadSpec,
    staging: Path,
    used: set[str],
    captured_lower: dict[str, str] | None,
) -> list[EvidenceSource]:
    staged: list[EvidenceSource] = []
    for comp in components:
        if not isinstance(comp, dict):
            continue
        upload = _extract_upload_meta(comp, spec.camel, spec.snake)
        if upload is None:
            continue
        role = str(upload.get("role") or "").strip().lower()
        default_name = spec.target_name if role == "target" else spec.ligand_name
        raw_name = str(upload.get("fileName") or upload.get("file_name") or "").strip()
        content = upload.pop("content", None)
        if captured_lower is not None:
            portable = _portable_name(raw_name, default_name)
            if portable.lower() in captured_lower:
                upload["evidenceName"] = captured_lower[portable.lower()]
                continue
        if isinstance(content, str) and content.strip():
            name = _unique_name(_portable_name(raw_name, default_name), used)
            evidence = EvidenceSource(role=spec.role, name=name, path=_write_staged(staging / spec.directory, name, content))
            if captured_lower is not None:
                captured_lower[name.lower()] = name
            upload["evidenceName"] = name
            staged.append(evidence)
    return staged


def _restore_inline_uploads(components: list[Any], spec: _UploadSpec, workspace: Workspace, evidence_dir: Path) -> None:
    by_name = {item.name: evidence_dir / item.name for item in workspace.evidence if item.role == spec.role}
    by_lower = {name.lower(): path for name, path in by_name.items()}
    for comp in components:
        if not isinstance(comp, dict):
            continue
        upload = _extract_upload_meta(comp, spec.camel, spec.snake)
        if upload is None:
            continue
        evidence_name = str(upload.pop("evidenceName", "") or "").strip()
        file_name = str(upload.get("fileName") or upload.get("file_name") or "").strip()
        matched = (
            by_name.get(evidence_name)
            or by_name.get(file_name)
            or by_lower.get(_portable_name(file_name, "").lower())
        )
        if matched is not None:
            upload["content"] = matched.read_text(encoding="utf-8", errors="replace")


class WorkflowHandler(ABC):
    workflow: WorkflowName
    archive_kinds: tuple[ArchiveKind, ...]

    @abstractmethod
    def capture(self, row: dict[str, Any], task_id: str, results_root: Path, staging: Path) -> CapturedWorkspace:
        raise NotImplementedError

    @abstractmethod
    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        raise NotImplementedError


def _workspace_task_dir(results_root: Path, task_id: str) -> Path:
    base = (results_root / WORKSPACES_DIR).resolve()
    target = (base / task_id).resolve()
    if not target.is_relative_to(base):
        raise ArchiveError("Invalid destination path for workspace evidence.")
    return target


class _TemplateWorkflowHandler(WorkflowHandler):
    archive_kinds: tuple[ArchiveKind, ...] = ("results",)

    def capture(self, row: dict[str, Any], task_id: str, results_root: Path, staging: Path) -> CapturedWorkspace:
        template_dir = find_template_dir(results_root, task_id, row)
        if template_dir is None:
            return CapturedWorkspace(inputs=_base_inputs(row))
        used: set[str] = set()
        evidence: list[EvidenceSource] = []
        for _fmt, path in discover_task_templates(template_dir, template_metadata(row)).values():
            if not valid_member_name(path.name):
                raise ArchiveError(f"Template file name is not portable: {path.name}")
            evidence.append(EvidenceSource(role="template", name=_unique_name(path.name, used), path=path))
        return CapturedWorkspace(inputs=_base_inputs(row), evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        inputs = _base_inputs(workspace.inputs)
        templates = [item for item in workspace.evidence if item.role == "template"]
        created_paths: list[Path] = []
        if templates:
            task_dir_new = _workspace_task_dir(results_root, new_task_id)
            for item in templates:
                _copy_readable(evidence_dir / item.name, task_dir_new / "templates" / item.name)
            created_paths.append(task_dir_new)
        return RestoredWorkspace(
            components=inputs["components"],
            constraints=inputs["constraints"],
            properties=inputs["properties"],
            created_paths=created_paths,
        )


class PredictionWorkflowHandler(_TemplateWorkflowHandler):
    workflow: WorkflowName = "prediction"


class PeptideDesignWorkflowHandler(_TemplateWorkflowHandler):
    workflow: WorkflowName = "peptide_design"


class VirtualScreeningWorkflowHandler(_TemplateWorkflowHandler):
    workflow: WorkflowName = "virtual_screening"


class AffinityWorkflowHandler(WorkflowHandler):
    workflow: WorkflowName = "affinity"
    archive_kinds: tuple[ArchiveKind, ...] = ("results", "affinity_results")

    def capture(self, row: dict[str, Any], task_id: str, results_root: Path, staging: Path) -> CapturedWorkspace:
        inputs = _base_inputs(row)
        captured_lower: dict[str, str] = {}
        used: set[str] = set()
        candidate_dirs: list[Path] = []
        imported = task_dir(results_root, WORKSPACES_DIR, task_id)
        if imported is not None:
            candidate_dirs.append(imported / "uploads")
        task_path = task_dir(results_root, AFFINITY_BACKEND, task_id)
        if task_path is not None:
            candidate_dirs.append(task_path / "runtime" / "uploads")

        evidence: list[EvidenceSource] = []
        for uploads_dir in candidate_dirs:
            if not uploads_dir.is_dir():
                continue
            for path in sorted(uploads_dir.iterdir()):
                if not path.is_file() or not valid_member_name(path.name):
                    continue
                name = _unique_name(path.name, used)
                captured_lower[name.lower()] = name
                evidence.append(EvidenceSource(role=_AFFINITY_UPLOAD.role, name=name, path=path))
            break
        evidence.extend(_stage_inline_uploads(inputs["components"], _AFFINITY_UPLOAD, staging, used, captured_lower))
        return CapturedWorkspace(inputs=inputs, evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        inputs = _base_inputs(workspace.inputs)
        created_paths: list[Path] = []
        uploads = [item for item in workspace.evidence if item.role == _AFFINITY_UPLOAD.role]
        if uploads:
            task_dir_new = _workspace_task_dir(results_root, new_task_id)
            for item in uploads:
                _copy_readable(evidence_dir / item.name, task_dir_new / "uploads" / item.name)
            created_paths.append(task_dir_new)
        _restore_inline_uploads(inputs["components"], _AFFINITY_UPLOAD, workspace, evidence_dir)
        return RestoredWorkspace(
            components=inputs["components"],
            constraints=inputs["constraints"],
            properties=inputs["properties"],
            created_paths=created_paths,
        )


class LeadOptimizationWorkflowHandler(WorkflowHandler):
    workflow: WorkflowName = "lead_optimization"
    archive_kinds: tuple[ArchiveKind, ...] = ("lead_optimization_results", "results")

    def capture(self, row: dict[str, Any], task_id: str, results_root: Path, staging: Path) -> CapturedWorkspace:
        inputs = _base_inputs(row)
        evidence = _stage_inline_uploads(inputs["components"], _LEAD_OPT_UPLOAD, staging, set(), None)
        return CapturedWorkspace(inputs=inputs, evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        inputs = _base_inputs(workspace.inputs)
        _restore_inline_uploads(inputs["components"], _LEAD_OPT_UPLOAD, workspace, evidence_dir)
        return RestoredWorkspace(
            components=inputs["components"],
            constraints=inputs["constraints"],
            properties=inputs["properties"],
        )


WORKFLOW_HANDLERS: dict[str, WorkflowHandler] = {
    handler.workflow: handler
    for handler in (
        PredictionWorkflowHandler(),
        PeptideDesignWorkflowHandler(),
        VirtualScreeningWorkflowHandler(),
        AffinityWorkflowHandler(),
        LeadOptimizationWorkflowHandler(),
    )
}


def get_workflow_handler(workflow: str) -> WorkflowHandler:
    return WORKFLOW_HANDLERS[workflow]
