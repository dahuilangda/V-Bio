from __future__ import annotations

import io
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SKILL_DIR = Path(__file__).resolve().parents[1] / "pymol"
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pymol_ctl
import pymol_ops

commands = pymol_ops
import pymol_server

PEPTIDE_CIF = """\
data_peptide
loop_
_atom_site.group_PDB
_atom_site.id
_atom_site.type_symbol
_atom_site.label_atom_id
_atom_site.label_comp_id
_atom_site.label_asym_id
_atom_site.label_seq_id
_atom_site.label_atom_id
_atom_site.Cartn_x
_atom_site.Cartn_y
_atom_site.Cartn_z
_atom_site.occupancy
_atom_site.B_iso_or_equiv
ATOM   1   N  N   GLY A  1   N   1.000   0.000   0.000   1.0  92.00
ATOM   2   C  CA  GLY A  1   CA  2.000   0.000   0.000   1.0  91.00
ATOM   3   O  O   GLY A  2   O   4.500   1.000   0.000   1.0  60.00
ATOM   4   N  N   U73 A  3   N   6.000   0.000   0.000   1.0  80.00
HETATM 5   C  C1  LIG B  1   C1  9.000   2.000   1.000   1.0  95.00
HETATM 6   O  O1  LIG B  1   O1  10.200  2.000   1.000   1.0  95.00
HETATM 7   ZN ZN  ZN  C  1   ZN  3.000   4.000   2.000   1.0  99.00
HETATM 8   O  O   HOH D  1   O   3.000   4.000   3.000   1.0  30.00
"""

CmdException = type("CmdException", (Exception,), {"__module__": "pymol"})


class FakeCmd:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.colors: dict[str, object] = {}
        self.settings: dict[tuple[str, str], object] = {}
        self.objects: list[str] = []

    def __getattr__(self, name: str):
        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name == "set_color":
                self.colors[args[0]] = args[1]
            if name == "set" and len(args) >= 2:
                self.settings[(args[0], args[2] if len(args) > 2 else "")] = args[1]
            if name == "get_model":
                return type("Model", (), {"atom": [type("Atom", (), {"coord": (0.0, 0.0, 0.0)})()]})()
            if name == "get_object_list":
                return list(self.objects)
            if name == "get_version":
                return ("0.0.0",)
            return 0
        return record


class PairCmd(FakeCmd):
    ATOMS = {
        "lig": [("B", "LIG", "1", "N", "N", (0.0, 0.0, 0.0)), ("B", "LIG", "1", "C", "C", (1.5, 0.0, 0.0)),
                ("B", "LIG", "1", "O", "O", (3.0, 0.0, 0.0))],
        "pocket": [("A", "ALA", "10", "N", "N", (2.8, 0.0, 0.0)), ("A", "ALA", "10", "CA", "C", (2.9, 1.0, 0.0)),
                   ("A", "ALA", "10", "O", "O", (4.4, 0.0, 0.0))],
    }
    PAIRS = [(("obj", 1), ("obj", 4)), (("obj", 1), ("obj", 5)), (("obj", 2), ("obj", 4)), (("obj", 2), ("obj", 5)),
             (("obj", 3), ("obj", 6)), (("obj", 3), ("obj", 5)), (("obj", 4), ("obj", 4))]

    def count_atoms(self, selection: str) -> int:
        return 1

    def find_pairs(self, sel1, sel2, cutoff=None, **kwargs):
        self.calls.append(("find_pairs", (sel1, sel2), {"cutoff": cutoff}))
        return self.PAIRS

    def get_object_list(self, selection: str):
        return ["obj"] if selection != "all" else []

    def get_model(self, selection: str):
        side = "lig" if "lig" in selection else "pocket"
        indices = range(1, 4) if side == "lig" else range(4, 7)
        members = [type("Atom", (), {"index": i, "chain": c, "resn": r, "resi": n, "name": a, "symbol": e, "coord": xyz})()
                   for i, (c, r, n, a, e, xyz) in zip(indices, self.ATOMS[side])]
        return type("Model", (), {"atom": members})()


def contact_names(result: dict) -> list[str]:
    return [f"{c['atom1'].split('/')[-1]}-{c['atom2'].split('/')[-1]}" for c in result["contacts"]]


class ArchiveTests(unittest.TestCase):
    def test_non_structure_files_are_excluded_and_first_sample_is_chosen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "task_results.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("protenix/custom_residues.cif", PEPTIDE_CIF)
                for index in (3, 0, 1):
                    zf.writestr(f"protenix/output/seed_42/predictions/boltz_protenix_sample_{index}.cif", PEPTIDE_CIF)
                zf.writestr("protenix/input.yaml", "sequences: []\n")
            extracted, metadata, templates = pymol_ops._extract_archive(archive, root / "out")
            self.assertEqual(extracted.name, "boltz_protenix_sample_0.cif")
            self.assertEqual(metadata, {})
            self.assertEqual(templates, [])

    def test_vbio_workspace_prefers_the_recorded_structure_and_extracts_templates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inner = root / "results.zip"
            with zipfile.ZipFile(inner, "w") as zf:
                zf.writestr("a/sample_0.cif", PEPTIDE_CIF)
                zf.writestr("a/sample_1.cif", PEPTIDE_CIF)
            archive = root / "job.vbio"
            manifest = {"format": "vbio.workspace", "version": 1, "workflow": "prediction",
                        "task": {"backend": "protenix", "structure_name": "sample_1.cif", "name": "Target complex"}}
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("workspace.json", json.dumps(manifest))
                zf.writestr("evidence/template_comp_1.pdb", "ATOM      1  N   ALA A   1\n")
                zf.write(inner, "results.zip")
            extracted, metadata, templates = pymol_ops._extract_archive(archive, root / "out")
            self.assertEqual(extracted.name, "sample_1.cif")
            self.assertEqual(metadata["structure_name"], "sample_1.cif")
            self.assertEqual([t.name for t in templates], ["template_comp_1.pdb"])

    def test_workspace_without_results_member_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "broken.vbio"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("workspace.json", json.dumps({"format": "vbio.workspace", "version": 1}))
            with self.assertRaisesRegex(ValueError, "missing results.zip"):
                pymol_ops._extract_archive(archive, Path(tmp) / "out")


