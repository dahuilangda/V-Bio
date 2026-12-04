from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from typing import Any

from flask import Response, jsonify

from management_api.gateway_call import GatewayCall, InvalidInput
from management_api.task_files import WORKSPACES_DIR, results_root, safe_task_id, task_dir

TEMPLATE_BACKENDS = ("protenix", "protenix2dock", "alphafold3", "boltz2", "boltz", "mol1", "esmfold2", "rfd4", "nesso", "esm3")
_TEMPLATE_FILE_RE = re.compile(r"^(?:(?P<idx>\d+)_)?template_(?P<comp>[A-Za-z0-9_-]+)\.(?P<ext>pdb|cif|mmcif)$", re.IGNORECASE)
_DERIVED_STEM_RE = re.compile(r"(?:_chain[A-Za-z0-9]+|_author)$", re.IGNORECASE)
_MAX_TEMPLATE_BYTES = 32 * 1024 * 1024


def normalized_format(ext: str) -> str:
    return "pdb" if ext.lower() == "pdb" else "cif"


def template_metadata(task_row: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    metadata: Dict[str, Dict[str, Any]] = {}
    if not isinstance(task_row, dict):
        return metadata
    components = task_row.get("components")
    if not isinstance(components, list):
        return metadata
    for comp in components:
        if not isinstance(comp, dict) or comp.get("type") != "protein":
            continue
        comp_id = str(comp.get("id") or "").strip()
        upload = comp.get("templateUpload") or comp.get("template_upload")
        if comp_id and isinstance(upload, dict):
            metadata[comp_id] = upload
    return metadata


def find_template_dir(root: Path, task_id: str, task_row: Optional[Dict[str, Any]] = None) -> Optional[Path]:
    backend = str(((task_row or {}).get("backend") or "")).strip().lower()
    backends = [backend] if backend in TEMPLATE_BACKENDS else []
    backends.extend(item for item in TEMPLATE_BACKENDS if item != backend)

    imported = task_dir(root, WORKSPACES_DIR, task_id)
    candidates = [imported / "templates"] if imported is not None else []
    for item in backends:
        task_path = task_dir(root, item, task_id)
        if task_path is not None:
            candidates.append(task_path / "runtime" / "templates")
    for directory in candidates:
        if directory.is_dir():
            return directory
    return None


def discover_task_templates(
    template_dir: Path, metadata: Dict[str, Dict[str, Any]]
) -> Dict[str, Tuple[str, Path]]:
    by_comp: Dict[str, Dict[str, Path]] = {}
    by_name: Dict[str, Path] = {}
    for path in sorted(template_dir.iterdir()):
        if not path.is_file():
            continue
        by_name[path.name.lower()] = path
        match = _TEMPLATE_FILE_RE.match(path.name)
        if not match or _DERIVED_STEM_RE.search(match.group("comp")):
            continue
        by_comp.setdefault(match.group("comp"), {}).setdefault(normalized_format(match.group("ext")), path)

    chosen: Dict[str, Tuple[str, Path]] = {}
    for comp_id, upload in metadata.items():
        candidates = by_comp.get(comp_id) or {}
        desired = normalized_format(str(upload.get("format") or "pdb"))
        ordered = [key for key in dict.fromkeys((desired, "pdb", "cif")) if key in candidates]
        if ordered:
            chosen[comp_id] = (ordered[0], candidates[ordered[0]])
            continue
        file_name = str(upload.get("fileName") or "").strip().lower()
        path = by_name.get(file_name) or next(
            (item for name, item in by_name.items() if file_name and name.endswith(f"_{file_name}")),
            None,
        )
        if path is not None:
            chosen[comp_id] = (normalized_format(path.suffix.lstrip(".")), path)
    for comp_id, candidates in by_comp.items():
        fmt = "pdb" if "pdb" in candidates else next(iter(candidates))
        chosen.setdefault(comp_id, (fmt, candidates[fmt]))
    return chosen


def _read_template_file(path: Path) -> Optional[str]:
    try:
        if path.stat().st_size > _MAX_TEMPLATE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def load_task_templates(task_id: str, task_row: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, str]]:
    tid = safe_task_id(task_id)
    template_dir = find_template_dir(results_root(), tid, task_row) if tid else None
    if template_dir is None:
        return {}
    metadata = template_metadata(task_row)
    templates: Dict[str, Dict[str, str]] = {}
    for comp_id, (fmt, path) in discover_task_templates(template_dir, metadata).items():
        content = _read_template_file(path)
        if not content or not content.strip():
            continue
        file_name = str(metadata.get(comp_id, {}).get("fileName") or "").strip() or path.name
        templates[comp_id] = {"fileName": file_name, "format": fmt, "content": content}
    return templates


def build_task_templates_response(gateway: Any, task_id: str) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "download_task_templates", log="Template download failed", task_id=task_id)
    try:
        if not safe_task_id(task_id):
            raise InvalidInput("Invalid task_id.")
        call.authorize_task_read()
        call.task(task_id)
        task_row = call.verified(gateway.task_store.get_project_task, task_id, call.project_id or None)
        return call.complete(jsonify({"templates": load_task_templates(task_id, task_row=task_row)}), 200, succeeded=True)
    except Exception as exc:
        return call.fail(exc)
