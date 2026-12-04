from __future__ import annotations

import copy
import os
import re
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from management_api.workspace_archive import (
    ArchiveError,
    ArchiveKind,
    Workspace,
    WorkflowName,
    valid_member_name,
)

TEMPLATE_BACKENDS = ("protenix", "protenix2dock", "alphafold3", "boltz2", "boltz", "mol1", "esmfold2", "rfd4", "nesso", "esm3")
AFFINITY_BACKEND = "boltz2score"
WORKSPACES_DIR = "workspaces"

_TEMPLATE_FILE_RE = re.compile(r"^(?:(?P<idx>\d+)_)?template_(?P<comp>[A-Za-z0-9_-]+)\.(?P<ext>pdb|cif|mmcif)$", re.IGNORECASE)
_DERIVED_STEM_RE = re.compile(r"(?:_chain[A-Za-z0-9]+|_author)$", re.IGNORECASE)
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


def _task_subdir(results_root: Path, backend: str, task_id: str) -> Path | None:
    base = (results_root / backend).resolve()
    candidate = (base / task_id).resolve()
    if not candidate.is_relative_to(base):
        return None
    return candidate if candidate.is_dir() else None


def _template_metadata(components: list[Any]) -> dict[str, dict[str, Any]]:
    metadata: dict[str, dict[str, Any]] = {}
    for comp in components:
        if not isinstance(comp, dict) or comp.get("type") != "protein":
            continue
        comp_id = str(comp.get("id") or "").strip()
        upload = comp.get("templateUpload") or comp.get("template_upload")
        if comp_id and isinstance(upload, dict):
            metadata[comp_id] = upload
    return metadata