class ObjectNameTests(unittest.TestCase):
    def test_reserved_names_are_renamed_so_pymol_never_rewrites_them(self) -> None:
        self.assertEqual(pymol_ops._sanitize_object_name("model"), "model_obj")
        self.assertEqual(pymol_ops._sanitize_object_name("b"), "b_obj")
        self.assertEqual(pymol_ops._sanitize_object_name("chain"), "chain_obj")
        self.assertEqual(pymol_ops._sanitize_object_name("my-proj.v2"), "my_proj_v2")
        self.assertEqual(pymol_ops._sanitize_object_name("1abc"), "obj_1abc")
        self.assertEqual(pymol_ops._sanitize_object_name("target"), "target")


class AlignmentTests(unittest.TestCase):
    def test_align_passes_target_then_mobile_to_cealign_and_mobile_then_target_to_align(self) -> None:
        returns = {"cealign": {"RMSD": 1.25, "alignment_length": 7}, "align": (0.5, 20, 1, 0.0, 20, 1.0, 7)}

        class AligningCmd(FakeCmd):
            def __getattr__(self, name):
                if name in returns:
                    def call(*args, **kwargs):
                        self.calls.append((name, args, kwargs))
                        return returns[name]
                    return call
                if name == "count_atoms":
                    return lambda selection: 1
                return super().__getattr__(name)

        cmd = AligningCmd()
        pymol_ops.align_structures(cmd, "mob", "ref", method="cealign", selection="")
        pymol_ops.align_structures(cmd, "mob", "ref", method="align", selection="")
        self.assertEqual(next(c[1] for c in cmd.calls if c[0] == "cealign"), ("ref", "mob"))
        self.assertEqual(next(c[1] for c in cmd.calls if c[0] == "align"), ("mob", "ref"))

    def test_measured_pre_alignment_rmsd_reflects_the_real_displacement(self) -> None:
        cmd = FakeCmd()
        coords = {"mob": [(8.0, 0.0, 0.0), (9.0, 0.0, 0.0)], "ref": [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)]}
        cmd.count_atoms = lambda sel: 2
        cmd.get_model = lambda sel: type("M", (), {"atom": [type("A", (), {"coord": c})() for c in coords[sel]]})()
        cmd.align = lambda *a, **k: (0.0, 2, 0, 0.0, 2, 1.0, 2)
        result = pymol_ops.align_structures(cmd, "mob", "ref", method="align", selection="")
        self.assertEqual(result["rmsd_before_angstrom"], 8.0)
        self.assertEqual(result["rmsd_angstrom"], 0.0)
        self.assertNotIn("rmsd", result)
        self.assertNotIn("rmsd_before", result)

    def test_pre_alignment_rmsd_is_omitted_when_atom_counts_differ(self) -> None:
        cmd = FakeCmd()
        cmd.count_atoms = lambda sel: 1
        sizes = {"mob": 1, "ref": 2}
        cmd.get_model = lambda sel: type("M", (), {"atom": [type("A", (), {"coord": (0.0, 0.0, 0.0)})()] * sizes[sel]})()
        cmd.super = lambda *a, **k: (0.0, 1, 0, 0.0, 1, 1.0, 1)
        result = pymol_ops.align_structures(cmd, "mob", "ref", method="super", selection="")
        self.assertNotIn("rmsd_before_angstrom", result)
        self.assertEqual(result["rmsd_angstrom"], 0.0)

    def test_failed_alignment_reports_the_pymol_diagnostic(self) -> None:
        class Failing(FakeCmd):
            def cealign(self, *args, **kwargs):
                print("CEalign-Error: Your target selection is too short.")
                raise RuntimeError(" Error: ")
        cmd = Failing()
        cmd.count_atoms = lambda sel: 1
        with self.assertRaisesRegex(ValueError, "cealign failed: CEalign-Error: Your target selection is too short."):
            pymol_ops.align_structures(cmd, "mob", "ref", method="cealign", selection="")
        with self.assertRaisesRegex(ValueError, "Unsupported align method"):
            pymol_ops.align_structures(cmd, "mob", "ref", method="foldseek", selection="")


class StatementTests(unittest.TestCase):
    def test_statements_split_on_new_lines_and_semicolons_but_not_inside_quotes(self) -> None:
        text = "bg_color white; quit\nlabel t, 'a;b'\n\nset_title t, 1, \"x;y\"\ncount_atoms t"
        self.assertEqual(commands.split_statements(text), [
            "bg_color white", "quit", "label t, 'a;b'", "set_title t, 1, \"x;y\"", "count_atoms t",
        ])

    def test_a_trailing_backslash_joins_the_next_line(self) -> None:
        self.assertEqual(commands.split_statements("color red,\\\n  t"), ["color red,   t"])
        self.assertEqual(commands.split_statements("   \n  "), [])

    def test_commands_that_end_the_process_are_refused_wherever_they_stand(self) -> None:
        for text in ("quit", "bg_color white; quit", "count_atoms t\nquit", "python", "reinitialize", "set_name t, x;reinitialize"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "Use '(stop|py)"):
                commands.check_command(text)

    def test_the_words_in_arguments_are_not_commands(self) -> None:
        self.assertEqual(commands.check_command("label t, 'quit'\nset_name t, python\ncolor reinitialize_red, t"), [
            "label t, 'quit'", "set_name t, python", "color reinitialize_red, t",
        ])
        with self.assertRaisesRegex(ValueError, "empty"):
            commands.check_command(" \n ")


