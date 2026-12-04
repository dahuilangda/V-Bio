from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Tuple

from flask import Response, jsonify, request, stream_with_context

from management_api.copilot_skills.workflows import normalize_workflow_key
from management_api.workspace_archive import (
    ArchiveError,
    FILE_SUFFIX,
    MAX_ARCHIVE_BYTES,
    MEDIA_TYPE,
    ResultArchive,
    TaskRecord,
    Workspace,
    WorkspaceWriter,
    file_sha256,
    read_workspace,
    safe_task_id,
)
from management_api.workspace_workflows import get_workflow_handler

RESULTS_ROOT = os.environ.get("VBIO_RESULTS_ROOT", "/data/boltz_central_results")
_DOWNLOAD_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _results_root() -> Path:
    return Path(RESULTS_ROOT).resolve()


def _download_filename(task_id: str, name: str) -> str:
    stem = _DOWNLOAD_STEM_RE.sub("_", str(name or "").strip()).strip("._-")[:80]
    prefix = stem or task_id
    return f"{prefix}{FILE_SUFFIX}"


def _locate_result_archive(
    results_root: Path,
    task_id: str,
    archive_kinds: tuple[str, ...],
) -> tuple[str, Path] | None:
    for kind in archive_kinds:
        candidate = (results_root / f"{task_id}_{kind}.zip").resolve()
        if not candidate.is_relative_to(results_root):
            continue
        if candidate.is_file():
            return kind, candidate
    return None


def _task_record_from_row(row: dict[str, Any]) -> TaskRecord:
    seed_raw = row.get("seed")
    seed = int(seed_raw) if isinstance(seed_raw, int) and not isinstance(seed_raw, bool) else None
    duration_raw = row.get("duration_seconds")
    duration = (
        duration_raw
        if isinstance(duration_raw, (int, float)) and not isinstance(duration_raw, bool)
        else None
    )
    confidence = row.get("confidence") if isinstance(row.get("confidence"), dict) else {}
    affinity = row.get("affinity") if isinstance(row.get("affinity"), dict) else {}
    return TaskRecord(
        id=str(row.get("id") or ""),
        task_id=str(row.get("task_id") or "").strip(),
        name=str(row.get("name") or ""),
        summary=str(row.get("summary") or ""),
        backend=str(row.get("backend") or "").strip(),
        seed=seed,
        state=str(row.get("task_state") or "SUCCESS").strip().upper(),
        status_text=str(row.get("status_text") or ""),
        error_text=str(row.get("error_text") or ""),
        protein_sequence=str(row.get("protein_sequence") or ""),
        ligand_smiles=str(row.get("ligand_smiles") or ""),
        submitted_at=str(row["submitted_at"]) if row.get("submitted_at") else None,
        completed_at=str(row["completed_at"]) if row.get("completed_at") else None,
        duration_seconds=duration,
        structure_name=str(row.get("structure_name") or ""),
        confidence=confidence,
        affinity=affinity,
    )


def _write_archive_atomically(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".vbio-import-", suffix=".tmp", dir=str(dst.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            shutil.copyfileobj(inp, out)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, dst)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _stream_and_cleanup(archive_path: Path, cleanup_dir: Path, download_name: str) -> Response:
    size = archive_path.stat().st_size

    def generate():
        try:
            with archive_path.open("rb") as handle:
                while chunk := handle.read(_UPLOAD_CHUNK_BYTES):
                    yield chunk
        finally:
            shutil.rmtree(cleanup_dir, ignore_errors=True)

    return Response(
        stream_with_context(generate()),
        status=200,
        mimetype=MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{download_name}"',
            "Content-Length": str(size),
            "Cache-Control": "no-store",
        },
    )