def _original_templates(template_dir: Path, metadata: dict[str, dict[str, Any]]) -> dict[str, Path]:
    by_comp: dict[str, dict[str, Path]] = {}
    for path in sorted(template_dir.iterdir()):
        match = _TEMPLATE_FILE_RE.match(path.name)
        if not path.is_file() or not match or _DERIVED_STEM_RE.search(match.group("comp")):
            continue
        ext = "pdb" if match.group("ext").lower() == "pdb" else "cif"
        by_comp.setdefault(match.group("comp"), {}).setdefault(ext, path)

    originals: dict[str, Path] = {}
    for comp_id, upload in metadata.items():
        candidates = by_comp.get(comp_id) or {}
        desired = "pdb" if str(upload.get("format") or "pdb").lower() == "pdb" else "cif"
        chosen = candidates.get(desired) or candidates.get("pdb") or candidates.get("cif")
        if chosen is not None:
            originals[comp_id] = chosen
    for comp_id, candidates in by_comp.items():
        originals.setdefault(comp_id, candidates.get("pdb") or next(iter(candidates.values())))
    return originals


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
        inputs = _base_inputs(row)
        evidence: list[EvidenceSource] = []
        used: set[str] = set()
        preferred = str(row.get("backend") or "").strip().lower()
        backends = [preferred] if preferred in TEMPLATE_BACKENDS else []
        backends.extend(b for b in TEMPLATE_BACKENDS if b not in backends)
        meta = _template_metadata(inputs["components"])

        candidate_dirs: list[Path] = []
        ws_dir = _task_subdir(results_root, WORKSPACES_DIR, task_id)
        if ws_dir is not None:
            candidate_dirs.append(ws_dir / "templates")
        for backend in backends:
            task_dir = _task_subdir(results_root, backend, task_id)
            if task_dir is not None:
                candidate_dirs.append(task_dir / "runtime" / "templates")

        for template_dir in candidate_dirs:
            if not template_dir.is_dir():
                continue
            for path in _original_templates(template_dir, meta).values():
                if not valid_member_name(path.name):
                    raise ArchiveError(f"Template file name is not portable: {path.name}")
                name = _unique_name(path.name, used)
                evidence.append(EvidenceSource(role="template", name=name, path=path))
            break
        return CapturedWorkspace(inputs=inputs, evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        components = copy.deepcopy(workspace.inputs.get("components") or [])
        constraints = copy.deepcopy(workspace.inputs.get("constraints") or [])
        properties = copy.deepcopy(workspace.inputs.get("properties") or {})
        created_paths: list[Path] = []
        templates = [item for item in workspace.evidence if item.role == "template"]
        if templates:
            task_dir = _workspace_task_dir(results_root, new_task_id)
            template_dir = task_dir / "templates"
            for item in templates:
                _copy_readable(evidence_dir / item.name, template_dir / item.name)
            created_paths.append(task_dir)
        return RestoredWorkspace(
            components=components,
            constraints=constraints,
            properties=properties,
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
        evidence: list[EvidenceSource] = []
        used: set[str] = set()
        captured_lower: dict[str, str] = {}

        candidate_dirs: list[Path] = []
        ws_dir = _task_subdir(results_root, WORKSPACES_DIR, task_id)
        if ws_dir is not None:
            candidate_dirs.append(ws_dir / "uploads")
        task_dir = _task_subdir(results_root, AFFINITY_BACKEND, task_id)
        if task_dir is not None:
            candidate_dirs.append(task_dir / "runtime" / "uploads")
        for uploads_dir in candidate_dirs:
            if not uploads_dir.is_dir():
                continue
            for path in sorted(uploads_dir.iterdir()):
                if not path.is_file() or not valid_member_name(path.name):
                    continue
                name = _unique_name(path.name, used)
                captured_lower[name.lower()] = name
                evidence.append(EvidenceSource(role="affinity_upload", name=name, path=path))
            break

        for comp in inputs["components"]:
            if not isinstance(comp, dict):
                continue
            upload = _extract_upload_meta(comp, "affinityUpload", "affinity_upload")
            if upload is None:
                continue
            role = str(upload.get("role") or "").strip().lower()
            default_name = "target_upload.pdb" if role == "target" else "ligand_upload.sdf"
            raw_name = str(upload.get("fileName") or upload.get("file_name") or "").strip()
            portable = _portable_name(raw_name, default_name)
            content = upload.pop("content", None)
            if portable.lower() in captured_lower:
                upload["evidenceName"] = captured_lower[portable.lower()]
                continue
            if isinstance(content, str) and content.strip():
                name = _unique_name(portable, used)
                staged = _write_staged(staging / "affinity", name, content)
                evidence.append(EvidenceSource(role="affinity_upload", name=name, path=staged))
                captured_lower[name.lower()] = name
                upload["evidenceName"] = name
        return CapturedWorkspace(inputs=inputs, evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        components = copy.deepcopy(workspace.inputs.get("components") or [])
        constraints = copy.deepcopy(workspace.inputs.get("constraints") or [])
        properties = copy.deepcopy(workspace.inputs.get("properties") or {})
        created_paths: list[Path] = []
        uploads = [item for item in workspace.evidence if item.role == "affinity_upload"]
        by_name: dict[str, Path] = {}
        by_lower: dict[str, Path] = {}

        if uploads:
            task_dir = _workspace_task_dir(results_root, new_task_id)
            uploads_dir = task_dir / "uploads"
            for item in uploads:
                src = evidence_dir / item.name
                _copy_readable(src, uploads_dir / item.name)
                by_name[item.name] = src
                by_lower[item.name.lower()] = src
            created_paths.append(task_dir)

        for comp in components:
            if not isinstance(comp, dict):
                continue
            upload = _extract_upload_meta(comp, "affinityUpload", "affinity_upload")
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

        return RestoredWorkspace(
            components=components,
            constraints=constraints,
            properties=properties,
            created_paths=created_paths,
        )


class LeadOptimizationWorkflowHandler(WorkflowHandler):
    workflow: WorkflowName = "lead_optimization"
    archive_kinds: tuple[ArchiveKind, ...] = ("lead_optimization_results", "results")

    def capture(self, row: dict[str, Any], task_id: str, results_root: Path, staging: Path) -> CapturedWorkspace:
        inputs = _base_inputs(row)
        evidence: list[EvidenceSource] = []
        used: set[str] = set()
        for comp in inputs["components"]:
            if not isinstance(comp, dict):
                continue
            upload = _extract_upload_meta(comp, "leadOptUpload", "lead_opt_upload")
            if upload is None:
                continue
            role = str(upload.get("role") or "").strip().lower()
            default_name = "leadopt_target.pdb" if role == "target" else "leadopt_ligand.sdf"
            raw_name = str(upload.get("fileName") or upload.get("file_name") or "").strip()
            content = upload.pop("content", None)
            if isinstance(content, str) and content.strip():
                name = _unique_name(_portable_name(raw_name, default_name), used)
                staged = _write_staged(staging / "lead_opt", name, content)
                evidence.append(EvidenceSource(role="lead_opt_upload", name=name, path=staged))
                upload["evidenceName"] = name
        return CapturedWorkspace(inputs=inputs, evidence=evidence)

    def restore(
        self,
        workspace: Workspace,
        new_task_id: str,
        evidence_dir: Path,
        results_root: Path,
    ) -> RestoredWorkspace:
        components = copy.deepcopy(workspace.inputs.get("components") or [])
        constraints = copy.deepcopy(workspace.inputs.get("constraints") or [])
        properties = copy.deepcopy(workspace.inputs.get("properties") or {})
        by_name = {
            item.name: evidence_dir / item.name
            for item in workspace.evidence
            if item.role == "lead_opt_upload"
        }
        for comp in components:
            if not isinstance(comp, dict):
                continue
            upload = _extract_upload_meta(comp, "leadOptUpload", "lead_opt_upload")
            if upload is None:
                continue
            evidence_name = str(upload.pop("evidenceName", "") or "").strip()
            file_name = str(upload.get("fileName") or upload.get("file_name") or "").strip()
            matched = by_name.get(evidence_name) or by_name.get(file_name)
            if matched is not None:
                upload["content"] = matched.read_text(encoding="utf-8", errors="replace")
        return RestoredWorkspace(
            components=components,
            constraints=constraints,
            properties=properties,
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
    handler = WORKFLOW_HANDLERS.get(str(workflow or "").strip().lower())
    if handler is None:
        raise ArchiveError(f"Unsupported workflow: {workflow}")
    return handler
