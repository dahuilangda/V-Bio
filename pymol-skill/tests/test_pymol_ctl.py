from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "pymol" / "scripts"
sys.path.insert(0, str(SCRIPTS))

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


class FakeCmd:
    """Stands in for pymol.cmd: records calls and returns minimal valid values."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.colors: dict[str, object] = {}
        self.settings: dict[tuple[str, str], object] = {}

    def __getattr__(self, name: str):
        def record(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            if name == "set_color":
                self.colors[args[0]] = args[1]
            if name == "set" and len(args) >= 2:
                self.settings[(args[0], args[2] if len(args) > 2 else "")] = args[1]
            if name == "get_model":
                return type("Model", (), {"atom": [type("Atom", (), {"coord": (0.0, 0.0, 0.0)})()]})()
            return 0
        return record


class MemberSelectionTests(unittest.TestCase):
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


class BindingTests(unittest.TestCase):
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

    def test_command_errors_are_surfaced_with_the_pymol_diagnostic(self) -> None:
        class Raising(FakeCmd):
            def do(self, command, echo=0):
                print("Error: Unknown color.")
        with self.assertRaisesRegex(ValueError, "Error: Unknown color."):
            pymol_ops.run_command(Raising(), "color nonexistent_color_xyz, pred")
        self.assertEqual(pymol_ops.run_command(FakeCmd(), "count_atoms pred")["command"], "count_atoms pred")


class _PymolAvailable:
    @classmethod
    def runtime(cls) -> str | None:
        for key in ("PYMOL_SKILL_TEST_PYTHON",):
            value = os.environ.get(key, "").strip()
            if value and Path(value).is_file():
                return value
        return None


@unittest.skipUnless(_PymolAvailable.runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class RealPymolTests(unittest.TestCase):
    """Runs against a real PyMOL: spawn a headless session, drive it over the bridge, stop it."""

    def test_full_control_chain(self) -> None:
        runtime = _PymolAvailable.runtime()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "peptide.cif").write_text(PEPTIDE_CIF, encoding="utf-8")
            state = work / "state.json"
            env = {**os.environ, "PYMOL_CTL_STATE_FILE": str(state), "PYMOL_CTL_IDLE_TIMEOUT": "120",
                   "QT_QPA_PLATFORM": "offscreen"}
            ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]
            server_log = (work / "server.log").open("wb")
            proc = subprocess.Popen([runtime, str(SCRIPTS / "pymol_server.py")], cwd=work, env=env,
                                    stdout=server_log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 40
                while not state.is_file() and time.monotonic() < deadline and proc.poll() is None:
                    time.sleep(0.1)
                server_log.flush()
                self.assertTrue(state.is_file(), "bridge never wrote its state file:\n" + (work / "server.log").read_text()[-1500:])

                def run(*args):
                    done = subprocess.run(ctl + list(args), cwd=work, env=env, capture_output=True, text=True, timeout=300)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    return json.loads(done.stdout)

                self.assertEqual(run("status")["mode"], "headless")
                loaded = run("load", str(work / "peptide.cif"), "--name", "pred")
                self.assertEqual(loaded["atom_count"], 8)
                info = run("inspect", "pred")
                self.assertEqual(info["chains"][0]["chain"], "A")
                self.assertEqual(info["chains"][0]["non_natural"], ["U73"])
                self.assertEqual([l["resn"] for l in info["ligands"]], ["LIG"])
                self.assertEqual(info["metals"], ["ZN"])
                self.assertEqual(info["solvent_atoms"], 1)
                pocket = run("pocket", "resn LIG")
                self.assertGreaterEqual(pocket["count"], 1)
                self.assertGreater(run("sasa", "pred and polymer")["area_angstrom2"], 0)
                run("cmd", "count_atoms pred")
                self.assertEqual(run("cmd", "count_atoms pred")["output"], "count_atoms: 8 atoms")
                run("style", "complex", "pred")
                draft = run("render", str(work / "draft.png"), "--draft")
                self.assertTrue((work / "draft.png").is_file())
                self.assertLess(draft["width"], 1051)
                final = run("render", str(work / "final.png"), "--layout", "single")
                self.assertEqual((final["width"], final["height"], final["dpi"]), (1051, 840, 300))
                run("save", str(work / "session.pse"))
                self.assertTrue((work / "session.pse").is_file())
                self.assertEqual(run("cmd", "count_atoms pred")["output"], "count_atoms: 7 atoms")
                self.assertEqual(run("cmd", "count_atoms resn HOH")["output"], "count_atoms: 0 atoms")
                failed = subprocess.run(ctl + ["cmd", "color no_such_color_xyz, pred"], cwd=work, env=env,
                                        capture_output=True, text=True, timeout=60)
                self.assertEqual(failed.returncode, 1)
                self.assertIn("Unknown color", failed.stderr)
                self.assertGreaterEqual(len(run("history")["history"]), 10)
            finally:
                subprocess.run(ctl + ["stop"], cwd=work, env=env, capture_output=True, timeout=30)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                server_log.close()
            self.assertFalse(state.exists())


@unittest.skipUnless(_PymolAvailable.runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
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
        done = subprocess.run([_PymolAvailable.runtime(), "-c", code], capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("BAD=[]", done.stdout)


class SessionStateTests(unittest.TestCase):
    def test_stop_removes_a_stale_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            state.write_text(json.dumps({"transport": "http", "url": "http://127.0.0.1:1/rpc", "token": "x"}), encoding="utf-8")
            done = subprocess.run([sys.executable, str(SCRIPTS / "pymol_ctl.py"), "--session", str(state), "stop"],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout), {"stopped": True})
            self.assertFalse(state.exists())


if __name__ == "__main__":
    unittest.main()
