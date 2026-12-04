from __future__ import annotations

import os
import re
from typing import Any, Dict, Optional, Tuple

from flask import Response, jsonify

from management_api.ccd_download import RESULTS_ROOT, _validated_task_id

TEMPLATE_BACKENDS = ("protenix", "protenix2dock", "alphafold3", "boltz2", "boltz", "mol1", "esmfold2", "rfd4", "nesso", "esm3")
_TEMPLATE_FILE_RE = re.compile(r"^(?:(?P<idx>\d+)_)?template_(?P<comp>[A-Za-z0-9_-]+)\.(?P<ext>pdb|cif|mmcif)$", re.IGNORECASE)
_DERIVED_STEM_RE = re.compile(r"(?:_chain[A-Za-z0-9]+|_author)$", re.IGNORECASE)
_MAX_TEMPLATE_BYTES = 32 * 1024 * 1024


def _find_templates_dir(task_id: str) -> Optional[str]:
    tid = _validated_task_id(task_id)
    if not tid:
        return None
    workspaces_base = os.path.realpath(os.path.join(RESULTS_ROOT, "workspaces"))
    workspace_task = os.path.realpath(os.path.join(workspaces_base, tid))
    if workspace_task.startswith(workspaces_base + os.sep):
        workspace_tpl_dir = os.path.join(workspace_task, "templates")
        if os.path.isdir(workspace_tpl_dir):
            return workspace_tpl_dir
    for backend in TEMPLATE_BACKENDS:
        base = os.path.realpath(os.path.join(RESULTS_ROOT, backend))
        task_dir = os.path.realpath(os.path.join(base, tid))
        if not task_dir.startswith(base + os.sep):
            continue
        tpl_dir = os.path.join(task_dir, "runtime", "templates")
        if os.path.isdir(tpl_dir):
            return tpl_dir
    return None


def _component_template_meta(task_row: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    meta: Dict[str, Dict[str, Any]] = {}
    if not isinstance(task_row, dict):
        return meta
    components = task_row.get("components")
    if not isinstance(components, list):
        return meta
    for comp in components:
        if not isinstance(comp, dict) or comp.get("type") != "protein":
            continue
        comp_id = str(comp.get("id") or "").strip()
        upload = comp.get("templateUpload") or comp.get("template_upload")
        if comp_id and isinstance(upload, dict):
            meta[comp_id] = upload
    return meta


def _read_template_file(path: str) -> Optional[str]:
    try:
        if os.path.getsize(path) > _MAX_TEMPLATE_BYTES:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _normalized_format(ext: str) -> str:
    return "pdb" if ext.lower() == "pdb" else "cif"


def load_task_templates(task_id: str, task_row: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, str]]:
    tpl_dir = _find_templates_dir(task_id)
    if not tpl_dir:
        return {}
    meta_by_comp = _component_template_meta(task_row)
    entries = sorted(os.listdir(tpl_dir))
    by_comp_ext: Dict[str, Dict[str, str]] = {}
    by_name: Dict[str, str] = {}

    for fname in entries:
        full_path = os.path.join(tpl_dir, fname)
        if not os.path.isfile(full_path):
            continue
        by_name[fname.lower()] = full_path
        match = _TEMPLATE_FILE_RE.match(fname)
        if not match:
            continue
        comp = match.group("comp")
        if _DERIVED_STEM_RE.search(comp):
            continue
        ext = _normalized_format(match.group("ext"))
        by_comp_ext.setdefault(comp, {}).setdefault(ext, full_path)

    templates: Dict[str, Dict[str, str]] = {}
    for comp_id, upload in meta_by_comp.items():
        desired_fmt = _normalized_format(str(upload.get("format") or "pdb"))
        desired_name = str(upload.get("fileName") or "").strip()
        chosen_path: Optional[str] = None
        chosen_fmt = desired_fmt

        candidates = by_comp_ext.get(comp_id) or {}
        if desired_fmt in candidates:
            chosen_path = candidates[desired_fmt]
        elif candidates:
            chosen_fmt, chosen_path = next(iter(candidates.items()))
        elif desired_name:
            lower_target = desired_name.lower()
            chosen_path = by_name.get(lower_target)
            if not chosen_path:
                for fname in entries:
                    if fname.lower().endswith(f"_{lower_target}") and os.path.isfile(os.path.join(tpl_dir, fname)):
                        chosen_path = os.path.join(tpl_dir, fname)
                        break

        if not chosen_path:
            continue
        content = _read_template_file(chosen_path)
        if not content or not content.strip():
            continue
        templates[comp_id] = {
            "fileName": desired_name or os.path.basename(chosen_path),
            "format": chosen_fmt,
            "content": content,
        }

    for comp_id, candidates in by_comp_ext.items():
        if comp_id in templates:
            continue
        chosen_fmt = "pdb" if "pdb" in candidates else next(iter(candidates))
        chosen_path = candidates[chosen_fmt]
        content = _read_template_file(chosen_path)
        if not content or not content.strip():
            continue
        templates[comp_id] = {
            "fileName": os.path.basename(chosen_path),
            "format": chosen_fmt,
            "content": content,
        }

    return templates


def build_task_templates_response(
    task_id: str, task_row: Optional[Dict[str, Any]] = None
) -> Tuple[Response, int]:
    safe_task_id = _validated_task_id(task_id)
    if not safe_task_id:
        return jsonify({"error": "Invalid task_id."}), 400
    return jsonify({"templates": load_task_templates(safe_task_id, task_row=task_row)}), 200
