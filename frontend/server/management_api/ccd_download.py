from __future__ import annotations

"""Serve the CCD definitions a task consumed.

A backend run that consumes custom-residue or ligand CCD entries records the sliced
``data_<code>`` blocks of exactly the referenced codes at
``<RESULTS_ROOT>/<backend>/<task_id>/runtime/ccd/task_ccd.cif`` before its overlay cleanup;
that file is zipped as-is. Nothing is re-derived here.
"""

import io
import zipfile
from pathlib import Path
from typing import Any, Tuple

from flask import Response, make_response

from management_api.gateway_call import GatewayCall, InvalidInput
from management_api.task_files import results_root, safe_task_id, task_dir

CCD_MEMBER = "task_ccd.cif"
NOT_RECORDED_MESSAGE = "CCD definitions were not recorded for this task."


def _recorded_ccd(root: Path, task_id: str) -> Path | None:
    for group in sorted(root.iterdir()):
        if not group.is_dir():
            continue
        task_path = task_dir(root, group.name, task_id)
        if task_path is None:
            continue
        recorded = task_path / "runtime" / "ccd" / CCD_MEMBER
        if recorded.is_file():
            return recorded
    return None


def build_task_ccd_response(gateway: Any, task_id: str) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "download_task_ccd", log="CCD download failed", task_id=task_id)
    try:
        tid = safe_task_id(task_id)
        if not tid:
            raise InvalidInput("Invalid task_id.")
        call.authorize_task_read()
        call.task(task_id)
        recorded = _recorded_ccd(results_root(), tid)
        if recorded is None:
            return call.reject(NOT_RECORDED_MESSAGE, 404)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(recorded, CCD_MEMBER)
        response = make_response(buffer.getvalue())
        response.headers["Content-Type"] = "application/zip"
        response.headers["Content-Disposition"] = f'attachment; filename="ccd_{tid}.zip"'
        return response, 200
    except Exception as exc:
        return call.fail(exc)
