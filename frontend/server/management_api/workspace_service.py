from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Tuple

from flask import Response, jsonify, request, stream_with_context

from management_api.copilot_skills.workflows import normalize_workflow_key
from management_api.gateway_call import GatewayCall, InvalidInput, api_token
from management_api.task_files import results_root, safe_task_id
from management_api.workspace_archive import (
    ArchiveError,
    ArchiveSizeError,
    FILE_SUFFIX,
    MAX_ARCHIVE_BYTES,
    MEDIA_TYPE,
    ResultArchive,
    TaskRecord,
    Workspace,
    WorkspaceWriter,
    file_sha256,
    read_workspace,
)
from management_api.workspace_workflows import get_workflow_handler

TERMINAL_STATES = ("SUCCESS", "FAILURE", "REVOKED")
NOT_FINISHED_MESSAGE = "Task has not finished yet."
BUSY_MESSAGE = "Too many concurrent workspace transfers. Retry later."
_DOWNLOAD_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UPLOAD_CHUNK_BYTES = 1024 * 1024
MAX_CONCURRENT_TRANSFERS = 2

_transfer_slots = threading.BoundedSemaphore(MAX_CONCURRENT_TRANSFERS)


def _download_filename(task_id: str, name: str) -> str:
    stem = _DOWNLOAD_STEM_RE.sub("_", str(name or "").strip()).strip("._-")[:80]
    return f"{stem or task_id}{FILE_SUFFIX}"


def _locate_result_archive(
    root: Path,
    task_id: str,
    archive_kinds: tuple[str, ...],
) -> tuple[str, Path] | None:
    for kind in archive_kinds:
        candidate = (root / f"{task_id}_{kind}.zip").resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return kind, candidate
    return None


def _task_record_from_row(row: dict[str, Any]) -> TaskRecord:
    seed = row.get("seed")
    duration = row.get("duration_seconds")
    return TaskRecord(
        id=str(row.get("id") or ""),
        task_id=str(row.get("task_id") or "").strip(),
        name=str(row.get("name") or ""),
        summary=str(row.get("summary") or ""),
        backend=str(row.get("backend") or "").strip(),
        seed=seed if isinstance(seed, int) and not isinstance(seed, bool) else None,
        state=str(row.get("task_state") or "").strip().upper(),
        status_text=str(row.get("status_text") or ""),
        error_text=str(row.get("error_text") or ""),
        protein_sequence=str(row.get("protein_sequence") or ""),
        ligand_smiles=str(row.get("ligand_smiles") or ""),
        submitted_at=str(row["submitted_at"]) if row.get("submitted_at") else None,
        completed_at=str(row["completed_at"]) if row.get("completed_at") else None,
        duration_seconds=duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
        structure_name=str(row.get("structure_name") or ""),
        confidence=row.get("confidence") if isinstance(row.get("confidence"), dict) else {},
        affinity=row.get("affinity") if isinstance(row.get("affinity"), dict) else {},
    )


def _write_archive_atomically(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".vbio-import-", suffix=".tmp", dir=str(dst.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out)
        tmp_path.chmod(0o644)
        os.replace(tmp_path, dst)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _save_uploaded_workspace(upload_stream: Any, dest: Path) -> int:
    total = 0
    with dest.open("wb") as out:
        while chunk := upload_stream.read(_UPLOAD_CHUNK_BYTES):
            total += len(chunk)
            if total > MAX_ARCHIVE_BYTES:
                raise ArchiveSizeError("Workspace archive exceeds the upload size limit.")
            out.write(chunk)
    return total


def _remove_created(paths: list[Path]) -> None:
    for path in paths:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def export_task_workspace(gateway: Any, task_id: str) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "export_workspace", log="Workspace export failed", task_id=task_id)
    if not _transfer_slots.acquire(blocking=False):
        return call.reject(BUSY_MESSAGE, 503, headers={"Retry-After": "5"})
    tmp_dir: Path | None = Path(tempfile.mkdtemp(prefix="vbio-export-"))
    try:
        tid = safe_task_id(task_id)
        if not tid:
            raise InvalidInput("Invalid task_id.")
        call.task_id = tid
        call.authorize_task_read()
        task_row = call.task_row(task_id, gateway.task_store.get_project_task)
        state = str(task_row.get("task_state") or "").strip().upper()
        if state not in TERMINAL_STATES:
            return call.reject(NOT_FINISHED_MESSAGE, 409)

        project_id = str(task_row.get("project_id") or call.project_id or "").strip()
        project = call.verified(gateway.task_store.get_project, project_id) if project_id else None
        if not project:
            return call.reject("Project not found", 404)
        call.project_id = project_id or None

        handler = get_workflow_handler(normalize_workflow_key(project.get("task_type")))
        located = _locate_result_archive(results_root(), tid, handler.archive_kinds)
        if located is None:
            return call.reject("Result archive is unavailable for this task", 404)
        archive_kind, result_zip = located

        captured = handler.capture(task_row, tid, results_root(), tmp_dir / "stage")
        writer = WorkspaceWriter()
        for item in captured.evidence:
            writer.add_evidence(role=item.role, name=item.name, source=item.path)
        workspace = Workspace(
            exported_at=datetime.now(timezone.utc).isoformat(),
            workflow=handler.workflow,
            task=_task_record_from_row(task_row),
            inputs=captured.inputs,
            result=ResultArchive(
                kind=archive_kind,
                sha256=file_sha256(result_zip),
                bytes=result_zip.stat().st_size,
            ),
            evidence=writer.evidence,
        )
        archive_path = tmp_dir / f"{tid}{FILE_SUFFIX}"
        writer.write(archive_path, workspace, result_zip)

        def generate():
            with archive_path.open("rb") as handle:
                while chunk := handle.read(_UPLOAD_CHUNK_BYTES):
                    yield chunk

        response = Response(
            stream_with_context(generate()),
            status=200,
            mimetype=MEDIA_TYPE,
            headers={
                "Content-Disposition": f'attachment; filename="{_download_filename(tid, workspace.task.name)}"',
                "Content-Length": str(archive_path.stat().st_size),
                "Cache-Control": "no-store",
            },
        )
        export_dir = tmp_dir
        response.call_on_close(lambda: shutil.rmtree(export_dir, ignore_errors=True))
        tmp_dir = None
        return call.complete(response, 200, succeeded=True)
    except Exception as exc:
        return call.fail(exc)
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        _transfer_slots.release()