class CrashGuardTests(unittest.TestCase):
    def test_the_selections_of_crashing_commands_are_named(self) -> None:
        self.assertEqual(commands.crashing_selections("rms nosuchsel, t"), ["nosuchsel", "t"])
        self.assertEqual(commands.crashing_selections("fit (m and name CA), t, 2.0"), ["(m and name CA)", "t"])
        self.assertEqual(commands.crashing_selections("intra_rms (m and name CA), 1"), ["(m and name CA)"])
        self.assertEqual(commands.crashing_selections("pair_fit a, b, c, d"), ["a", "b", "c", "d"])
        self.assertEqual(commands.crashing_selections("zoom nosuchsel"), [])
        self.assertEqual(commands.crashing_selections("rms_cur m"), ["m"])

    def test_an_empty_selection_stops_the_command_before_pymol_aborts(self) -> None:
        def count_atoms(selection: str) -> int:
            if selection == "nosuchsel":
                raise RuntimeError("invalid selection")
            return 4
        with self.assertRaisesRegex(ValueError, "PyMOL aborts when 'rms' receives an empty selection. 'nosuchsel' matched 0 atoms.*--rmsd-only"):
            commands.check_crashing(count_atoms, "rms nosuchsel, t")
        commands.check_crashing(count_atoms, "rms m, t")


class Echo:
    def __init__(self, replies: dict | None = None) -> None:
        self.replies = replies or {}
        self.done: list[str] = []

    def __call__(self, statement: str, echo: int = 0) -> None:
        self.done.append(statement)
        reply = self.replies.get(statement, "")
        if callable(reply):
            reply = reply()
        print(reply, end="" if not reply.endswith("\n") else "")


class RunCommandTests(unittest.TestCase):
    def test_statements_run_in_order_and_their_output_is_joined(self) -> None:
        echo = Echo({"count_atoms t": "count_atoms: 8 atoms", "count_atoms lig": "count_atoms: 9 atoms"})
        result = commands.run_command(types.SimpleNamespace(do=echo, count_atoms=lambda s: 1), "count_atoms t; count_atoms lig")
        self.assertEqual(echo.done, ["count_atoms t", "count_atoms lig"])
        self.assertEqual(result, {"statements": 2, "output": "count_atoms: 8 atoms\ncount_atoms: 9 atoms", "truncated": False})

    def test_a_failed_statement_stops_the_rest_and_says_so(self) -> None:
        echo = Echo({"color bad, t": "Error: Unknown color."})
        with self.assertRaises(ValueError) as caught:
            commands.run_command(types.SimpleNamespace(do=echo, count_atoms=lambda s: 1), "bg_color white\ncolor bad, t\nshow sticks")
        self.assertEqual(echo.done, ["bg_color white", "color bad, t"])
        message = str(caught.exception)
        self.assertIn("Statement 2 of 3 failed: color bad, t", message)
        self.assertIn("Error: Unknown color.", message)
        self.assertIn("1 later statement(s) were not run.", message)

    def test_errors_pymol_only_reports_as_text_are_detected(self) -> None:
        for reply in ("NameError: name 'nosuchcommand' is not defined", "SyntaxError: invalid syntax",
                      "Executive-Error: alignment object not found.", "Traceback (most recent call last)"):
            with self.subTest(reply=reply), self.assertRaisesRegex(ValueError, "Statement 1 of 1 failed"):
                commands.run_command(types.SimpleNamespace(do=Echo({"x": reply}), count_atoms=lambda s: 1), "x")

    def test_silent_commands_say_so_and_long_output_keeps_head_and_tail(self) -> None:
        result = commands.run_command(types.SimpleNamespace(do=Echo(), count_atoms=lambda s: 1), "bg_color white")
        self.assertEqual(result["output"], "(no output)")
        echo = Echo({"x": lambda: "line\n" * 5000})
        result = commands.run_command(types.SimpleNamespace(do=echo, count_atoms=lambda s: 1), "x")
        self.assertTrue(result["truncated"])
        self.assertLessEqual(len(result["output"]), commands.MAX_OUTPUT + 60)
        self.assertIn("characters omitted", result["output"])
        self.assertTrue(result["output"].rstrip().endswith("line"))


class RunPythonTests(unittest.TestCase):
    def test_exit_calls_and_process_enders_are_refused(self) -> None:
        for code in ("cmd.quit()", "cmd.reinitialize()", "cmd . quit ( )"):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "Use '(stop|the client commands)"):
                commands.run_python(None, code)
        pymol = types.ModuleType("pymol")
        pymol.stored, pymol.util = types.SimpleNamespace(), types.SimpleNamespace()
        with mock.patch.dict(sys.modules, {"pymol": pymol}):
            with self.assertRaisesRegex(ValueError, r"exit\(\) or sys\.exit\(\)"):
                commands.run_python(types.SimpleNamespace(), "raise SystemExit(3)")
            with self.assertRaisesRegex(ValueError, r"SyntaxError: invalid syntax \(line 1\)"):
                commands.run_python(types.SimpleNamespace(), "def (")

    def test_code_runs_with_result(self) -> None:
        pymol = types.ModuleType("pymol")
        pymol.stored, pymol.util = types.SimpleNamespace(), types.SimpleNamespace()
        cmd = types.SimpleNamespace(get_version=lambda: ("1",))
        with mock.patch.dict(sys.modules, {"pymol": pymol}):
            result = commands.run_python(cmd, "print('hi'); result = cmd.get_version()[0]")
        self.assertEqual(result, {"stdout": "hi", "result": "1"})


class AttachedCommandTests(unittest.TestCase):
    def test_an_attached_session_gets_the_same_guards_for_raw_commands(self) -> None:
        class Proxy:
            def __init__(self) -> None:
                self.done = []

            def do(self, command):
                self.done.append(command)

            def count_atoms(self, selection):
                return 0 if selection == "nosuchsel" else 5

            def get_object_list(self, selection):
                return ["t"]

        proxy = Proxy()
        state = {"transport": "xmlrpc", "url": "http://127.0.0.1:9123/RPC2"}
        with mock.patch.object(pymol_ctl.xmlrpc.client, "ServerProxy", return_value=proxy):
            with self.assertRaisesRegex(ValueError, "'quit' would end the PyMOL process"):
                pymol_ctl._xmlrpc_call(state, "cmd", {"command": "bg_color white; quit"})
            with self.assertRaisesRegex(ValueError, "PyMOL aborts when 'rms'"):
                pymol_ctl._xmlrpc_call(state, "cmd", {"command": "rms nosuchsel, t"})
            self.assertEqual(pymol_ctl._xmlrpc_call(state, "cmd", {"command": "count_atoms t"}), {"command": "count_atoms t", "objects": ["t"]})
        self.assertEqual(proxy.done, ["count_atoms t"])