def _save_uploaded_workspace(upload_stream: Any, dest: Path) -> int:
    total = 0
    with dest.open("wb") as out:
        while True:
            chunk = upload_stream.read(_UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ARCHIVE_BYTES:
                raise OverflowError("Workspace archive exceeds the upload size limit.")
            out.write(chunk)
    return total


def export_task_workspace(gateway: Any, task_id: str) -> Tuple[Response, int]:
    started = time.perf_counter()
    project_id: str | None = None
    token = None
    tmp_dir: Path | None = None

    try:
        tid = safe_task_id(task_id)
        if not tid:
            return jsonify({"error": "Invalid task_id."}), 400
        try:
            project_id = gateway._read_project_id_from_query()
            token_plain = (request.headers.get("X-API-Token") or "").strip()
            token = gateway._authorize_project_read(project_id, token_plain)
        except PermissionError as exc:
            return gateway._forbidden(str(exc), token, "export_workspace", started, project_id)

        task_row = gateway.task_store.get_project_task(tid, project_id or None)
        if not task_row:
            return jsonify({"error": "Task not found."}), 404
        resolved_project_id = str(task_row.get("project_id") or project_id or "").strip()
        project = gateway.task_store.get_project(resolved_project_id) if resolved_project_id else None
        if not project:
            return jsonify({"error": "Project not found."}), 404

        workflow = normalize_workflow_key(project.get("task_type"))
        handler = get_workflow_handler(workflow)
        results_root = _results_root()
        located = _locate_result_archive(results_root, tid, handler.archive_kinds)
        if located is None:
            return jsonify({"error": "Result archive is unavailable for this task."}), 404
        archive_kind, result_zip = located

        tmp_dir = Path(tempfile.mkdtemp(prefix="vbio-export-"))
        captured = handler.capture(task_row, tid, results_root, tmp_dir / "stage")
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
        download_name = _download_filename(tid, workspace.task.name)
        response = _stream_and_cleanup(archive_path, tmp_dir, download_name)
        tmp_dir = None
        gateway._record_usage(
            token,
            action="export_workspace",
            status_code=200,
            succeeded=True,
            started_at=started,
            project_id=resolved_project_id or None,
            task_id=tid,
        )
        return response, 200
    except ArchiveError as exc:
        gateway._record_usage(
            token,
            action="export_workspace",
            status_code=422,
            succeeded=False,
            started_at=started,
            project_id=project_id,
            task_id=task_id,
        )
        return jsonify({"error": str(exc)}), 422
    except Exception:
        gateway.logger.exception("Workspace export failed for task %s", task_id)
        gateway._record_usage(
            token,
            action="export_workspace",
            status_code=500,
            succeeded=False,
            started_at=started,
            project_id=project_id,
            task_id=task_id,
        )
        return jsonify({"error": "Failed to export workspace."}), 500
    finally:
        if tmp_dir is not None:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def import_task_workspace(gateway: Any) -> Tuple[Response, int]:
    started = time.perf_counter()
    project_id: str | None = None
    token = None
    created_files: list[Path] = []
    created_dirs: list[Path] = []

    try:
        try:
            project_id = (request.form.get("project_id") or request.args.get("project_id") or "").strip()
            if not project_id:
                raise PermissionError("project_id is required")
            token_plain = (request.headers.get("X-API-Token") or "").strip()
            token = gateway._authorize_submit(project_id, token_plain)
            if token.is_platform:
                gateway.auth_service.ensure_project_exists(project_id)
        except PermissionError as exc:
            return gateway._forbidden(str(exc), token, "import_workspace", started, project_id)

        project = gateway.task_store.get_project(project_id)
        if not project:
            return jsonify({"error": "Project not found."}), 404
        project_workflow = normalize_workflow_key(project.get("task_type"))

        upload = request.files.get("file")
        if upload is None:
            return jsonify({"error": "Workspace file is required."}), 400

        with tempfile.TemporaryDirectory(prefix="vbio-import-") as tmp_root:
            tmp_path = Path(tmp_root)
            upload_path = tmp_path / f"upload{FILE_SUFFIX}"
            written = _save_uploaded_workspace(upload.stream, upload_path)
            if written == 0:
                return jsonify({"error": "Workspace file is empty."}), 400

            workspace, result_zip, evidence_dir = read_workspace(upload_path, tmp_path / "extracted")
            if workspace.workflow != project_workflow:
                return (
                    jsonify(
                        {
                            "error": (
                                f"Workspace workflow '{workspace.workflow}' does not match "
                                f"project workflow '{project_workflow}'."
                            )
                        }
                    ),
                    400,
                )

            handler = get_workflow_handler(workspace.workflow)
            if workspace.result.kind not in handler.archive_kinds:
                return jsonify({"error": "Workspace result archive kind does not match workflow."}), 400

            results_root = _results_root()
            new_task_id = str(uuid.uuid4())
            target_zip = (results_root / f"{new_task_id}_{workspace.result.kind}.zip").resolve()
            if not target_zip.is_relative_to(results_root):
                raise ArchiveError("Invalid destination path for result archive.")

            _write_archive_atomically(result_zip, target_zip)
            created_files.append(target_zip)

            restored = handler.restore(workspace, new_task_id, evidence_dir, results_root)
            created_dirs.extend(restored.created_paths)

            row_payload: dict[str, Any] = {
                "project_id": project_id,
                "task_id": new_task_id,
                "name": workspace.task.name or f"Imported {workspace.task.task_id[:8]}",
                "summary": workspace.task.summary,
                "task_state": workspace.task.state,
                "status_text": workspace.task.status_text or "Imported workspace",
                "error_text": workspace.task.error_text,
                "backend": workspace.task.backend,
                "seed": workspace.task.seed,
                "protein_sequence": workspace.task.protein_sequence,
                "ligand_smiles": workspace.task.ligand_smiles,
                "components": restored.components,
                "constraints": restored.constraints,
                "properties": restored.properties,
                "confidence": workspace.task.confidence,
                "affinity": workspace.task.affinity,
                "structure_name": workspace.task.structure_name,
                "submitted_at": workspace.task.submitted_at or datetime.now(timezone.utc).isoformat(),
                "completed_at": workspace.task.completed_at,
                "duration_seconds": workspace.task.duration_seconds,
            }
            inserted = gateway.task_store.insert_imported_task(row_payload)
            created_files.clear()
            created_dirs.clear()

        gateway._record_usage(
            token,
            action="import_workspace",
            status_code=201,
            succeeded=True,
            started_at=started,
            project_id=project_id,
            task_id=new_task_id,
        )
        return (
            jsonify(
                {
                    "id": inserted.get("id", ""),
                    "project_id": project_id,
                    "task_id": new_task_id,
                    "workflow": workspace.workflow,
                    "name": row_payload["name"],
                    "backend": workspace.task.backend,
                    "state": workspace.task.state,
                }
            ),
            201,
        )
    except OverflowError as exc:
        return jsonify({"error": str(exc)}), 413
    except ArchiveError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:
        gateway.logger.exception("Workspace import failed")
        gateway._record_usage(
            token,
            action="import_workspace",
            status_code=500,
            succeeded=False,
            started_at=started,
            project_id=project_id,
            task_id=None,
        )
        return jsonify({"error": "Failed to import workspace."}), 500
    finally:
        for path in created_files:
            path.unlink(missing_ok=True)
        for directory in created_dirs:
            shutil.rmtree(directory, ignore_errors=True)