def import_task_workspace(gateway: Any) -> Tuple[Response, int]:
    call = GatewayCall(gateway, "import_workspace", log="Workspace import failed")
    if not _transfer_slots.acquire(blocking=False):
        return call.reject(BUSY_MESSAGE, 503, headers={"Retry-After": "5"})
    try:
        call.project_id = (request.form.get("project_id") or request.args.get("project_id") or "").strip()
        if not call.project_id:
            raise InvalidInput("project_id is required")
        call.authorize(gateway._authorize_submit, call.project_id, api_token())
        if call.token.is_platform:
            call.verified(gateway.auth_service.ensure_project_exists, call.project_id)

        project = call.verified(gateway.task_store.get_project, call.project_id)
        if not project:
            return call.reject("Project not found", 404)
        project_workflow = normalize_workflow_key(project.get("task_type"))
        upload = request.files.get("file")
        if upload is None:
            raise InvalidInput("Workspace file is required.")

        created_paths: list[Path] = []
        with tempfile.TemporaryDirectory(prefix="vbio-import-") as tmp_root:
            tmp_path = Path(tmp_root)
            upload_path = tmp_path / f"upload{FILE_SUFFIX}"
            if _save_uploaded_workspace(upload.stream, upload_path) == 0:
                raise InvalidInput("Workspace file is empty.")

            workspace, result_zip, evidence_dir = read_workspace(upload_path, tmp_path / "extracted")
            if workspace.workflow != project_workflow:
                raise InvalidInput(
                    f"Workspace workflow '{workspace.workflow}' does not match project workflow '{project_workflow}'."
                )
            handler = get_workflow_handler(workspace.workflow)
            if workspace.result.kind not in handler.archive_kinds:
                raise InvalidInput("Workspace result archive kind does not match workflow.")

            root = results_root()
            new_task_id = str(uuid.uuid4())
            target_zip = (root / f"{new_task_id}_{workspace.result.kind}.zip").resolve()
            if not target_zip.is_relative_to(root):
                raise ArchiveError("Invalid destination path for result archive.")

            _write_archive_atomically(result_zip, target_zip)
            created_paths.append(target_zip)
            restored = handler.restore(workspace, new_task_id, evidence_dir, root)
            created_paths.extend(restored.created_paths)

            task = workspace.task
            payload = {
                "project_id": call.project_id,
                "task_id": new_task_id,
                "name": task.name or f"Imported {task.task_id[:8]}",
                "summary": task.summary,
                "task_state": task.state,
                "status_text": task.status_text or "Imported workspace",
                "error_text": task.error_text,
                "backend": task.backend,
                "seed": task.seed,
                "protein_sequence": task.protein_sequence,
                "ligand_smiles": task.ligand_smiles,
                "components": restored.components,
                "constraints": restored.constraints,
                "properties": restored.properties,
                "confidence": task.confidence,
                "affinity": task.affinity,
                "structure_name": task.structure_name,
                "submitted_at": task.submitted_at or datetime.now(timezone.utc).isoformat(),
                "completed_at": task.completed_at,
                "duration_seconds": task.duration_seconds,
            }
            try:
                inserted = call.verified(gateway.task_store.insert_imported_task, payload)
            except Exception:
                _remove_created(created_paths)
                raise
            call.task_id = new_task_id
            return call.complete(
                jsonify(
                    {
                        "id": inserted.get("id", ""),
                        "project_id": call.project_id,
                        "task_id": new_task_id,
                        "workflow": workspace.workflow,
                        "name": payload["name"],
                        "backend": task.backend,
                        "state": task.state,
                    }
                ),
                201,
                succeeded=True,
            )
    except Exception as exc:
        return call.fail(exc)
    finally:
        _transfer_slots.release()