class ContactTests(unittest.TestCase):
    def test_polar_contacts_keep_only_n_or_o_on_both_sides(self) -> None:
        polar = pymol_ops.find_contacts(PairCmd(), "lig", "pocket")
        self.assertEqual((polar["count"], contact_names(polar), polar["truncated"]), (2, ["O-O", "N-N"], False))
        everything = pymol_ops.find_contacts(PairCmd(), "lig", "pocket", polar_only=False)
        self.assertEqual((everything["count"], len(everything["contacts"])), (6, 6))

    def test_rows_are_cut_to_the_limit_and_reported_as_truncated(self) -> None:
        result = pymol_ops.find_contacts(PairCmd(), "lig", "pocket", polar_only=False, limit=2)
        self.assertEqual((result["count"], len(result["contacts"]), result["truncated"]), (6, 2, True))
        result = pymol_ops.find_contacts(PairCmd(), "lig", "pocket", polar_only=False, limit=0)
        self.assertEqual((len(result["contacts"]), result["truncated"]), (6, False))

    def test_drawn_dashes_match_the_listed_contacts(self) -> None:
        cmd = PairCmd()
        pymol_ops.find_contacts(cmd, "lig", "pocket", show_name="hbonds")
        self.assertEqual(
            next(c[1] for c in cmd.calls if c[0] == "distance"),
            ("hbonds", "(lig) and elem N+O", "(pocket) and elem N+O"),
        )
        cmd = PairCmd()
        pymol_ops.find_contacts(cmd, "lig", "pocket", polar_only=False, show_name="all_contacts")
        self.assertEqual(next(c[1] for c in cmd.calls if c[0] == "distance"), ("all_contacts", "lig", "pocket"))

    def test_empty_selections_are_refused_before_pymol_searches(self) -> None:
        class Empty(PairCmd):
            def count_atoms(self, selection: str) -> int:
                return 0
        with self.assertRaisesRegex(ValueError, "Selection 1 'lig' matched 0 atoms"):
            pymol_ops.find_contacts(Empty(), "lig", "pocket")


class SelectionGuardTests(unittest.TestCase):
    class Empty(FakeCmd):
        def count_atoms(self, selection: str) -> int:
            return 0

    class Loaded(FakeCmd):
        def count_atoms(self, selection: str) -> int:
            return 3

        def get_view(self):
            return [0.0] * 18

        def save(self, path, selection=None):
            self.calls.append(("save", (path, selection), {}))
            Path(path).write_bytes(b"file")
            return 1

    def test_camera_and_save_refuse_empty_selections(self) -> None:
        for operation in (lambda: pymol_ops.camera_action(self.Empty(), "zoom", selection="resn ZZZ"),
                          lambda: pymol_ops.camera_action(self.Empty(), "orient", selection="resn ZZZ"),
                          lambda: pymol_ops.save_output(self.Empty(), "out.pdb", selection="resn ZZZ")):
            with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
                operation()

    def test_a_camera_move_on_atoms_calls_pymol(self) -> None:
        cmd = self.Loaded()
        result = pymol_ops.camera_action(cmd, "zoom", selection="lig", buffer=2.0)
        self.assertEqual(result["action"], "zoom")
        self.assertIn(("zoom", ("lig", 2.0), {}), cmd.calls)

    def test_a_session_file_holds_the_whole_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cmd = self.Loaded()
            cmd.objects = ["pred"]
            target = Path(tmp) / "nested" / "session.pse"
            self.assertEqual(pymol_ops.save_output(cmd, str(target))["bytes"], 4)
            self.assertEqual(next(c[1] for c in cmd.calls if c[0] == "save"), (str(target), None))
            pymol_ops.save_output(cmd, str(Path(tmp) / "lig.pdb"), selection="lig")
            self.assertEqual(next(c[1] for c in cmd.calls if c[0] == "save" and c[1][0].endswith(".pdb"))[1], "lig")
            with self.assertRaisesRegex(ValueError, "holds the whole session"):
                pymol_ops.save_output(cmd, str(Path(tmp) / "part.pse"), selection="lig")
            with self.assertRaisesRegex(ValueError, "holds no objects"):
                pymol_ops.save_output(self.Loaded(), str(Path(tmp) / "empty.pse"))
            self.assertFalse((Path(tmp) / "empty.pse").exists())


class Bridge:
    def __init__(self, cmd, state_file: Path, idle_timeout: int = 0) -> None:
        self.state_file = state_file
        self.finished = threading.Event()
        self.main_thread: list[int] = []
        ready = threading.Event()

        def run() -> None:
            server, runtime = pymol_server.start_bridge_server(
                cmd, mode="headless", state_file=state_file, idle_timeout=idle_timeout
            )
            server.handle_error = lambda *args: None
            self.runtime = runtime
            self.main_thread.append(threading.get_ident())
            ready.set()
            pymol_server.serve(server, runtime)
            self.finished.set()

        threading.Thread(target=run, daemon=True).start()
        if not ready.wait(10):
            raise RuntimeError("bridge did not start")

    @property
    def state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def call(self, method: str, params: dict | None = None, timeout: float = 5):
        return pymol_ctl._http_call(self.state, method, params or {}, timeout=timeout,
                                    log=self.state_file.parent / "server.log")

    def post_raw(self, body: bytes, authorization: str | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.state["url"], data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.state['token'] if authorization is None else authorization}"},
        )
        try:
            with pymol_ctl.OPENER.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def stop(self) -> None:
        self.runtime.stop_event.set()
        if not self.finished.wait(10):
            raise RuntimeError("bridge did not stop")


class BridgeCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.state_file = self.work / "state.json"


class BridgeControlPlaneTests(BridgeCase):
    def test_ping_answers_while_an_operation_runs_and_reports_it(self) -> None:
        class Slow(FakeCmd):
            def __init__(self) -> None:
                super().__init__()
                self.started = threading.Event()
                self.release = threading.Event()

            def do(self, command, echo=0):
                self.started.set()
                self.release.wait(10)
                self.objects = ["pred"]

        cmd = Slow()
        bridge = Bridge(cmd, self.state_file)
        self.addCleanup(bridge.stop)
        worker = threading.Thread(target=bridge.call, args=("cmd", {"command": "load pred"}), daemon=True)
        worker.start()
        self.assertTrue(cmd.started.wait(5))
        started = time.monotonic()
        ping = bridge.call("ping")
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual((ping["busy"], ping["objects"], ping["pid"]), (True, [], os.getpid()))
        cmd.release.set()
        worker.join(5)
        ping = bridge.call("ping")
        self.assertEqual((ping["busy"], ping["objects"], ping["version"]), (False, ["pred"], "0.0.0"))
        self.assertEqual(bridge.call("history")["history"], [{"method": "cmd", "params": {"command": "load pred"}}])

    def test_a_session_file_loads_on_the_main_thread_and_other_files_in_place(self) -> None:
        class Loading(FakeCmd):
            def load(self, path, name=None):
                self.calls.append(("load", (path, name), {"thread": threading.get_ident()}))

        cmd = Loading()
        bridge = Bridge(cmd, self.state_file)
        self.addCleanup(bridge.stop)
        (self.work / "plain.cif").write_text(PEPTIDE_CIF, encoding="utf-8")
        (self.work / "saved.pse").write_bytes(b"pse")
        bridge.call("load", {"path": str(self.work / "saved.pse"), "name": "ignored"})
        bridge.call("load", {"path": str(self.work / "plain.cif"), "name": "pred"})
        threads = {args[0]: extra["thread"] for name, args, extra in cmd.calls if name == "load"}
        self.assertEqual(threads[str(self.work / "saved.pse")], bridge.main_thread[0])
        self.assertNotEqual(threads[str(self.work / "plain.cif")], bridge.main_thread[0])

    def test_an_idle_session_exits_but_not_while_busy(self) -> None:
        idle = Bridge(FakeCmd(), self.state_file, idle_timeout=1)
        self.assertTrue(idle.finished.wait(6))
        self.assertFalse(self.state_file.exists())

        class Busy(FakeCmd):
            def __init__(self) -> None:
                super().__init__()
                self.release = threading.Event()

            def do(self, command, echo=0):
                self.release.wait(10)

        cmd = Busy()
        bridge = Bridge(cmd, self.state_file, idle_timeout=1)
        self.addCleanup(bridge.stop)
        worker = threading.Thread(target=bridge.call, args=("cmd", {"command": "wait"}), daemon=True)
        worker.start()
        time.sleep(2.5)
        self.assertFalse(bridge.finished.is_set())
        self.assertTrue(bridge.call("ping")["busy"])
        cmd.release.set()
        worker.join(5)
        self.assertTrue(bridge.finished.wait(6))

    def test_shutdown_answers_first_and_releases_the_state_file(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.assertEqual(bridge.call("shutdown"), {"stopping": True})
        self.assertTrue(bridge.finished.wait(10))
        self.assertFalse(self.state_file.exists())


class BridgeRequestTests(BridgeCase):
    def test_a_missing_parameter_is_named_and_malformed_requests_are_refused(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaisesRegex(pymol_ctl.SessionError, "Missing parameter 'path'"):
            bridge.call("load", {"name": "pred"})
        self.assertEqual(bridge.post_raw(b"[1, 2]"), (400, {"error": "Invalid request: the body must be a JSON object."}))
        self.assertEqual(bridge.post_raw(b'{"method": "ping", "params": 3}'),
                         (400, {"error": "Invalid request: 'params' must be a JSON object."}))

    def test_only_the_token_holder_is_heard(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        self.assertEqual(bridge.post_raw(b"{}", authorization="Bearer t\u00f6lken")[0], 401)
        self.assertEqual(bridge.post_raw(b"{}", authorization="Bearer wrong")[0], 401)
        self.assertEqual(bridge.post_raw(b'{"method": "ping"}')[0], 200)

    def test_unexpected_errors_carry_a_traceback_and_expected_ones_do_not(self) -> None:
        class Broken(FakeCmd):
            def do(self, command, echo=0):
                raise TypeError("bad argument")

        class Invalid(FakeCmd):
            def do(self, command, echo=0):
                raise CmdException(' Error: Invalid selection name "lig".')

        broken = Bridge(Broken(), self.work / "broken.json")
        self.addCleanup(broken.stop)
        invalid = Bridge(Invalid(), self.work / "invalid.json")
        self.addCleanup(invalid.stop)
        with self.assertRaises(pymol_ctl.SessionError) as caught:
            broken.call("cmd", {"command": "x"})
        self.assertIn("TypeError: bad argument", caught.exception.traceback)
        with self.assertRaisesRegex(pymol_ctl.SessionError, "Invalid selection name") as caught:
            invalid.call("cmd", {"command": "x"})
        self.assertEqual(caught.exception.traceback, "")
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaisesRegex(pymol_ctl.SessionError, "Use 'py' for Python") as caught:
            bridge.call("cmd", {"command": "python 1+1"})
        self.assertEqual(caught.exception.traceback, "")


def _pymol_runtime() -> str | None:
    value = os.environ.get("PYMOL_SKILL_TEST_PYTHON", "").strip()
    return value if value and Path(value).is_file() else None


@unittest.skipIf(sys.platform == "win32", "reads /proc for the session process")
class StateOwnershipTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.state_file = self.work / "state.json"

    def write_state(self, **fields) -> None:
        self.state_file.write_text(json.dumps({"transport": "http", "url": "http://127.0.0.1:1/rpc", "token": "x", **fields}))

    def args(self, *argv: str):
        return pymol_ctl.build_parser().parse_args(["--session", str(self.state_file), *argv])

    def stop(self) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = pymol_ctl.cmd_stop(self.args("stop"))
        return code, out.getvalue()

    def test_a_process_removes_only_its_own_state_file(self) -> None:
        self.write_state(pid=os.getpid())
        pymol_server._release_state(self.state_file)
        self.assertFalse(self.state_file.exists())
        self.write_state(pid=os.getpid() + 1)
        pymol_server._release_state(self.state_file)
        self.assertTrue(self.state_file.exists())
        self.state_file.write_text("{not json", encoding="utf-8")
        pymol_server._release_state(self.state_file)
        self.assertTrue(self.state_file.exists())

    def test_stop_removes_the_file_of_a_session_that_died(self) -> None:
        self.write_state(pid=999_999_999)
        self.assertEqual(self.stop(), (0, json.dumps({"stopped": True, "stale": True}) + "\n"))
        self.assertFalse(self.state_file.exists())

    def test_stop_and_start_refuse_while_the_session_process_is_alive(self) -> None:
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "pymol_server.py"])
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.write_state(pid=holder.pid)
        with self.assertRaisesRegex(ValueError, f"kill {holder.pid}"):
            self.stop()
        with self.assertRaisesRegex(ValueError, "still running"):
            pymol_ctl._discard_stale(self.state_file, "not answering")
        self.assertTrue(self.state_file.exists())
        holder.kill()
        holder.wait()
        pymol_ctl._discard_stale(self.state_file, "not answering")
        self.assertFalse(self.state_file.exists())

    def test_unreadable_state_files_name_the_file(self) -> None:
        self.state_file.write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cannot be read"):
            pymol_ctl._read_state(self.state_file)
        self.state_file.write_text(json.dumps({"transport": "http", "token": "x"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "is incomplete"):
            pymol_ctl._read_state(self.state_file)
        with self.assertRaisesRegex(ValueError, "No active PyMOL session"):
            pymol_ctl._read_state(self.work / "missing.json")

    def test_stop_detaches_from_an_attached_session(self) -> None:
        self.state_file.write_text(json.dumps({"transport": "xmlrpc", "url": "http://127.0.0.1:9123/RPC2"}), encoding="utf-8")
        self.assertEqual(self.stop(), (0, json.dumps({"detached": True}) + "\n"))
        self.assertFalse(self.state_file.exists())


class ClientTransportTests(BridgeCase):
    def test_environment_proxies_do_not_intercept_the_loopback_connection(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "no_proxy": ""}):
            self.assertEqual(urllib.request.getproxies_environment().get("http"), "http://127.0.0.1:9")
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(bridge.state["url"], timeout=5)
            self.assertTrue(bridge.call("ping")["ok"])

    def test_a_slow_operation_reports_the_timeout_and_the_session_keeps_it(self) -> None:
        class Slow(FakeCmd):
            def do(self, command, echo=0):
                time.sleep(1.5)
                self.objects = ["late"]

        bridge = Bridge(Slow(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaisesRegex(ValueError, r"did not finish 'cmd' within 0\.3 s.*--timeout"):
            bridge.call("cmd", {"command": "wait"}, timeout=0.3)
        time.sleep(2.0)
        self.assertEqual(bridge.call("ping")["objects"], ["late"])

    def test_a_dropped_connection_names_the_log(self) -> None:
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)

        def drop() -> None:
            conn, _ = listener.accept()
            conn.close()

        threading.Thread(target=drop, daemon=True).start()
        state = {"url": f"http://127.0.0.1:{listener.getsockname()[1]}/rpc", "token": "x"}
        with self.assertRaisesRegex(ValueError, "closed the connection during 'load'.*server\\.log"):
            pymol_ctl._http_call(state, "load", {}, log=self.work / "server.log")
        listener.close()
        with self.assertRaisesRegex(ValueError, "Could not reach the PyMOL session"):
            pymol_ctl._http_call(state, "ping", {}, timeout=3)

    def test_an_unexpected_error_prints_the_traceback(self) -> None:
        class Broken(FakeCmd):
            def do(self, command, echo=0):
                raise TypeError("bad argument")

        bridge = Bridge(Broken(), self.state_file)
        self.addCleanup(bridge.stop)
        err = io.StringIO()
        with redirect_stderr(err):
            code = pymol_ctl.main(["--session", str(self.state_file), "cmd", "x"])
        self.assertEqual(code, 1)
        self.assertIn("pymol_ctl: bad argument\n", err.getvalue())
        self.assertIn("TypeError: bad argument", err.getvalue())

    def test_paths_reach_the_session_as_absolute_paths(self) -> None:
        parser = pymol_ctl.build_parser()
        base = ["--session", str(self.state_file)]
        with mock.patch.object(os, "getcwd", return_value=str(self.work)):
            for argv, key, expected in (("load model.cif", "path", "model.cif"), ("render figs/out.png", "out", "figs/out.png"),
                                        ("save out.pdb", "out", "out.pdb")):
                args = parser.parse_args(base + argv.split())
                method, params = pymol_ctl._REQUESTS[args.op](args)
                with self.subTest(command=argv):
                    self.assertEqual(params[key], str(self.work / expected))


class ParserTests(unittest.TestCase):
    COMMANDS = ("doctor", "start", "connect", "stop", "status", "load", "inspect", "cmd", "py", "align", "contacts",
                "pocket", "interface", "sasa", "style", "camera", "render", "save", "history")

    def test_every_option_explains_itself(self) -> None:
        parser = pymol_ctl.build_parser()
        pending = [parser]
        while pending:
            for action in pending.pop()._actions:
                if action.dest != "op":
                    self.assertTrue(action.help, f"{action.dest} has no help text")
                if action.dest == "op":
                    self.assertEqual(tuple(action.choices), self.COMMANDS)
                    pending.extend(action.choices.values())

    def test_help_exits_with_zero_and_a_usage_error_with_two(self) -> None:
        for argv in ([], ["--help"], *([command, "--help"] for command in self.COMMANDS)):
            with self.subTest(argv=argv), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                pymol_ctl.build_parser().parse_args(argv)
            self.assertEqual(caught.exception.code, 0 if "--help" in argv else 2)

    def test_every_command_builds_a_request(self) -> None:
        samples = [
            ["status"], ["load", "a.cif"], ["inspect"], ["cmd", "hide everything"], ["py", "result = 1"],
            ["align", "a", "b"], ["contacts", "a", "b"], ["pocket", "resn LIG"], ["interface", "a", "b"],
            ["sasa", "all"], ["style", "complex", "a"], ["style", "studio"], ["style", "align", "a", "--target", "b"],
            ["camera", "get"], ["render", "out.png"], ["save", "out.pse"], ["history"],
        ]
        methods = set()
        for argv in samples:
            args = pymol_ctl.build_parser().parse_args(argv)
            method, params = pymol_ctl._REQUESTS[args.op](args)
            methods.add(method)
            self.assertIsInstance(params, dict)
        self.assertEqual(methods, {"ping", "load", "inspect", "cmd", "py", "align", "contacts", "pocket", "interface",
                                   "sasa", "studio", "style", "camera", "render", "save", "history"})

    def test_usage_rules_are_enforced_by_the_parser(self) -> None:
        parser = pymol_ctl.build_parser()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["py"])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["camera", "fly"])


class DocumentedCommandTests(unittest.TestCase):
    PREFIXES = ("python3 <skill>/scripts/pymol_ctl.py", "python3 pymol/scripts/pymol_ctl.py")

    def docs(self) -> list[Path]:
        return [SKILL_DIR / "SKILL.md", *sorted((SKILL_DIR / "references").glob("*.md")),
                SKILL_DIR.parent / "README.md", SKILL_DIR.parent / "README_zh.md"]

    def test_every_documented_command_parses(self) -> None:
        lines = [(doc, number, line.strip()) for doc in self.docs()
                 for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1)
                 if line.strip().startswith(self.PREFIXES)]
        self.assertGreater(len(lines), 40)
        parser = pymol_ctl.build_parser()
        for doc, number, line in lines:
            prefix = next(p for p in self.PREFIXES if line.startswith(p))
            with self.subTest(doc=doc.name, line=number, command=line), redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                try:
                    parser.parse_args(shlex.split(line[len(prefix):]))
                except SystemExit:
                    self.fail(f"{doc.name}:{number}: {line}")

    def test_the_client_is_always_shown_with_its_scripts_directory(self) -> None:
        for doc in self.docs():
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), start=1):
                self.assertIsNone(re.search(r"(?<![\w/])pymol_ctl\.py", line), f"{doc.name}:{number}: {line}")


