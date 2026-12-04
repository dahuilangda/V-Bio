from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from flask import Flask

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from management_api import task_files, workspace_archive, workspace_service, workspace_workflows
from management_api.auth_service import SESSION_TOKEN_CONTEXT


def _make_zip(path: Path, members: dict[str, bytes]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


class WorkspaceArchiveTests(unittest.TestCase):
    def test_roundtrip_and_checksum_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result_zip = _make_zip(root / "res.zip", {"model_0.cif": b"data_test\n"})
            tpl = root / "template_comp_1.pdb"
            tpl.write_text("ATOM      1  N   ALA A   1\n", encoding="utf-8")

            writer = workspace_archive.WorkspaceWriter()
            writer.add_evidence(role="template", name=tpl.name, source=tpl)
            ws = workspace_archive.Workspace(
                exported_at="2026-12-04T00:00:00+00:00",
                workflow="prediction",
                task=workspace_archive.TaskRecord(
                    id="row-1",
                    task_id="task-1",
                    name="Demo",
                    backend="protenix",
                    seed=42,
                    state="SUCCESS",
                    duration_seconds=12,
                ),
                inputs={"components": [], "constraints": [], "properties": {}},
                result=workspace_archive.ResultArchive(
                    kind="results",
                    sha256=workspace_archive.file_sha256(result_zip),
                    bytes=result_zip.stat().st_size,
                ),
                evidence=writer.evidence,
            )
            archive = root / "demo.vbio"
            writer.write(archive, ws, result_zip)

            loaded, extracted_zip, evidence_dir = workspace_archive.read_workspace(archive, root / "out")
            self.assertEqual(loaded.task.task_id, "task-1")
            self.assertEqual(loaded.task.duration_seconds, 12)
            self.assertEqual(extracted_zip.read_bytes(), result_zip.read_bytes())
            self.assertEqual((evidence_dir / tpl.name).read_text(encoding="utf-8"), tpl.read_text(encoding="utf-8"))

            tampered = root / "tampered.vbio"
            with zipfile.ZipFile(archive, "r") as src, zipfile.ZipFile(tampered, "w") as dst:
                for info in src.infolist():
                    data = b"corrupted" if info.filename == "evidence/template_comp_1.pdb" else src.read(info)
                    dst.writestr(info, data)
            with self.assertRaises(workspace_archive.ArchiveError):
                workspace_archive.read_workspace(tampered, root / "out_tampered")
            self.assertFalse((root / "out_tampered").exists())

    def test_rejects_unexpected_members_and_invalid_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result_zip = _make_zip(root / "res.zip", {"a.txt": b"ok"})
            ws = workspace_archive.Workspace(
                exported_at="2026-12-04T00:00:00+00:00",
                workflow="virtual_screening",
                task=workspace_archive.TaskRecord(id="r1", task_id="t1", backend="nesso", state="SUCCESS"),
                inputs={"components": [], "constraints": [], "properties": {}},
                result=workspace_archive.ResultArchive(
                    kind="results",
                    sha256=workspace_archive.file_sha256(result_zip),
                    bytes=result_zip.stat().st_size,
                ),
            )
            archive = root / "extra.vbio"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("workspace.json", ws.model_dump_json())
                zf.write(result_zip, "results.zip")
                zf.writestr("evil.txt", b"surprise")
            with self.assertRaises(workspace_archive.ArchiveError):
                workspace_archive.read_workspace(archive, root / "extract")

        with self.assertRaises(workspace_archive.ArchiveError):
            workspace_archive.validate_manifest({"format": "vbio.workspace", "version": 99})
        with self.assertRaises(workspace_archive.ArchiveError):
            workspace_archive.validate_manifest({"format": "other", "version": 1})


class WorkspaceWorkflowTests(unittest.TestCase):
    def test_prediction_handler_excludes_derived_templates_and_restores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tpl_dir = root / "protenix" / "t-orig" / "runtime" / "templates"
            tpl_dir.mkdir(parents=True)
            (tpl_dir / "template_comp_1.pdb").write_text("HEADER ORIG\n", encoding="utf-8")
            (tpl_dir / "template_comp_1_chainA.pdb").write_text("HEADER DERIVED\n", encoding="utf-8")
            (tpl_dir / "template_comp_1_author.pdb").write_text("HEADER AUTHOR\n", encoding="utf-8")

            handler = workspace_workflows.get_workflow_handler("prediction")
            row = {
                "backend": "protenix",
                "components": [{"id": "comp_1", "type": "protein", "templateUpload": {"fileName": "rec.pdb", "format": "pdb"}}],
                "constraints": [],
                "properties": {},
            }
            captured = handler.capture(row, "t-orig", root, root / "stage")
            self.assertEqual([e.name for e in captured.evidence], ["template_comp_1.pdb"])

            ev_dir = root / "ev"
            ev_dir.mkdir()
            (ev_dir / "template_comp_1.pdb").write_text("HEADER ORIG\n", encoding="utf-8")
            ws = workspace_archive.Workspace(
                exported_at="2026-12-04T00:00:00+00:00",
                workflow="prediction",
                task=workspace_archive.TaskRecord(id="r1", task_id="t-orig", backend="protenix", state="SUCCESS"),
                inputs=captured.inputs,
                result=workspace_archive.ResultArchive(kind="results", sha256="0" * 64, bytes=10),
                evidence=[
                    workspace_archive.EvidenceFile(
                        name="template_comp_1.pdb",
                        role="template",
                        sha256="0" * 64,
                        bytes=12,
                    )
                ],
            )
            restored = handler.restore(ws, "t-new", ev_dir, root)
            restored_file = root / "workspaces" / "t-new" / "templates" / "template_comp_1.pdb"
            self.assertTrue(restored_file.is_file())
            self.assertEqual(restored_file.read_text(encoding="utf-8"), "HEADER ORIG\n")
            self.assertEqual(restored.created_paths, [(root / "workspaces" / "t-new").resolve()])

            recaptured = handler.capture(row, "t-new", root, root / "stage2")
            self.assertEqual([e.name for e in recaptured.evidence], ["template_comp_1.pdb"])

    def test_affinity_handler_captures_disk_and_inline_uploads_and_restores_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            uploads_dir = root / "boltz2score" / "aff-1" / "runtime" / "uploads"
            uploads_dir.mkdir(parents=True)
            (uploads_dir / "target.pdb").write_text("ATOM TARGET\n", encoding="utf-8")

            handler = workspace_workflows.get_workflow_handler("affinity")
            row = {
                "backend": "boltz",
                "components": [
                    {
                        "id": "__affinity_target_upload__",
                        "type": "protein",
                        "affinityUpload": {"role": "target", "fileName": "target.pdb", "content": "ATOM TARGET\n"},
                    },
                    {
                        "id": "__affinity_ligand_upload__",
                        "type": "ligand",
                        "affinityUpload": {"role": "ligand", "fileName": "lig.sdf", "content": "SDF LIGAND\n"},
                    },
                ],
                "constraints": [],
                "properties": {},
            }
            captured = handler.capture(row, "aff-1", root, root / "stage")
            self.assertEqual(sorted(e.name for e in captured.evidence), ["lig.sdf", "target.pdb"])
            for comp in captured.inputs["components"]:
                self.assertNotIn("content", comp["affinityUpload"])

            ev_dir = root / "ev"
            ev_dir.mkdir()
            for item in captured.evidence:
                (ev_dir / item.name).write_bytes(item.path.read_bytes())

            ws = workspace_archive.Workspace(
                exported_at="2026-12-04T00:00:00+00:00",
                workflow="affinity",
                task=workspace_archive.TaskRecord(id="r2", task_id="aff-1", backend="boltz", state="SUCCESS"),
                inputs=captured.inputs,
                result=workspace_archive.ResultArchive(kind="affinity_results", sha256="0" * 64, bytes=10),
                evidence=[
                    workspace_archive.EvidenceFile(name=e.name, role=e.role, sha256="0" * 64, bytes=10)
                    for e in captured.evidence
                ],
            )
            restored = handler.restore(ws, "aff-2", ev_dir, root)
            self.assertEqual(restored.components[0]["affinityUpload"]["content"], "ATOM TARGET\n")
            self.assertEqual(restored.components[1]["affinityUpload"]["content"], "SDF LIGAND\n")
            self.assertTrue((root / "workspaces" / "aff-2" / "uploads" / "target.pdb").is_file())
            self.assertTrue((root / "workspaces" / "aff-2" / "uploads" / "lig.sdf").is_file())

    def test_lead_opt_handler_moves_uploads_to_evidence_and_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            handler = workspace_workflows.get_workflow_handler("lead_optimization")
            row = {
                "backend": "halo",
                "components": [
                    {
                        "id": "__leadopt_target_upload__",
                        "type": "protein",
                        "leadOptUpload": {"role": "target", "fileName": "rec.pdb", "content": "ATOM REC\n"},
                    }
                ],
                "constraints": [],
                "properties": {},
            }
            captured = handler.capture(row, "lo-1", root, root / "stage")
            self.assertEqual([e.name for e in captured.evidence], ["rec.pdb"])
            self.assertNotIn("content", captured.inputs["components"][0]["leadOptUpload"])

            ev_dir = root / "ev"
            ev_dir.mkdir()
            (ev_dir / "rec.pdb").write_text("ATOM REC\n", encoding="utf-8")
            ws = workspace_archive.Workspace(
                exported_at="2026-12-04T00:00:00+00:00",
                workflow="lead_optimization",
                task=workspace_archive.TaskRecord(id="r3", task_id="lo-1", backend="halo", state="SUCCESS"),
                inputs=captured.inputs,
                result=workspace_archive.ResultArchive(kind="lead_optimization_results", sha256="0" * 64, bytes=10),
                evidence=[
                    workspace_archive.EvidenceFile(name="rec.pdb", role="lead_opt_upload", sha256="0" * 64, bytes=9)
                ],
            )
            restored = handler.restore(ws, "lo-2", ev_dir, root)
            self.assertEqual(restored.components[0]["leadOptUpload"]["content"], "ATOM REC\n")


class WorkspaceRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = Flask(__name__)

    def _build_gateway(self, projects: dict[str, dict], tasks: dict[str, dict], inserted: list[dict], *, fail_insert: bool = False):
        def get_project_task(task_id: str, project_id: str | None = None):
            row = tasks.get(task_id)
            if not row:
                return None
            if project_id and row["project_id"] != project_id:
                return None
            return row

        def insert_imported_task(payload: dict):
            if fail_insert:
                raise RuntimeError("db down")
            row = {"id": f"row-imported-{len(inserted) + 1}", **payload}
            inserted.append(row)
            return row

        task_store = SimpleNamespace(
            get_project_task=get_project_task,
            get_task_scope=lambda task_id, project_id=None: get_project_task(task_id, project_id) and {"id": "row-orig", "project_id": "proj-1", "task_id": task_id},
            get_project=lambda pid: projects.get(pid),
            insert_imported_task=insert_imported_task,
        )
        return SimpleNamespace(
            task_store=task_store,
            auth_service=SimpleNamespace(
                ensure_project_exists=lambda pid: None,
                validate_token=lambda token: SESSION_TOKEN_CONTEXT,
                task_access=lambda user_id, row, write=False: "owner",
            ),
            logger=mock.Mock(),
            _read_project_id_from_query=lambda: "proj-1",
            _authorize_project_read=lambda pid, tok: SESSION_TOKEN_CONTEXT,
            _authorize_submit=lambda pid, tok: SESSION_TOKEN_CONTEXT,
            _record_usage=mock.Mock(),
            _forbidden=lambda msg, tok, action, started, pid: ({"error": msg}, 403),
        )

    def test_export_then_import_roundtrip_and_workflow_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_zip(root / "task-orig_results.zip", {"protenix/output/model_0.cif": b"data_model\n"})
            tpl_dir = root / "protenix" / "task-orig" / "runtime" / "templates"
            tpl_dir.mkdir(parents=True)
            (tpl_dir / "template_comp_1.pdb").write_text("ATOM TPL\n", encoding="utf-8")

            projects = {
                "proj-1": {"id": "proj-1", "name": "Pred", "task_type": "prediction", "backend": "protenix"},
                "proj-aff": {"id": "proj-aff", "name": "Aff", "task_type": "affinity", "backend": "boltz"},
            }
            tasks = {
                "task-orig": {
                    "id": "row-orig",
                    "project_id": "proj-1",
                    "task_id": "task-orig",
                    "name": "Target Complex",
                    "summary": "s1",
                    "task_state": "SUCCESS",
                    "status_text": "Done",
                    "error_text": "",
                    "backend": "protenix",
                    "seed": 7,
                    "protein_sequence": "MKT",
                    "ligand_smiles": "",
                    "components": [
                        {"id": "comp_1", "type": "protein", "sequence": "MKT", "templateUpload": {"fileName": "r.pdb", "format": "pdb"}}
                    ],
                    "constraints": [],
                    "properties": {},
                    "confidence": {"plddt": 91.2},
                    "affinity": {},
                    "structure_name": "model_0.cif",
                    "submitted_at": "2026-12-03T10:00:00+00:00",
                    "completed_at": "2026-12-03T10:05:00+00:00",
                    "duration_seconds": 300.0,
                }
            }
            inserted: list[dict] = []
            gw = self._build_gateway(projects, tasks, inserted)

            with mock.patch.object(task_files, "RESULTS_ROOT", str(root)):
                with self.app.test_request_context("/vbio-api/tasks/task-orig/workspace?project_id=proj-1"):
                    resp, status = workspace_service.export_task_workspace(gw, "task-orig")
                    self.assertEqual(status, 200)
                    self.assertEqual(resp.mimetype, workspace_archive.MEDIA_TYPE)
                    self.assertIn("Target_Complex.vbio", resp.headers["Content-Disposition"])
                    vbio_bytes = resp.get_data()
                    resp.close()

                with self.app.test_request_context(
                    "/vbio-api/workspaces/import",
                    method="POST",
                    data={"project_id": "proj-aff", "file": (io.BytesIO(vbio_bytes), "Target_Complex.vbio")},
                    content_type="multipart/form-data",
                ):
                    resp, status = workspace_service.import_task_workspace(gw)
                    self.assertEqual(status, 400)
                    self.assertIn("does not match", resp.get_json()["error"])

                with self.app.test_request_context(
                    "/vbio-api/workspaces/import",
                    method="POST",
                    data={"project_id": "proj-1", "file": (io.BytesIO(vbio_bytes), "Target_Complex.vbio")},
                    content_type="multipart/form-data",
                ):
                    resp, status = workspace_service.import_task_workspace(gw)
                    self.assertEqual(status, 201)
                    body = resp.get_json()
                    self.assertEqual(body["id"], "row-imported-1")
                    self.assertNotEqual(body["task_id"], "task-orig")

                new_tid = body["task_id"]
                self.assertTrue((root / f"{new_tid}_results.zip").is_file())
                self.assertTrue((root / "workspaces" / new_tid / "templates" / "template_comp_1.pdb").is_file())
                self.assertEqual(inserted[0]["confidence"], {"plddt": 91.2})
                self.assertEqual(inserted[0]["protein_sequence"], "MKT")

                gw_fail = self._build_gateway(projects, tasks, [], fail_insert=True)
                before_root = set(root.iterdir())
                before_ws = set((root / "workspaces").iterdir())
                with self.app.test_request_context(
                    "/vbio-api/workspaces/import",
                    method="POST",
                    data={"project_id": "proj-1", "file": (io.BytesIO(vbio_bytes), "Target_Complex.vbio")},
                    content_type="multipart/form-data",
                ):
                    _resp, status = workspace_service.import_task_workspace(gw_fail)
                    self.assertEqual(status, 503)
                    self.assertEqual(_resp.get_json()["error"], "Unable to verify access")
                self.assertEqual(set(root.iterdir()), before_root)
                self.assertEqual(set((root / "workspaces").iterdir()), before_ws)

    def test_export_cleans_its_temporary_directory_on_every_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_zip(root / "task-done_results.zip", {"model_0.cif": b"data_model\n"})
            tasks = {
                "task-done": {"id": "row-1", "project_id": "proj-1", "task_id": "task-done", "task_state": "SUCCESS",
                              "backend": "protenix", "components": [], "constraints": [], "properties": {}},
                "task-running": {"id": "row-2", "project_id": "proj-1", "task_id": "task-running", "task_state": "RUNNING",
                                 "backend": "protenix", "components": [], "constraints": [], "properties": {}},
                "task-missing": {"id": "row-3", "project_id": "proj-1", "task_id": "task-missing", "task_state": "SUCCESS",
                                 "backend": "protenix", "components": [], "constraints": [], "properties": {}},
            }
            projects = {"proj-1": {"id": "proj-1", "name": "Pred", "task_type": "prediction"}}
            gateway = self._build_gateway(projects, tasks, [])
            self.app.add_url_rule("/w/<task_id>", "w", lambda task_id: workspace_service.export_task_workspace(gateway, task_id))
            client = self.app.test_client()
            export_dir = Path(tempfile.gettempdir())

            def leftover() -> list[str]:
                return sorted(p.name for p in export_dir.glob("vbio-export-*"))

            with mock.patch.object(task_files, "RESULTS_ROOT", str(root)):
                before = leftover()
                outcomes = {("GET", "task-done"): 200, ("GET", "task-running"): 409,
                            ("GET", "task-missing"): 404, ("HEAD", "task-done"): 200}
                for (method, task_id), expected in outcomes.items():
                    response = client.open(f"/w/{task_id}", method=method)
                    self.assertEqual(response.status_code, expected, (method, task_id))
                    response.close()
                    self.assertEqual(leftover(), before, (method, task_id))


if __name__ == "__main__":
    unittest.main()
