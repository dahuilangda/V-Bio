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


class CommandTests(unittest.TestCase):
    def test_command_errors_are_surfaced_with_the_pymol_diagnostic(self) -> None:
        class Raising(FakeCmd):
            def do(self, command, echo=0):
                print("Error: Unknown color.")
        with self.assertRaisesRegex(ValueError, "Error: Unknown color."):
            pymol_ops.run_command(Raising(), "color nonexistent_color_xyz, pred")
        plain = pymol_ops.run_command(FakeCmd(), "count_atoms pred")
        self.assertEqual((plain["command"], plain["output"], plain["truncated"]), ("count_atoms pred", "", False))

    def test_commands_that_pymol_only_reports_through_python_are_errors(self) -> None:
        class Do(FakeCmd):
            def do(self, command, echo=0):
                print("NameError: name 'nosuchcommand' is not defined")
                print("SyntaxError: invalid syntax")
        with self.assertRaisesRegex(ValueError, "NameError"):
            pymol_ops.run_command(Do(), "nosuchcommand")

    def test_python_mode_and_quit_never_reach_pymol(self) -> None:
        cmd = FakeCmd()
        for command in ("python 1+1", "   python 1+1", "\npython 2+2", "count_atoms pred\npython 2+2", "PYTHON 1+1"):
            with self.subTest(command=command), self.assertRaisesRegex(ValueError, "Use 'py' for Python"):
                pymol_ops.run_command(cmd, command)
        with self.assertRaisesRegex(ValueError, "Use 'stop' to end the session"):
            pymol_ops.run_command(cmd, "quit")
        pymol_ops.run_command(cmd, "set_name python_mode, pred")
        self.assertEqual([c[0] for c in cmd.calls], ["do"])

    def test_long_output_is_cut_and_flagged(self) -> None:
        class Chatty(FakeCmd):
            def do(self, command, echo=0):
                print("line" * 10000)
        result = pymol_ops.run_command(Chatty(), "iterate all, print(name)")
        self.assertEqual(len(result["output"]), pymol_ops.MAX_COMMAND_OUTPUT)
        self.assertTrue(result["truncated"])

    def test_python_exit_and_syntax_errors_are_reported_as_errors(self) -> None:
        with self.assertRaisesRegex(ValueError, r"SyntaxError: invalid syntax \(line 1\)"):
            pymol_ops.run_python(FakeCmd(), "def (")
        pymol = types.ModuleType("pymol")
        pymol.stored, pymol.util = types.SimpleNamespace(), types.SimpleNamespace()
        with mock.patch.dict(sys.modules, {"pymol": pymol}), self.assertRaisesRegex(ValueError, r"exit\(\) or sys.exit\(\)"):
            pymol_ops.run_python(FakeCmd(), "raise SystemExit(3)")
        with mock.patch.dict(sys.modules, {"pymol": pymol}):
            result = pymol_ops.run_python(FakeCmd(), "print('hi'); result = 41 + 1")
        self.assertEqual(result, {"stdout": "hi", "result": 42})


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


if __name__ == "__main__":
    unittest.main()