@unittest.skipUnless(_pymol_runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class RealPymolTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        (self.work / "peptide.cif").write_text(PEPTIDE_CIF, encoding="utf-8")
        self.state = self.work / "state.json"
        self.env = {**os.environ, "PYMOL_CTL_STATE_FILE": str(self.state), "PYMOL_CTL_IDLE_TIMEOUT": "120",
                    "QT_QPA_PLATFORM": "offscreen"}
        self.ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]
        server_log = (self.work / "server.log").open("wb")
        self.addCleanup(server_log.close)
        self.proc = subprocess.Popen([_pymol_runtime(), str(SCRIPTS / "pymol_server.py")], cwd=self.work, env=self.env,
                                     stdout=server_log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 40
        while not self.state.is_file() and time.monotonic() < deadline and self.proc.poll() is None:
            time.sleep(0.1)
        self.assertTrue(self.state.is_file(), "bridge never wrote its state file:\n" + (self.work / "server.log").read_text()[-1500:])
        self.addCleanup(self.end_session)

    def end_session(self) -> None:
        subprocess.run(self.ctl + ["stop"], cwd=self.work, env=self.env, capture_output=True, timeout=30)
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.fail("server did not exit after stop")

    def request(self, *args):
        done = subprocess.run(self.ctl + list(args), cwd=self.work, env=self.env, capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def fails(self, *args) -> str:
        done = subprocess.run(self.ctl + list(args), cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout)
        return done.stderr

    def count_atoms(self, selection: str) -> str:
        return self.request("cmd", f"count_atoms {selection}")["output"]

    def test_full_control_chain(self) -> None:
        self.assertEqual(self.request("status")["mode"], "headless")
        loaded = self.request("load", str(self.work / "peptide.cif"), "--name", "pred")
        self.assertEqual(loaded["atom_count"], 8)
        info = self.request("inspect", "pred")
        self.assertEqual(info["chains"][0]["chain"], "A")
        self.assertEqual(info["chains"][0]["non_natural"], ["U73"])
        self.assertEqual([l["resn"] for l in info["ligands"]], ["LIG"])
        self.assertEqual(info["metals"], ["ZN"])
        self.assertEqual(info["solvent_atoms"], 1)
        self.assertGreaterEqual(self.request("pocket", "resn LIG")["count"], 1)
        self.assertGreater(self.request("sasa", "pred and polymer")["area_angstrom2"], 0)
        self.request("cmd", "create copy, pred")
        self.assertEqual(self.request("align", "copy", "pred")["rmsd_angstrom"], 0.0)
        self.assertGreaterEqual(self.request("interface", "pred and chain A", "pred and chain B")["buried_surface_area_angstrom2"], 0)
        self.request("cmd", "delete copy")
        self.assertEqual(self.count_atoms("pred"), "count_atoms: 8 atoms")
        self.request("style", "complex", "pred")
        draft = self.request("render", str(self.work / "draft.png"), "--draft")
        self.assertTrue((self.work / "draft.png").is_file())
        self.assertLess(draft["width"], 1051)
        final = self.request("render", str(self.work / "final.png"), "--layout", "single")
        self.assertEqual((final["width"], final["height"], final["dpi"]), (1051, 840, 300))
        self.request("save", str(self.work / "session.pse"))
        self.assertTrue((self.work / "session.pse").is_file())
        self.assertEqual(self.count_atoms("pred"), "count_atoms: 7 atoms")
        self.assertEqual(self.count_atoms("resn HOH"), "count_atoms: 0 atoms")
        self.assertIn("Unknown color", self.fails("cmd", "color no_such_color_xyz, pred"))
        self.assertGreaterEqual(len(self.request("history")["history"]), 10)

    def test_session_file_round_trip_and_command_channel(self) -> None:
        self.request("load", str(self.work / "peptide.cif"), "--name", "pred")
        self.request("save", str(self.work / "session.pse"))
        self.request("cmd", "delete all")
        self.assertEqual(self.request("status")["objects"], [])
        self.assertEqual(self.request("load", str(self.work / "session.pse"))["loaded"], ["pred"])
        self.assertEqual(self.count_atoms("pred"), "count_atoms: 8 atoms")

        self.assertIn("Use 'py' for Python", self.fails("cmd", "python 1+1"))
        self.assertIn("Use 'stop' to end the session", self.fails("cmd", "quit"))
        self.assertIn("NameError", self.fails("cmd", "nosuchcommand"))
        self.assertIn("sys.exit()", self.fails("py", "raise SystemExit(1)"))
        self.assertEqual(self.count_atoms("pred"), "count_atoms: 8 atoms")
        self.assertIn("Invalid selection name", self.fails("contacts", "lig", "pocket"))

        polar = self.request("contacts", "resn LIG", "chain A", "--cutoff", "5.0")
        pairs = [f"{c['atom1'].split('/')[-1]}-{c['atom2'].split('/')[-1]}" for c in polar["contacts"]]
        self.assertEqual((polar["count"], pairs), (1, ["O1-N"]))
        self.assertEqual(self.request("contacts", "resn LIG", "chain A", "--cutoff", "5.0", "--all")["count"], 3)
        cut = self.request("contacts", "resn LIG", "chain A", "--cutoff", "5.0", "--all", "--limit", "2")
        self.assertEqual((len(cut["contacts"]), cut["truncated"]), (2, True))

        self.request("style", "pocket", "pred")
        self.assertEqual(self.count_atoms("pocket"), "count_atoms: 1 atoms")

        self.assertIn("matched 0 atoms", self.fails("camera", "zoom", "resn ZZZ"))
        self.assertIn("matched 0 atoms", self.fails("save", str(self.work / "none.pdb"), "--selection", "resn ZZZ"))

        slow = subprocess.Popen(self.ctl + ["py", "import time; time.sleep(3)"], cwd=self.work, env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.8)
            started = time.monotonic()
            ping = self.request("status")
            self.assertLess(time.monotonic() - started, 1.5)
            self.assertTrue(ping["busy"])
        finally:
            slow.communicate(timeout=60)
        self.assertFalse(self.request("status")["busy"])

    def test_state_file_is_released_when_the_session_ends(self) -> None:
        self.assertTrue(self.state.is_file())
        self.assertEqual(self.request("stop"), {"stopped": True})
        self.assertFalse(self.state.exists())
        self.assertEqual(self.proc.wait(timeout=10), 0)


@unittest.skipUnless(_pymol_runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class RealSessionLifecycleTests(unittest.TestCase):
    def test_stop_then_start_replaces_the_session_and_keeps_it_reachable(self) -> None:
        pymol_bin = Path(_pymol_runtime()).parent / "pymol"
        if not pymol_bin.is_file():
            self.skipTest("no pymol executable next to the test python")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            state = work / "state.json"
            env = {**os.environ, "PYMOL_CTL_STATE_FILE": str(state), "QT_QPA_PLATFORM": "offscreen"}
            ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]

            def run(*args):
                done = subprocess.run(ctl + list(args), cwd=work, env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr)
                return json.loads(done.stdout)

            first = run("start", "--pymol-bin", str(pymol_bin))
            self.assertEqual(first["reused"], False)
            self.assertTrue(pymol_ctl._session_running(first["pid"]))
            self.assertEqual(run("start")["reused"], True)
            self.assertEqual(run("stop"), {"stopped": True})
            second = run("start", "--pymol-bin", str(pymol_bin))
            self.assertNotEqual(second["pid"], first["pid"])
            time.sleep(1.0)
            self.assertEqual(run("status")["pid"], second["pid"])
            self.assertEqual(run("stop"), {"stopped": True})
            self.assertEqual(run("stop"), {"stopped": False, "reason": "no active session"})
            self.assertFalse(state.exists())
            self.assertFalse(pymol_ctl._session_running(second["pid"]))


@unittest.skipUnless(_pymol_runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class ReservedNameRealPymolTest(unittest.TestCase):
    def test_every_sanitized_name_survives_create_unchanged(self) -> None:
        code = (
            "import sys, pymol2, pymol_ops\n"
            "names = [chr(x) for x in range(97, 123)] + ['model', 'target', 'lig', 'chain', 'first']\n"
            "bad = []\n"
            "with pymol2.PyMOL() as pm:\n"
            "    cmd = pm.cmd\n"
            "    cmd.fab('ACDEFGHIK', 'src')\n"
            "    for name in names:\n"
            "        for obj in cmd.get_object_list('all'):\n"
            "            if obj != 'src': cmd.delete(obj)\n"
            "        safe = pymol_ops._sanitize_object_name(name)\n"
            "        cmd.create(safe, 'src')\n"
            "        stored = [o for o in cmd.get_object_list('all') if o != 'src']\n"
            "        if not stored or stored[0] != safe: bad.append((name, safe, stored))\n"
            "print('BAD=' + repr(bad))\n"
        )
        env = {**os.environ, "PYTHONPATH": str(SCRIPTS)}
        done = subprocess.run([_pymol_runtime(), "-c", code], capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("BAD=[]", done.stdout)


if __name__ == "__main__":
    unittest.main()
