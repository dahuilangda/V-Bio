import io
import json
import os
import runpy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1] / "vbio" / "scripts" / "vbio.py"
TOKEN = "test-project-token"


class Gateway(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        content_type = self.headers["Content-Type"]
        if content_type.startswith("application/json"):
            self.server.json_bodies.append((self.path, body))
            if self.path.startswith("/vbio-api/status/batch?"):
                self.respond_batch(json.loads(body)["task_ids"])
                return
            self.respond(*self.server.submit_response)
            return
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\n\r\n".encode() + body
        )
        parts = [
            (part.get_param("name", header="content-disposition"), part.get_payload(decode=True))
            for part in message.iter_parts()
        ]
        self.server.requests.append((self.path, self.headers["X-API-Token"], parts))
        self.respond(*self.server.submit_response)

    def do_DELETE(self):
        self.server.deletes.append((self.path, self.headers["X-API-Token"]))
        self.respond(*self.server.action_response)

    def respond_batch(self, task_ids):
        if any(task_id in getattr(self.server, "status_codes", {}) for task_id in task_ids):
            self.respond(404, b'{"error":"Task not found"}')
            return
        self.respond(200, json.dumps({"statuses": [self.server.status_for(task_id) for task_id in task_ids]}).encode())

    def do_GET(self):
        self.server.requests.append((self.path, self.headers["X-API-Token"]))
        if "/project?" in self.path:
            self.respond(200, self.server.project_response)
        elif "/capabilities?" in self.path:
            self.respond(200, json.dumps(self.server.capabilities).encode())
        elif "/view?" in self.path:
            self.respond(200, self.server.archive)
        elif "/status/" in self.path:
            task_id = self.path.split("/status/")[1].split("?")[0]
            if task_id in getattr(self.server, "status_codes", {}):
                self.respond(self.server.status_codes[task_id], b'{"error":"Task not found"}')
                return
            self.respond(200, json.dumps(self.server.status_for(task_id)).encode())
        elif "/screening?" in self.path:
            self.respond(200, b'{"rows":[]}')
        elif "/tasks/job-1/workspace?" in self.path or "/tasks/job-2/workspace?" in self.path:
            self.respond(200, self.server.workspace_archive)
        elif "/results/job-1?" in self.path or "/results/job-2?" in self.path:
            if getattr(self.server, "archive_delay", 0):
                self.server.archive_delay -= 1
                self.respond(404, b'{"error":"Result not found"}')
            else:
                self.respond(200, self.server.archive)
        else:
            self.respond(404, b'{"error":"Result not found"}')

    def respond(self, status, body):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class ClientTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        gateway = HTTPServer(("127.0.0.1", 0), Gateway)
        self.addCleanup(gateway.server_close)
        self.gateway = gateway
        gateway.requests = []
        gateway.json_bodies = []
        gateway.deletes = []
        gateway.action_response = (200, b'{"revoked": true}')

        def status_for(task_id):
            queue = getattr(gateway, "status_queue", [])
            state, info = queue.pop(0) if queue else ("SUCCESS", {})
            return {"task_id": task_id, "state": state, "info": {**getattr(gateway, "status_info", {}), **info}}

        gateway.status_for = status_for
        gateway.project_response = b'{"project_id":"project+A","workflow":"prediction","can_submit":true}'
        gateway.capabilities = {"engines": {"boltz": {"features": {"cyclic": True}, "cyclic_mode": "native"}}}
        gateway.submit_response = (202, b'{"task_id":"job-1"}')
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as result:
            result.writestr("sample.txt", "mock result")
        gateway.archive = archive.getvalue()
        workspace = io.BytesIO()
        with zipfile.ZipFile(workspace, "w") as ws:
            manifest = {"format": "vbio.workspace", "version": 1, "workflow": "prediction", "task": {"state": "SUCCESS"}}
            ws.writestr("workspace.json", json.dumps(manifest))
            ws.writestr("results.zip", gateway.archive)
        gateway.workspace_archive = workspace.getvalue()
        thread = threading.Thread(target=gateway.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(gateway.shutdown)
        self.env = {
            **os.environ,
            "VBIO_API_BASE": f"http://127.0.0.1:{gateway.server_port}/vbio-api",
            "VBIO_PROJECT_ID": "project+A",
            "VBIO_API_TOKEN": TOKEN,
            "VBIO_CONNECTION_FILE": str(self.root / "connection.json"),
        }
        self.connection_file = self.root / "connection.json"

    def env_without(self, *keys):
        return {key: value for key, value in self.env.items() if key not in keys}

    def cli(self, *args, code=0, stdin=None, env=None):
        result = subprocess.run(
            [sys.executable, str(CLIENT), *args], cwd=self.root, env=env or self.env,
            capture_output=True, text=True, timeout=10, input=stdin,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn(TOKEN, result.stdout + result.stderr)
        return result

    def client_function(self, name):
        with patch.object(sys, "path", [str(CLIENT.parent), *sys.path]):
            return runpy.run_path(str(CLIENT))[name]

    def manifest(self, workflow="prediction", fields=None, files=None):
        if files is None:
            files = {"yaml_file": 'input ,; ".yaml'}
        for names in files.values():
            for name in names if isinstance(names, list) else [names]:
                (self.root / name).write_text(name, encoding="utf-8")
        (self.root / "job.json").write_text(json.dumps({
            "workflow": workflow, "fields": {"backend": "boltz", **(fields or {})}, "files": files,
        }), encoding="utf-8")

    def test_offline_draft_needs_no_credentials(self):
        self.manifest()
        for key in ("VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN"):
            self.env.pop(key)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertIsNone(preview["fields"]["project_id"])
        self.assertEqual(set(preview["missing_environment"]), {
            "VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN",
        })
        self.assertFalse(self.gateway.requests)
        error = self.cli("submit", "job.json", code=1).stderr
        self.assertIn("VBIO_API_TOKEN", error)
        self.assertNotIn("duplicate submission", error)

    def test_command_builder_multipart_routes(self):
        cases = [
            ("prediction", "/predict", {"task_name": "@literal"},
             {"yaml_file": 'input ,; ".yaml', "template_files": ["one.cif", "two.cif"]}),
            ("virtual_screening", "/predict", {},
             {"yaml_file": "screening.yaml", "compounds_file": "library.csv"}),
            ("affinity", "/api/boltz2score", {"mode": "score"},
             {"protein_file": "protein.pdb", "ligand_file": "ligand.sdf"}),
        ]
        for workflow, route, fields, files in cases:
            with self.subTest(workflow=workflow):
                self.manifest(workflow, fields, files)
                before = len(self.gateway.requests)
                preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
                self.assertEqual(preview["route"], route)
                self.assertEqual(len(self.gateway.requests), before)
                self.assertEqual(json.loads(self.cli("submit", "job.json").stdout)["task_id"], "job-1")
                path, token, parts = self.gateway.requests[-1]
                self.assertEqual((path, token), ("/vbio-api" + route, TOKEN))
                self.assertIn(("project_id", b"project+A"), parts)
                self.assertEqual(("workflow", workflow.encode()) in parts, workflow != "affinity")
                for key, values in files.items():
                    for value in values if isinstance(values, list) else [values]:
                        self.assertIn((key, value.encode()), parts)
                if workflow == "prediction":
                    self.assertIn(("task_name", b"@literal"), parts)

    def test_peptide_design_does_not_fall_back_to_prediction(self):
        self.manifest("peptide_design")
        error = self.cli("submit", "job.json", "--dry-run", code=1).stderr
        self.assertIn("peptide_design_options", error)
        self.assertFalse(self.gateway.requests)

    def test_d_peptide_docking_modes(self):
        for mode in ("fixed", "fit"):
            options = {"peptideChirality": "d", "peptideDockingMode": mode}
            fields = {"backend": "protenix2dock", "peptide_design_options": options, "peptide_design_target_chain": "A"}
            self.manifest("peptide_design", fields)
            preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
            self.assertEqual(preview["fields"]["peptide_design_options"], options)
        for key, value in (("peptideChirality", "l"), ("peptideProposerBackend", "rfd4"),
                           ("peptideDockingMode", "unknown")):
            fields["peptide_design_options"] = {**options, key: value}
            self.manifest("peptide_design", fields)
            self.cli("submit", "job.json", "--dry-run", code=1)
        self.manifest("peptide_design", {**fields, "backend": "mol1", "peptide_design_options": options})
        self.cli("submit", "job.json", "--dry-run", code=1)
        for mode in ("fixed", "fit"):
            offline = {**options, "peptideDockingMode": mode}
            self.manifest("peptide_design", {**fields, "backend": "protenix", "peptide_design_options": offline})
            self.assertIn("Protenix2Dock", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_peptide_objectives_are_independent(self):
        for permeability in (False, True):
            for solubility in (False, True):
                options = {"peptideOralDelivery": permeability, "peptideSolubility": solubility,
                           "peptideDesignMode": "cyclic", "peptideLengthMin": 6, "peptideLengthMax": 12}
                fields = {"backend": "protenix2dock", "peptide_design_options": options, "peptide_design_target_chain": "A"}
                self.manifest("peptide_design", fields)
                preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
                self.assertEqual(preview["fields"]["peptide_design_options"], options)
        self.assertFalse(self.gateway.requests)

    def test_oral_design_preview_and_multipart(self):
        options = {"peptideOralDelivery": True, "peptideDesignMode": "cyclic",
                   "peptideLengthMin": 6, "peptideLengthMax": 10,
                   "peptideUseInitialSequence": True, "peptideInitialSequence": "ALPFAVIL"}
        fields = {"backend": "protenix2dock", "peptide_design_options": options, "peptide_design_target_chain": "A"}
        self.manifest("peptide_design", fields)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["fields"]["peptide_design_options"], options)
        self.assertFalse(self.gateway.requests)
        self.cli("submit", "job.json")
        path, _, parts = self.gateway.requests[-1]
        self.assertTrue(path.endswith("/predict"))
        form = dict(parts)
        self.assertEqual(form["workflow"], b"peptide_design")
        self.assertEqual(form["peptide_design_target_chain"], b"A")
        self.assertEqual(json.loads(form["peptide_design_options"]), options)

    def test_oral_design_with_custom_residues(self):
        options = {"peptideOralDelivery": True, "peptideDesignMode": "cyclic", "peptideLengthMin": 6,
                   "peptideLengthMax": 10, "peptideFixedModifications": [{"position": 2, "ccd": "XAA"}],
                   "peptideResiduePool": [{"kind": "custom", "code": "XAA"}], "peptideNonNaturalMax": 1}
        fields = {"backend": "protenix", "peptide_design_options": options, "peptide_design_target_chain": "A"}
        self.manifest("peptide_design", fields)
        self.assertIn("custom_ccd_molecules", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        fields["custom_ccd_molecules"] = [{"ccd": "XAA", "smiles": "N[C@@H](CCCC)C(=O)O", "kind": "residue"}]
        self.manifest("peptide_design", fields)
        self.cli("submit", "job.json")
        form = dict(self.gateway.requests[-1][2])
        self.assertEqual(json.loads(form["custom_ccd_molecules"]), fields["custom_ccd_molecules"])
        self.assertEqual(json.loads(form["peptide_design_options"]), options)

    def test_fixed_residues_from_web_drafts(self):
        custom = {"ccd": "U123456", "smiles": "N[C@@H](CC)C(=O)O"}
        mods = [{"position": pos, "ccd": custom["ccd"], "custom": custom} for pos in (2, 4)]
        options = {"peptideDesignMode": "cyclic", "peptideSolubility": True, "peptideFixedModifications": mods}
        fields = {"backend": "protenix", "peptide_design_options": options, "peptide_design_target_chain": "A"}
        self.manifest("peptide_design", fields)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["fields"]["custom_ccd_molecules"], [custom])
        mods[1]["custom"] = dict(custom, smiles="NCC(=O)O")
        self.manifest("peptide_design", fields)
        self.assertIn("Conflicting structures", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        mods[1]["position"] = 2
        self.manifest("peptide_design", fields)
        self.assertIn("distinct fixed positions", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_fixed_custom_residue_without_sampling(self):
        options = {"peptideOralDelivery": True, "peptideSolubility": True, "peptideDesignMode": "cyclic",
                   "peptideLengthMin": 6, "peptideLengthMax": 10,
                   "peptideFixedModifications": [{"position": 3, "ccd": "U123456"}]}
        definitions = [{"ccd": "U123456", "smiles": "N[C@@H](CC)C(=O)O", "kind": "residue"}]
        self.manifest("peptide_design", {"backend": "protenix", "peptide_design_options": options,
                                        "peptide_design_target_chain": "A", "custom_ccd_molecules": definitions})
        self.cli("submit", "job.json")
        form = dict(self.gateway.requests[-1][2])
        self.assertEqual(json.loads(form["custom_ccd_molecules"]), definitions)
        self.assertEqual(json.loads(form["peptide_design_options"]), options)

    def test_bicyclic_oral_design_requires_a_pocket_and_seed_space(self):
        options = {"peptideOralDelivery": True, "peptideDesignMode": "bicyclic",
                   "peptideLengthMin": 8, "peptideLengthMax": 12, "peptideSequenceMask": "XXXXXXXXXXXX"}
        fields = {"backend": "protenix2dock", "peptide_design_options": options,
                  "peptide_design_target_chain": "A"}
        self.manifest("peptide_design", fields)
        self.assertIn("pocket", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        options["peptidePocketResidues"] = "A:41,A:92"
        self.manifest("peptide_design", fields)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["fields"]["peptide_design_options"], options)
        options.update(peptideSolubility=True, peptideOralDelivery=False)
        self.manifest("peptide_design", fields)
        self.cli("submit", "job.json", "--dry-run")
        options["peptideSequenceMask"] = "AAXXXXXX"
        self.manifest("peptide_design", fields)
        self.assertIn("seed", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_invalid_oral_design_stays_offline(self):
        for key, value in (("peptideOralDelivery", "false"), ("peptideLengthMax", 13),
                           ("peptideDesignMode", "linear"), ("peptideDesignMode", "bicyclic"),
                           ("peptideChirality", "d"),
                           ("peptideUseInitialSequence", True), ("peptideInitialSequence", "AALPIV"),
                           ("peptideFixedModifications", [1])):
            with self.subTest(key=key, value=value):
                options = {"peptideDesignMode": "cyclic", "peptideLengthMin": 8,
                           "peptideLengthMax": 12, "peptideOralDelivery": True, key: value}
                self.manifest("peptide_design", {"backend": "protenix2dock", "peptide_design_options": options,
                                                 "peptide_design_target_chain": "A"})
                self.cli("submit", "job.json", code=1)
        self.assertFalse(self.gateway.requests)

    RFD4_UPLOADS = {"yaml_file": "input.yaml", "template_files": "target.pdb"}
    CONNECTION_KEYS = ("VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN")

    def rfd4(self, backend="mol1", **options):
        return {"backend": backend, "peptide_design_target_chain": "A",
                "peptide_design_options": {"peptideProposerBackend": "rfd4", **options}}

    def test_rfd4_design_needs_the_target_structure_as_an_upload(self):
        fields = self.rfd4()
        self.manifest("peptide_design", fields)
        self.assertIn("target structure", self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
        self.cli("submit", "job.json")
        form = dict(self.gateway.requests[-1][2])
        self.assertEqual(form["backend"], b"mol1")
        self.assertEqual(json.loads(form["peptide_design_options"]), fields["peptide_design_options"])
        self.assertIn(("template_files", b"target.pdb"), self.gateway.requests[-1][2])

    def test_rfd4_proposes_and_another_engine_scores(self):
        for fields, message in (
            ({"backend": "rfd4", "peptide_design_target_chain": "A",
              "peptide_design_options": {"peptideDesignMode": "linear"}}, "does not score"),
            (self.rfd4(peptideScorerBackend="rfd4"), "cannot score"),
            (self.rfd4(peptideDesignMode="cyclic"), "Protenix scoring engine"),
        ):
            with self.subTest(fields=fields):
                self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        fields = self.rfd4(backend="rfd4", peptideScorerBackend="protenix2dock", peptideDesignMode="cyclic")
        self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual((preview["fields"]["backend"], preview["route"]), ("rfd4", "/predict"))
        self.assertFalse(self.gateway.requests)

    def test_rfd4_candidates_are_ranked_for_the_objectives_outside_the_profile_window(self):
        fields = self.rfd4(backend="protenix2dock", peptideOralDelivery=True, peptideSolubility=True,
                           peptideDesignMode="cyclic", peptideLengthMin=16, peptideLengthMax=22)
        self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["fields"]["peptide_design_options"], fields["peptide_design_options"])
        for options, message in (
            ({"peptideDesignMode": "linear"}, "cyclic or bicyclic"),
            ({"peptideChirality": "d"}, "L chirality"),
        ):
            with self.subTest(options=options):
                self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **{
                    **fields["peptide_design_options"], **options}), self.RFD4_UPLOADS)
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_a_manifest_takes_the_fields_the_command_builder_sends(self):
        options = {"peptideDesignMode": "cyclic", "peptideChirality": "l", "peptideProposerBackend": "rfd4",
                   "peptideScorerBackend": "protenix2dock", "peptideLengthMin": 16, "peptideLengthMax": 20,
                   "peptideIterations": 6, "peptidePopulationSize": 16, "peptideEliteSize": 4,
                   "peptideOralDelivery": True, "peptideSolubility": True}
        fields = {"backend": "rfd4", "priority": "default", "use_msa_server": True, "msa_mode": "auto",
                  "peptide_design_target_chain": "A", "peptide_design_options": options}
        self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["route"], "/predict")
        self.assertEqual({key: preview["fields"][key] for key in fields}, fields)
        self.assertEqual(preview["fields"]["workflow"], "peptide_design")
        self.cli("submit", "job.json")
        form = dict(self.gateway.requests[-1][2])
        self.assertEqual((form["backend"], form["workflow"], form["priority"]), (b"rfd4", b"peptide_design", b"default"))
        self.assertEqual(json.loads(form["peptide_design_options"]), options)

    def test_rfd4_bicyclic_design_takes_a_seed_of_fixed_residues(self):
        options = {"peptideDesignMode": "bicyclic", "peptideSequenceMask": "AARFKVWW",
                   "peptidePocketResidues": "A:41,A:92", "peptideLengthMin": 16, "peptideLengthMax": 16}
        self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **options), self.RFD4_UPLOADS)
        self.cli("submit", "job.json", "--dry-run")
        for change, message in (
            ({"peptideSequenceMask": "AAXCXXXWW"}, "without Cys or X"),
            ({"peptideBicyclicLinkerCcd": "SEZ"}, "ZBR linker"),
            ({"peptideLengthMin": 12}, "seven residues beyond the seed"),
            ({"peptidePocketResidues": ""}, "pocket"),
        ):
            with self.subTest(change=change):
                self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **{**options, **change}),
                              self.RFD4_UPLOADS)
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_the_saved_connection_is_used_when_the_environment_holds_none(self):
        env = self.env_without(*self.CONNECTION_KEYS)
        saved = {"VBIO_API_BASE": self.env["VBIO_API_BASE"], "VBIO_PROJECT_ID": "project+B",
                 "VBIO_API_TOKEN": "saved-project-token"}
        self.assertIn("VBIO_API_BASE", self.cli("project", code=1, env=env).stderr)
        result = self.cli("connection", "save", stdin=json.dumps(saved), env=env)
        self.assertNotIn("saved-project-token", result.stdout + result.stderr)
        saved_to = json.loads(result.stdout)
        self.assertEqual((saved_to["saved"], saved_to["VBIO_PROJECT_ID"]), (str(self.connection_file), "project+B"))
        self.assertEqual(self.connection_file.stat().st_mode & 0o777, 0o600)
        self.cli("project", env=env)
        self.assertEqual(self.gateway.requests[-1], ("/vbio-api/project?project_id=project%2BB", "saved-project-token"))

    def test_the_environment_replaces_the_saved_connection_as_a_whole(self):
        env = self.env_without(*self.CONNECTION_KEYS)
        self.cli("connection", "save", stdin=json.dumps(dict(zip(self.CONNECTION_KEYS, (
            self.env["VBIO_API_BASE"], "project+B", "saved-project-token")))), env=env)
        self.cli("project")
        self.assertEqual(self.gateway.requests[-1], ("/vbio-api/project?project_id=project%2BA", TOKEN))
        error = self.cli("project", code=1, env={**env, "VBIO_API_TOKEN": TOKEN}).stderr
        self.assertIn("VBIO_API_BASE, VBIO_PROJECT_ID", error)

    def test_a_saved_connection_readable_by_others_is_refused(self):
        env = self.env_without(*self.CONNECTION_KEYS)
        self.connection_file.write_text(json.dumps(dict(zip(self.CONNECTION_KEYS, (
            self.env["VBIO_API_BASE"], "project+A", TOKEN)))))
        self.connection_file.chmod(0o644)
        self.assertIn("readable by other users", self.cli("project", code=1, env=env).stderr)
        self.assertFalse(self.gateway.requests)

    def test_connection_clear_removes_the_saved_connection(self):
        env = self.env_without(*self.CONNECTION_KEYS)
        self.cli("connection", "save", stdin=json.dumps(dict(zip(self.CONNECTION_KEYS, (
            self.env["VBIO_API_BASE"], "project+A", TOKEN)))), env=env)
        self.assertTrue(self.connection_file.exists())
        self.assertEqual(json.loads(self.cli("connection", "clear", env=env).stdout)["existed"], True)
        self.assertFalse(self.connection_file.exists())
        self.assertEqual(json.loads(self.cli("connection", "clear", env=env).stdout)["existed"], False)

    def test_connection_save_rejects_what_it_cannot_use(self):
        env = self.env_without(*self.CONNECTION_KEYS)
        for payload in ('{"VBIO_API_TOKEN": "t"}', "not json",
                        '{"VBIO_API_BASE": "http://10.0.0.1/vbio-api", "OTHER": "p"}',
                        json.dumps(dict(zip(self.CONNECTION_KEYS, ("http://example.com/vbio-api", "p", "t"))))):
            with self.subTest(payload=payload):
                self.cli("connection", "save", code=1, stdin=payload, env=env)
                self.assertFalse(self.connection_file.exists())

    def test_the_connection_file_location_follows_the_environment(self):
        connection_file = self.client_function("connection_file")
        with patch.dict(os.environ, {"VBIO_CONNECTION_FILE": "/tmp/elsewhere.json"}):
            self.assertEqual(str(connection_file()), "/tmp/elsewhere.json")
        with patch.dict(os.environ, {"VBIO_CONNECTION_FILE": "", "HOME": str(self.root)}):
            self.assertEqual(connection_file(), self.root / ".vbio" / "connection.json")

    def test_rejection_and_uncertain_submission(self):
        self.manifest()
        self.gateway.submit_response = (403, json.dumps({"error": f"Invalid token {TOKEN}"}).encode())
        error = self.cli("submit", "job.json", code=1).stderr
        self.assertIn("HTTP 403. Invalid token [redacted]", error)
        self.assertNotIn("duplicate submission", error)
        self.gateway.submit_response = (504, b'{"error":"Upstream runtime request timed out"}')
        self.assertIn("duplicate submission", self.cli("submit", "job.json", code=1).stderr)
        self.gateway.submit_response = (202, b'{"accepted":true}')
        self.assertIn("duplicate submission", self.cli("submit", "job.json", code=1).stderr)
        self.assertEqual(len(self.gateway.requests), 3)

    def test_switching_drafts_requires_a_current_approval(self):
        self.manifest(fields={"task_name": "A"}, files={"yaml_file": "input.yaml"})
        (self.root / "job.json").rename(self.root / "a.json")
        upload = self.root / "input.yaml"
        original = b"# opaque Builder export\r\n"
        upload.write_bytes(original)
        approved = json.loads(self.cli("submit", "a.json", "--dry-run").stdout)["preview_id"]
        draft = json.loads((self.root / "a.json").read_text())
        draft["fields"]["task_name"] = "B"
        (self.root / "b.json").write_text(json.dumps(draft))
        self.assertIn("stale", self.cli("submit", "b.json", "--approved-preview", approved, code=1).stderr)
        upload.write_bytes(b"# edited input\n")
        self.assertIn("stale", self.cli("submit", "a.json", "--approved-preview", approved, code=1).stderr)
        upload.write_bytes(original)
        self.env["VBIO_PROJECT_ID"] = "another-project"
        self.assertIn("stale", self.cli("submit", "a.json", "--approved-preview", approved, code=1).stderr)
        self.assertFalse(self.gateway.requests)
        self.env["VBIO_PROJECT_ID"] = "project+A"
        self.cli("submit", "a.json", "--approved-preview", approved)
        self.assertIn(("yaml_file", original), self.gateway.requests[0][2])

    def test_project_check_is_read_only(self):
        project = json.loads(self.cli("project").stdout)
        self.assertEqual(project["workflow"], "prediction")
        self.assertTrue(project["can_submit"])
        self.assertEqual(self.gateway.requests, [
            ("/vbio-api/project?project_id=project%2BA", TOKEN)
        ])

    def test_capabilities_come_from_the_runtime(self):
        self.assertEqual(json.loads(self.cli("capabilities").stdout), self.gateway.capabilities)
        self.assertEqual(self.gateway.requests[-1], ("/vbio-api/capabilities?project_id=project%2BA", TOKEN))

    def test_residues_are_resolved_for_the_engine(self):
        molecules = [{"smiles": "NCC(=O)O", "base_residue": "G"}]
        (self.root / "residues.json").write_text(json.dumps(molecules))
        resolved = {"backend": "protenix", "molecules": [dict(molecules[0], ccd="U1A2B3C4", kind="residue")]}
        self.gateway.submit_response = (200, json.dumps(resolved).encode())

        self.assertEqual(json.loads(self.cli("residues", "residues.json", "--backend", "protenix").stdout), resolved)

        path, body = self.gateway.json_bodies[-1]
        self.assertEqual(path, "/vbio-api/ccd/resolve?project_id=project%2BA")
        self.assertEqual(json.loads(body), {"backend": "protenix", "molecules": molecules})

    def test_a_rejected_resolution_surfaces_the_engine_message(self):
        (self.root / "residues.json").write_text(json.dumps([{"smiles": "CCO"}]))
        self.gateway.submit_response = (400, b'{"error": "Custom residue must contain a terminal carboxyl group C(=O)O."}')
        error = self.cli("residues", "residues.json", "--backend", "boltz", code=1).stderr
        self.assertIn("HTTP 400. Custom residue must contain a terminal carboxyl", error)
        self.assertNotIn("duplicate submission", error)

    def test_metrics_reads_compact_view_without_saving_an_archive(self):
        self.assertEqual(json.loads(self.cli("metrics", "job-1").stdout), {"metrics": None})
        archive = io.BytesIO()
        metrics = {"interface_sc": 0.6, "pair_ipsae": [{"a_to_b": 0.7, "b_to_a": 0.5}]}
        with zipfile.ZipFile(archive, "w") as result:
            result.writestr("compact_metrics.json", json.dumps(metrics))
        self.gateway.archive = archive.getvalue()
        self.assertEqual(json.loads(self.cli("metrics", "job-1").stdout), {"metrics": metrics})
        self.assertEqual(self.gateway.requests[-1], (
            "/vbio-api/results/job-1/view?project_id=project%2BA", TOKEN
        ))
        self.assertFalse((self.root / "vbio-results").exists())

    def test_task_reads_and_zip(self):
        self.assertEqual(json.loads(self.cli("status", "job-1").stdout)["state"], "SUCCESS")
        self.assertEqual(self.gateway.json_bodies[-1], ("/vbio-api/status/batch?project_id=project%2BA", b'{"task_ids": ["job-1"]}'))
        self.assertEqual(json.loads(self.cli("screening", "job-1").stdout), {"rows": []})
        self.cli("results", "job-1", "out.zip")
        self.assertEqual((self.root / "out.zip").read_bytes(), self.gateway.archive)
        self.cli("results", "job-1", "out.zip", code=1)
        self.assertIn("Result not found", self.cli("results", "unknown", "missing.zip", code=1).stderr)
        self.assertFalse((self.root / "missing.zip").exists())

    def test_connection_from_conversation_overrides_environment_as_a_unit(self):
        self.manifest()
        connection = {key: self.env.pop(key) for key in (
            "VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN",
        )}
        self.env["VBIO_PROJECT_ID"] = "other-project"
        placeholder = {**connection, "VBIO_API_TOKEN": "<YOUR_API_TOKEN>"}
        preview = self.cli("--connection-stdin", "submit", "job.json", "--dry-run",
                           stdin=json.dumps(placeholder))
        self.assertEqual(json.loads(preview.stdout)["missing_environment"], ["VBIO_API_TOKEN"])
        self.assertFalse(self.gateway.requests)
        self.cli("--connection-stdin", "submit", "job.json", stdin=json.dumps(connection))
        self.assertIn(("project_id", b"project+A"), self.gateway.requests[-1][2])
        self.cli("--connection-stdin", "results", "job-1", stdin=json.dumps(connection))
        self.assertTrue((self.root / "vbio-results" / "vbio-job-1.zip").is_file())

    def test_private_gateway_ignores_environment_proxy(self):
        env = dict(self.env, http_proxy="http://127.0.0.1:1", no_proxy="", NO_PROXY="")
        self.cli("project", env=env)
        self.assertEqual(len(self.gateway.requests), 1)
        local = self.client_function("local_gateway")
        for host in ("localhost", "::1", "127.0.0.1", "172.17.3.200", "10.0.0.2", "192.168.1.1"):
            self.assertTrue(local(host))
        for host in ("example.org", "172.32.0.1", "10.0.0.1.example.org"):
            self.assertFalse(local(host))

    def test_connection_save_replaces_symlink_without_writing_through_it(self):
        original = self.root / "original"
        original.write_text("unchanged")
        self.connection_file.symlink_to(original)
        settings = {key: self.env[key] for key in self.CONNECTION_KEYS}
        self.cli("connection", "save", stdin=json.dumps(settings))
        self.assertEqual(original.read_text(), "unchanged")
        self.assertFalse(self.connection_file.is_symlink())
        self.assertEqual(self.connection_file.stat().st_mode & 0o777, 0o600)

    def test_prediction_mode_and_seed_match_the_preview(self):
        ids = set()
        for mode in ("fixed", "fit", "score"):
            fields = {"backend": "protenix2dock", "protenix2dock_mode": mode, "seed": 0}
            self.manifest(fields=fields, files={"yaml_file": "inputs.yaml", "template_files": "model.cif"})
            preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
            ids.add(preview["preview_id"])
            self.cli("submit", "job.json", "--approved-preview", preview["preview_id"])
            parts = self.gateway.requests[-1][2]
            self.assertIn(("protenix2dock_mode", mode.encode()), parts)
            self.assertIn(("seed", b"0"), parts)
        self.assertEqual(len(ids), 3)

    def test_invalid_prediction_fields_fail_offline(self):
        for fields in ({"seed": -1}, {"seed": True}, {"seed": 1.5}, {"protenix2dock_mode": "fixed"},
                       *({"backend": "protenix2dock", "protenix2dock_mode": mode}
                         for mode in ("unknown", "fit", "score"))):
            self.manifest(fields=fields)
            self.cli("submit", "job.json", code=1)
        self.assertFalse(self.gateway.requests)

    def test_internal_gateway_http(self):
        validate = self.client_function("validate_api_base")
        validate("http://172.17.3.200:5173/vbio-api")
        with self.assertRaisesRegex(ValueError, "Use HTTPS"):
            validate("http://example.org/vbio-api")

    def test_default_download_stays_in_client_workspace(self):
        destination = self.root / "vbio-results" / "vbio-job-1.zip"
        result = self.cli("results", "job-1")
        self.assertEqual(result.stdout.strip(), str(destination))
        self.assertEqual(destination.read_bytes(), self.gateway.archive)
        count = len(self.gateway.requests)
        self.cli("results", "job-1", code=1)
        self.assertEqual(len(self.gateway.requests), count)


    def test_two_tasks_keep_separate_status_and_download_paths(self):
        self.manifest(fields={"task_name": "Ubiquitin A"})
        self.cli("submit", "job.json")
        self.gateway.submit_response = (202, b'{"task_id":"job-2"}')
        self.manifest(fields={"task_name": "Ubiquitin B"})
        self.cli("submit", "job.json")
        self.gateway.status_queue = [
            ("PENDING", {"message": "Waiting in queue"}),
            ("PROGRESS", {"progress_percent": 30, "estimated_remaining_seconds": 12}),
            ("SUCCESS", {"completed_at": "2026-11-27T00:05:00Z"}),
        ]
        self.gateway.archive_delay = 1
        output = self.cli("wait", "job-1", "--interval", "1", "--timeout", "8").stdout
        events = [json.loads(line) for line in output.splitlines()]
        self.assertEqual([event["state"] for event in events], ["PENDING", "PROGRESS", "SUCCESS", "SUCCESS"])
        self.assertIsNone(events[0]["estimated_remaining_seconds"])
        self.assertEqual(events[1]["estimated_remaining_seconds"], 12)
        self.assertEqual(events[1]["progress_percent"], 30)
        self.assertNotIn("result_path", events[2])
        self.assertTrue(Path(events[3]["result_path"]).is_file())
        self.cli("wait", "job-2", "--interval", "1", "--timeout", "5")
        self.env.pop("VBIO_API_TOKEN")
        tasks = {row["task_id"]: row for row in json.loads(self.cli("tasks").stdout)}
        for i, name in ((1, "Ubiquitin A"), (2, "Ubiquitin B")):
            row = tasks[f"job-{i}"]
            self.assertEqual(row["task_name"], name)
            self.assertEqual(row["state"], "SUCCESS")
            self.assertEqual(Path(row["result_path"]).name, f"vbio-job-{i}.zip")
            self.assertTrue(row["result_file_exists"])
        self.assertNotIn("estimated_remaining_seconds", tasks["job-1"])
        self.assertEqual(sum(path.startswith("/vbio-api/results/job-1?") for path, *_ in self.gateway.requests), 2)
        self.env["VBIO_API_TOKEN"] = TOKEN
        self.cli("wait", "job-1", "--timeout", "5")
        self.assertEqual(sum(path.startswith("/vbio-api/results/job-1?") for path, *_ in self.gateway.requests), 2)

    def test_wait_timeout_and_terminal_failure_never_download_or_resubmit(self):
        self.gateway.status_queue = [
            ("PENDING", {}), ("FAILURE", {"exc_message": ["Invalid input", TOKEN]}),
        ]
        pending = [json.loads(line) for line in self.cli(
            "wait", "job-1", "--interval", "3", "--timeout", "1", code=4
        ).stdout.splitlines()]
        self.assertEqual(pending[-1], {"task_id": "job-1", "state": "PENDING", "wait": "ended"})
        failed = json.loads(self.cli("wait", "job-1", "--timeout", "5", code=3).stdout)
        self.assertEqual(failed["state"], "FAILURE")
        self.assertEqual(failed["status_message"], "Invalid input [redacted]")
        self.assertTrue(all(path.startswith("/vbio-api/status/") for path, *_ in self.gateway.requests))
        self.assertFalse((self.root / "vbio-results").exists())


    def test_stats_reads_local_records_offline(self):
        self.manifest()
        self.cli("submit", "job.json")
        completed = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        self.gateway.status_queue = [("SUCCESS", {"completed_at": completed})]
        self.cli("status", "job-1")
        for key in ("VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN"):
            self.env.pop(key)
        before = len(self.gateway.requests)
        report = self.cli("stats").stdout
        self.assertEqual(len(self.gateway.requests), before)
        self.assertIn("V-Bio task statistics", report)
        self.assertIn("SUCCESS", report)
        self.assertIn("workflow  prediction", report)
        self.assertIn("engine    boltz", report)
        self.assertIn("median", report)
        self.assertIn("VBIO_API_TOKEN", self.cli("stats", "--refresh", code=1).stderr)

    def test_stats_refresh_updates_active_tasks(self):
        self.manifest()
        self.cli("submit", "job.json")
        report = self.cli("stats", "--refresh").stdout
        self.assertIn("SUCCESS", report)
        self.assertEqual(self.gateway.json_bodies[-1][0], "/vbio-api/status/batch?project_id=project%2BA")
        self.assertNotIn(TOKEN, report)

    def test_stats_on_empty_workspace_needs_no_credentials(self):
        for key in ("VBIO_API_BASE", "VBIO_PROJECT_ID", "VBIO_API_TOKEN"):
            self.env.pop(key)
        self.assertIn("No V-Bio tasks", self.cli("stats").stdout)

    def test_workspace_export_and_import(self):
        exported = Path(self.cli("workspace", "job-1").stdout.strip())
        self.assertEqual(exported, self.root / "vbio-results" / "vbio-job-1.vbio")
        self.assertEqual(exported.read_bytes(), self.gateway.workspace_archive)
        self.assertEqual(self.gateway.requests[-1], ("/vbio-api/tasks/job-1/workspace?project_id=project%2BA", TOKEN))

        via_results = Path(self.cli("results", "job-1", "custom.vbio", "--format", "vbio").stdout.strip())
        self.assertEqual(via_results, self.root / "custom.vbio")

        self.gateway.submit_response = (
            201,
            json.dumps({
                "id": "row-9",
                "project_id": "project+A",
                "task_id": "job-imported",
                "workflow": "prediction",
                "name": "Target Complex",
                "backend": "protenix",
                "state": "SUCCESS",
            }).encode(),
        )
        imported = json.loads(self.cli("import", "custom.vbio").stdout)
        self.assertEqual(imported["task_id"], "job-imported")
        path, token, parts = self.gateway.requests[-1]
        self.assertEqual((path, token), ("/vbio-api/workspaces/import", TOKEN))
        self.assertIn(("project_id", b"project+A"), parts)
        self.assertIn(("file", self.gateway.workspace_archive), parts)

        tasks = {row["task_id"]: row for row in json.loads(self.cli("tasks").stdout)}
        self.assertTrue(tasks["job-imported"]["workspace_file_exists"])
        self.assertEqual(tasks["job-imported"]["workflow"], "prediction")

        (self.root / "bad.vbio").write_bytes(self.gateway.archive)
        self.assertIn("valid V-Bio workspace", self.cli("import", "bad.vbio", code=1).stderr)

    def test_wait_can_download_vbio_workspace(self):
        self.gateway.status_queue = [("SUCCESS", {})]
        events = [
            json.loads(line)
            for line in self.cli("wait", "job-1", "--format", "vbio", "--interval", "1", "--timeout", "5").stdout.splitlines()
        ]
        self.assertTrue(events[-1]["workspace_path"].endswith("vbio-job-1.vbio"))
        self.assertTrue(Path(events[-1]["workspace_path"]).is_file())

    def test_stats_durations_cover_successful_tasks_only(self):
        render_stats = self.client_function("render_stats")
        base = {"api_base": "https://gateway/vbio-api", "project_id": "project+A", "workflow": "prediction",
                "backend": "boltz", "submitted_at": "2026-11-27T00:00:00+00:00"}
        records = [
            {**base, "task_id": "fast", "state": "SUCCESS", "completed_at": "2026-11-27T00:10:00+00:00"},
            {**base, "task_id": "slow", "state": "SUCCESS", "completed_at": "2026-11-27T00:30:00+00:00"},
            {**base, "task_id": "failed", "state": "FAILURE", "completed_at": "2026-11-27T10:00:00+00:00"},
        ]
        self.assertIn("duration  2 succeeded: median 20m, p90 30m, range 10m–30m", render_stats(records))

    def test_stats_accepts_completion_times_without_an_offset(self):
        render_stats = self.client_function("render_stats")
        record = {"api_base": "https://gateway/vbio-api", "project_id": "project+A", "task_id": "job-1",
                  "state": "SUCCESS", "submitted_at": "2026-11-27T00:00:00+00:00",
                  "completed_at": "2026-11-27T00:05:00"}
        self.assertIn("duration  1 succeeded: median 5m", render_stats([record]))

    def test_stats_refresh_only_contacts_the_configured_gateway(self):
        other = HTTPServer(("127.0.0.1", 0), Gateway)
        self.addCleanup(other.server_close)
        other.requests = []
        thread = threading.Thread(target=other.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(other.shutdown)
        history = self.client_function("TaskHistory")(self.root)
        for task_id, base in (("job-9", f"http://127.0.0.1:{other.server_port}/vbio-api"),
                              ("job-missing", self.env["VBIO_API_BASE"])):
            history.save(base, "project+A", task_id, state="PENDING", workflow="prediction",
                         backend="boltz", task_name=task_id)
        self.gateway.status_codes = {"job-missing": 404}
        self.manifest()
        self.cli("submit", "job.json")
        report = self.cli("stats", "--refresh")
        self.assertFalse(other.requests)
        self.assertIn("Refreshed 1/2 active task(s)", report.stderr)
        self.assertIn("Not refreshed: job-missing: Gateway returned HTTP 404. Task not found", report.stderr)
        self.assertIn("1 active task(s) recorded for other gateways", report.stderr)
        states = {row["task_id"]: row["state"] for row in json.loads(self.cli("tasks").stdout)}
        self.assertEqual(states, {"job-1": "SUCCESS", "job-9": "PENDING", "job-missing": "PENDING"})

    def test_affinity_validation_names_the_mode_and_the_cause(self):
        self.manifest("affinity", {}, {"protein_file": "protein.pdb", "ligand_file": "ligand.sdf"})
        error = self.cli("submit", "job.json", "--dry-run", code=1).stderr
        for mode in ("score", "pose", "refine", "interface", "dock"):
            self.assertIn(mode, error)
        self.manifest("affinity", {"mode": "pose"}, {"protein_file": "protein.pdb"})
        self.assertIn("Affinity mode pose requires ligand_smiles or a ligand_file",
                      self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        dock = {"mode": "dock", "ligand_smiles": "CCO", "center_x": "1", "center_y": "2", "center_z": "3",
                "size_x": "22"}
        box = {**dock, "size_y": "22", "size_z": "22"}
        for fields, files, message in (
            (dock, {"protein_file": "protein.pdb"}, "size_x, size_y and size_z together"),
            ({**dock, "size_y": "22", "size_z": "0"}, {"protein_file": "protein.pdb"}, "must be positive"),
            (box, {"protein_file": "protein.pdb", "ligand_file": "ligand.sdf"}, "remove ligand_file"),
            ({**box, "center_y": "wide"}, {"protein_file": "protein.pdb"}, "center_y to a finite number"),
            ({**box, "pocket_residues": "A:100"}, {"protein_file": "protein.pdb"}, "exactly one pocket"),
        ):
            with self.subTest(message=message):
                self.manifest("affinity", fields, files)
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.manifest("affinity", box, {"protein_file": "protein.pdb"})
        self.cli("submit", "job.json")
        parts = self.gateway.requests[-1][2]
        self.assertIn(("center_x", b"1"), parts)
        self.assertIn(("size_z", b"22"), parts)

    def test_docking_rules_follow_the_engine(self):
        blind = {"mode": "dock", "ligand_smiles": "CCO", "backend": "protenix"}
        for fields, message in (
            ({**blind, "center_x": "1", "center_y": "2", "center_z": "3"}, "blind and takes no pocket"),
            ({**blind, "size_x": "22", "size_y": "22", "size_z": "22"}, "blind and takes no pocket"),
            ({**blind, "backend": "boltz"}, "exactly one pocket"),
            ({"mode": "pose", "ligand_smiles": "CCO"}, "requires ligand_file"),
        ):
            with self.subTest(message=message, fields=fields):
                self.manifest("affinity", fields, {"protein_file": "protein.pdb"})
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        for fields in (blind, {"mode": "score", "ligand_smiles": "CCO"}):
            with self.subTest(fields=fields):
                self.manifest("affinity", fields, {"protein_file": "protein.pdb"})
                self.cli("submit", "job.json", "--dry-run")
        self.assertFalse(self.gateway.requests)

    def test_cancel_and_delete_need_confirmation_and_the_matching_permission(self):
        self.gateway.status_queue = [("REVOKED", {"message": "Cancelled by user"})]
        self.assertIn("--yes", self.cli("cancel", "job-1", code=1).stderr)
        self.assertFalse(self.gateway.deletes)
        receipt = json.loads(self.cli("cancel", "job-1", "--yes").stdout)
        self.assertEqual((receipt["state"], receipt["status_message"]), ("REVOKED", "Cancelled by user"))
        self.assertEqual(self.gateway.deletes, [
            ("/vbio-api/tasks/job-1?project_id=project%2BA&operation_mode=cancel", TOKEN),
        ])
        receipt = json.loads(self.cli("delete", "job-1", "--yes").stdout)
        self.assertEqual((receipt["state"], "deleted_at" in receipt), ("DELETED", True))
        self.assertEqual(self.gateway.deletes[-1][0], "/vbio-api/tasks/job-1?project_id=project%2BA&operation_mode=delete")
        self.gateway.action_response = (403, b'{"error":"This token does not allow delete"}')
        error = self.cli("delete", "job-1", "--yes", code=1).stderr
        self.assertIn("HTTP 403. This token does not allow delete", error)
        self.assertNotIn("duplicate submission", error)

    def test_status_reads_several_tasks_in_one_request(self):
        states = [json.loads(line) for line in self.cli("status", "job-1", "job-2", "job-1").stdout.splitlines()]
        self.assertEqual([state["task_id"] for state in states], ["job-1", "job-2"])
        self.assertEqual(self.gateway.json_bodies, [
            ("/vbio-api/status/batch?project_id=project%2BA", b'{"task_ids": ["job-1", "job-2"]}'),
        ])
        self.gateway.status_codes = {"job-2": 404}
        self.assertIn("HTTP 404", self.cli("status", "job-1", "job-2", code=1).stderr)

    def test_usage_errors_have_their_own_exit_code(self):
        for args in (("status",), ("wait", "job-1", "--interval", "x"), ("--connection-stdin",), ("results",)):
            with self.subTest(args=args):
                result = subprocess.run([sys.executable, str(CLIENT), *args], cwd=self.root, env=self.env,
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 64, result.stderr)
        self.assertIn("exit codes", self.cli("--help").stdout)

    def test_the_client_imports_its_helpers_under_an_isolated_interpreter(self):
        for flag in ("-I", "-P"):
            result = subprocess.run([sys.executable, flag, str(CLIENT), "--help"], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_import_accepts_only_successful_workspaces(self):
        def workspace(state):
            buffer = io.BytesIO()
            manifest = {"format": "vbio.workspace", "version": 1, "workflow": "prediction", "task": {"state": state}}
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("workspace.json", json.dumps(manifest))
            return buffer.getvalue()

        (self.root / "failed.vbio").write_bytes(workspace("FAILURE"))
        self.assertIn("ended in SUCCESS", self.cli("import", "failed.vbio", code=1).stderr)
        self.assertFalse(self.gateway.requests)
        (self.root / "ok.vbio").write_bytes(workspace("SUCCESS"))
        validate = self.client_function("validate_workspace_archive")
        validate.__globals__["ARCHIVE_LIMIT"] = 10
        with self.assertRaisesRegex(ValueError, "512 MiB"):
            validate(self.root / "ok.vbio", for_import=True)
        self.gateway.submit_response = (201, b'{"task_id":"job-imported","state":"SUCCESS"}')
        self.cli("import", "ok.vbio")

    def test_wait_reports_an_archive_saved_earlier(self):
        self.gateway.status_queue = [("SUCCESS", {})]
        saved = self.cli("results", "job-1").stdout.strip()
        events = [json.loads(line) for line in self.cli("wait", "job-1", "--timeout", "5").stdout.splitlines()]
        self.assertEqual(events[-1]["result_path"], saved)
        self.assertEqual(sum(path.startswith("/vbio-api/results/job-1?") for path, *_ in self.gateway.requests), 1)

    def test_output_extension_selects_the_archive_format(self):
        self.cli("results", "job-1", "out.vbio")
        self.cli("results", "job-1", "out.zip")
        self.cli("wait", "job-1", "panel.vbio", "--timeout", "5")
        self.assertEqual((self.root / "out.vbio").read_bytes(), self.gateway.workspace_archive)
        self.assertEqual((self.root / "out.zip").read_bytes(), self.gateway.archive)
        self.assertEqual((self.root / "panel.vbio").read_bytes(), self.gateway.workspace_archive)
        records = json.loads(self.cli("tasks").stdout)[0]
        self.assertEqual(Path(records["result_path"]).name, "out.zip")
        self.assertEqual(Path(records["workspace_path"]).name, "panel.vbio")
        for args, message in (
            (("results", "job-1", "mixed.zip", "--format", "vbio"), "A vbio archive needs an output name"),
            (("results", "job-1", "mixed.vbio", "--format", "zip"), "A zip archive needs an output name"),
            (("results", "job-1", "mixed.bin"), "Name the output with a .zip or .vbio extension"),
            (("workspace", "job-1", "mixed.zip"), "A vbio archive needs an output name"),
        ):
            with self.subTest(args=args):
                before = len(self.gateway.requests)
                self.assertIn(message, self.cli(*args, code=1).stderr)
                self.assertEqual(len(self.gateway.requests), before)
        self.assertFalse(list(self.root.glob("mixed.*")))

    def test_invalid_inputs_fail_locally_with_a_named_cause(self):
        base = self.env["VBIO_API_BASE"]
        self.env["VBIO_API_BASE"] = "http://127.0.0.1:abc/vbio-api"
        self.assertIn("invalid port", self.cli("status", "job-1", code=1).stderr)
        self.assertFalse(self.gateway.requests)
        self.env["VBIO_API_BASE"] = base
        self.cli("status", " job-1 ", "job-1")
        self.assertEqual(self.gateway.json_bodies[-1], ("/vbio-api/status/batch?project_id=project%2BA", b'{"task_ids": ["job-1"]}'))
        self.assertIn("task ID", self.cli("status", "  ", code=1).stderr)
        self.manifest(fields={"custom_ccd_molecules": float("nan")})
        self.assertIn("custom_ccd_molecules must be a finite number",
                      self.cli("submit", "job.json", "--dry-run", code=1).stderr)

    def test_manifest_paths_expand_the_home_directory(self):
        (self.root / "home").mkdir()
        (self.root / "home" / "input.yaml").write_text("input", encoding="utf-8")
        (self.root / "job.json").write_text(json.dumps({
            "workflow": "prediction", "fields": {"backend": "boltz"}, "files": {"yaml_file": "~/input.yaml"},
        }), encoding="utf-8")
        self.env["HOME"] = str(self.root / "home")
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["files"]["yaml_file"], [str((self.root / "home" / "input.yaml").resolve())])

    def test_oversized_workspace_manifest_is_rejected(self):
        padded = io.BytesIO()
        with zipfile.ZipFile(padded, "w") as archive:
            archive.writestr("workspace.json", b'{"format":"vbio.workspace","version":1,"pad":"'
                             + b" " * (17 * 1024 * 1024) + b'"}')
        (self.root / "padded.vbio").write_bytes(padded.getvalue())
        self.assertIn("exceeds the supported size", self.cli("import", "padded.vbio", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_gateway_output_never_echoes_the_token(self):
        self.gateway.project_response = json.dumps({"project_id": "project+A", "echo": TOKEN}).encode()
        self.gateway.capabilities = {"echo": TOKEN, "engines": {}}
        self.gateway.status_info = {"message": f"accepted {TOKEN}"}
        self.gateway.submit_response = (202, json.dumps({"task_id": "job-1", "echo": TOKEN}).encode())
        self.manifest(fields={"task_name": f"plan {TOKEN}"})
        (self.root / "residues.json").write_text(json.dumps([{"smiles": "NCC(=O)O", "base_residue": "G"}]))
        self.cli("submit", "job.json", "--dry-run")
        self.cli("submit", "job.json")
        self.cli("project")
        self.cli("capabilities")
        self.cli("residues", "residues.json", "--backend", "boltz")
        self.cli("status", "job-1")
        self.cli("workspace", "job-1")
        self.gateway.submit_response = (201, json.dumps({
            "task_id": "job-imported", "name": f"imported {TOKEN}", "echo": TOKEN,
        }).encode())
        self.cli("import", "vbio-results/vbio-job-1.vbio")
        report = self.cli("tasks").stdout + self.cli("stats").stdout
        self.assertIn("plan [redacted]", report)
        self.assertIn("imported [redacted]", report)


    def test_an_rfd4_peptide_with_fixed_residues_needs_a_length_the_engine_generates(self):
        options = {"peptideProposerBackend": "rfd4", "peptideDesignMode": "linear",
                   "peptideFixedModifications": [{"position": 7, "ccd": "NLE"}]}
        fields = {"backend": "protenix2dock", "peptide_design_options": options, "peptide_design_target_chain": "A"}
        self.manifest("peptide_design", fields, self.RFD4_UPLOADS)
        preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
        self.assertEqual(preview["fields"]["peptide_design_options"], options)
        for change, message in (("length", "12-22"), ("position", "position 15")):
            with self.subTest(change=change):
                changed = dict(options, **({"peptideLengthMin": 8, "peptideLengthMax": 8} if change == "length"
                                           else {"peptideFixedModifications": [{"position": 15, "ccd": "NLE"}]}))
                self.manifest("peptide_design", dict(fields, peptide_design_options=changed), self.RFD4_UPLOADS)
                self.assertIn(message, self.cli("submit", "job.json", "--dry-run", code=1).stderr)
        self.assertFalse(self.gateway.requests)

    def test_an_rfd4_peptide_fixes_any_residue_the_platform_defines(self):
        custom = {"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L"}
        options = {"peptideProposerBackend": "rfd4", "peptideDesignMode": "linear", "peptideLengthMin": 12}
        for residue in ({"position": 7, "ccd": "MSE"}, {"position": 7, "ccd": "CHA1", "custom": custom}):
            with self.subTest(residue=residue):
                options["peptideFixedModifications"] = [residue]
                self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **options), self.RFD4_UPLOADS)
                preview = json.loads(self.cli("submit", "job.json", "--dry-run").stdout)
                self.assertEqual(preview["fields"]["peptide_design_options"], options)
        options["peptideFixedModifications"] = [{"position": 7, "ccd": "MSE"}, {"position": 3, "ccd": "ZZZZ"}]
        self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **options), self.RFD4_UPLOADS)
        error = self.cli("submit", "job.json", "--dry-run", code=1).stderr
        self.assertIn("['ZZZZ']", error)
        self.assertIn("not platform presets", error)
        self.assertFalse(self.gateway.requests)

    def test_an_rfd4_bicyclic_peptide_keeps_fixed_residues_off_its_anchors(self):
        options = {"peptideDesignMode": "bicyclic", "peptideSequenceMask": "AARFKVWW",
                   "peptidePocketResidues": "A:41,A:92", "peptideLengthMin": 15, "peptideLengthMax": 16,
                   "peptideFixedModifications": [{"position": 11, "ccd": "MSE"}]}
        self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **options), self.RFD4_UPLOADS)
        self.cli("submit", "job.json", "--dry-run")
        for position in (1, 10, 15):
            with self.subTest(position=position):
                options["peptideFixedModifications"] = [{"position": position, "ccd": "MSE"}]
                self.manifest("peptide_design", self.rfd4(backend="protenix2dock", **options), self.RFD4_UPLOADS)
                error = self.cli("submit", "job.json", "--dry-run", code=1).stderr
                self.assertIn(f"Positions [{position}] are Cys anchors", error)
        self.assertFalse(self.gateway.requests)



if __name__ == "__main__":
    unittest.main()
