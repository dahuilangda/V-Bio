from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from array import array
from pathlib import Path

from pymol_support import PEPTIDE_CIF, SCRIPTS, desktop_session, pymol_launcher, pymol_runtime, rcsb_reachable, wait_until


def write_map(path: Path, grid: int = 16, spacing: float = 5.0) -> None:
    half = (grid - 1) / 2
    values = array("f", (3.0 * math.exp(-(((i - half) ** 2 + (j - half) ** 2 + (k - half) ** 2) * spacing ** 2) / 400.0)
                          for k in range(grid) for j in range(grid) for i in range(grid)))
    header = struct.pack("<10i", grid, grid, grid, 2, 0, 0, 0, grid, grid, grid)
    header += struct.pack("<6f", grid * spacing, grid * spacing, grid * spacing, 90.0, 90.0, 90.0)
    header += struct.pack("<3i", 1, 2, 3)
    header += struct.pack("<3f", min(values), max(values), sum(values) / len(values))
    header += struct.pack("<2i", 1, 0) + bytes(196) + b"MAP " + struct.pack("<i", 0x00004144) + struct.pack("<i", 0) + bytes(800)
    with path.open("wb") as handle:
        handle.write(header)
        values.tofile(handle)


def ink_bounds(path: Path, match) -> tuple[int, int, int, int] | None:
    data = path.read_bytes()
    position, chunks = 8, []
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        body = data[position + 8:position + 8 + length]
        if kind == b"IHDR":
            width, height, _, color, _, _, _ = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            chunks.append(body)
        position += 12 + length
    channels = {2: 3, 6: 4}[color]
    raw = zlib.decompress(b"".join(chunks))
    stride = width * channels
    found = []
    previous = bytearray(stride)
    for offset in range(0, len(raw), stride + 1):
        filter_kind = raw[offset]
        line = bytearray(raw[offset + 1:offset + 1 + stride])
        for index in range(stride):
            left = line[index - channels] if index >= channels else 0
            up = previous[index]
            corner = previous[index - channels] if index >= channels else 0
            if filter_kind == 1:
                line[index] = (line[index] + left) & 255
            elif filter_kind == 2:
                line[index] = (line[index] + up) & 255
            elif filter_kind == 3:
                line[index] = (line[index] + (left + up) // 2) & 255
            elif filter_kind == 4:
                pa, pb, pc = abs(up - corner), abs(left - corner), abs(left + up - 2 * corner)
                line[index] = (line[index] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
        y = offset // (stride + 1)
        found += [(x, y) for x in range(width) if match(line[x * channels:x * channels + 3])]
        previous = line
    if not found:
        return None
    return (min(x for x, _ in found), max(x for x, _ in found) + 1, min(y for _, y in found), max(y for _, y in found) + 1, len(found))


def blue(pixel) -> bool:
    return pixel[2] > 200 and pixel[0] < 80 and pixel[1] < 80


@unittest.skipUnless(pymol_runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class SessionCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        (self.work / "peptide.cif").write_text(PEPTIDE_CIF, encoding="utf-8")
        self.state = self.work / "state.json"
        self.env = {**os.environ, "PYMOL_CTL_STATE_FILE": str(self.state), "PYMOL_CTL_IDLE_TIMEOUT": "300",
                    "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"}
        self.ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]
        self.log = (self.work / "server.log").open("wb")
        self.addCleanup(self.log.close)
        self.proc = subprocess.Popen([pymol_runtime(), str(SCRIPTS / "pymol_server.py")], cwd=self.work, env=self.env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        self.assertTrue(wait_until(self.state.is_file, 40), "bridge never wrote its state file:\n" + self.log_text())
        self.killed = False
        self.addCleanup(self.end_session)

    def log_text(self) -> str:
        self.log.flush()
        return (self.work / "server.log").read_text(errors="replace")[-1500:]

    def end_session(self) -> None:
        subprocess.run(self.ctl + ["stop"], cwd=self.work, env=self.env, capture_output=True, timeout=30)
        try:
            code = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.fail("server did not exit after stop")
        self.assertEqual(code, -9 if self.killed else 0, self.log_text())

    def raw(self, *args: object, timeout: float = 300) -> subprocess.CompletedProcess:
        return subprocess.run(self.ctl + [str(arg) for arg in args], cwd=self.work, env=self.env, capture_output=True,
                              text=True, timeout=timeout)

    def ask(self, *args: object, timeout: float = 300) -> dict:
        done = self.raw(*args, timeout=timeout)
        self.assertEqual(done.returncode, 0, done.stderr + self.log_text())
        return json.loads(done.stdout)

    def fails(self, *args: object) -> str:
        done = self.raw(*args, timeout=60)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertNotIn("Traceback", done.stderr)
        return done.stderr

    def usage(self, *args: object) -> None:
        self.assertEqual(self.raw(*args, timeout=60).returncode, 2)

    def load(self) -> dict:
        return self.ask("load", self.work / "peptide.cif", "--name", "pred")

    def build_receptor(self) -> None:
        self.ask("py", "cmd.fab('ACDEFGHIKLMNPQRSTVWY', 'receptor'); cmd.translate([40, 0, 0], 'receptor')")

    def count(self, selection: str) -> int:
        return int(self.ask("cmd", f"count_atoms {selection}")["output"].split()[1])

    def names(self) -> list[str]:
        return [entry["name"] for entry in self.ask("object", "list")["objects"]]


class SessionTests(SessionCase):
    def test_the_session_reports_itself_and_its_history(self) -> None:
        status = self.ask("status")
        self.assertEqual((status["mode"], status["busy"], isinstance(status["version"], str)), ("headless", False, True))
        self.load()
        self.assertEqual(self.ask("status")["objects"], ["pred"])
        self.ask("select", "ligand", "resn LIG")
        history = self.ask("history")["history"]
        self.assertEqual([(entry["method"], entry["params"].get("name")) for entry in history], [("load", "pred"), ("select", "ligand")])

    def test_stop_ends_the_session_and_releases_the_state_file(self) -> None:
        self.assertEqual(self.ask("stop"), {"stopped": True})
        self.assertEqual(self.proc.wait(timeout=10), 0)
        self.assertFalse(self.state.exists())
        self.assertEqual(self.ask("stop"), {"stopped": False, "reason": "no active session"})
        self.assertIn("No active PyMOL session", self.fails("status"))

    def test_a_crashed_session_is_reported_and_can_be_replaced(self) -> None:
        self.killed = True
        self.proc.kill()
        self.proc.wait(timeout=10)
        self.assertIn("the PyMOL process ended", self.fails("status"))
        self.assertFalse(self.state.exists())
        self.assertEqual(self.ask("stop"), {"stopped": False, "reason": "no active session"})

    def test_the_command_channel_stops_at_errors_and_refuses_process_enders(self) -> None:
        self.load()
        self.assertEqual(self.ask("cmd", "count_atoms pred; count_atoms resn LIG"),
                         {"statements": 2, "output": "count_atoms: 8 atoms\ncount_atoms: 2 atoms", "truncated": False})
        self.assertEqual(self.ask("cmd", "bg_color white")["output"], "(no output)")
        message = self.fails("cmd", "color no_such_color_xyz, pred\ncount_atoms pred\nshow sticks")
        self.assertIn("Statement 1 of 3 failed: color no_such_color_xyz, pred", message)
        self.assertIn("2 later statement(s) were not run.", message)
        for command in ("bg_color white; quit", "count_atoms pred\nquit", "python", "reinitialize"):
            with self.subTest(command=command):
                self.assertIn("Use 'py' for Python" if command == "python" else "Use 'stop'", self.fails("cmd", command))
        self.assertIn("PyMOL aborts when 'rms' receives an empty selection", self.fails("cmd", "rms nosuchsel, pred"))
        self.assertIn("Use the client commands", self.fails("py", "cmd.quit()"))
        self.assertEqual(self.ask("status")["objects"], ["pred"])
        self.assertEqual(self.ask("cmd", "rms_cur pred and polymer, pred and polymer")["output"], "(no output)")


@unittest.skipUnless(pymol_runtime() and pymol_launcher(), "needs the pymol launcher")
class LifecycleTests(unittest.TestCase):
    def test_stop_then_start_replaces_the_session_and_keeps_it_reachable(self) -> None:
        pymol_bin = Path(pymol_runtime()).parent / "pymol"
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            state = work / "state.json"
            env = {**os.environ, "PYMOL_CTL_STATE_FILE": str(state), "QT_QPA_PLATFORM": "offscreen"}
            ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]

            def start(*args: object) -> dict:
                done = subprocess.run(ctl + [str(arg) for arg in args], cwd=work, env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stderr)
                return json.loads(done.stdout)

            first = start("start", "--headless", "--pymol-bin", pymol_bin)
            self.assertEqual((first["reused"], isinstance(first["pid"], int)), (False, True))
            self.assertEqual(start("start", "--headless")["reused"], True)
            self.assertEqual(start("stop"), {"stopped": True})
            second = start("start", "--headless", "--pymol-bin", pymol_bin)
            self.assertNotEqual(second["pid"], first["pid"])
            self.assertTrue(wait_until(lambda: start("status")["pid"] == second["pid"]))
            self.assertEqual(start("stop"), {"stopped": True})
            self.assertFalse(state.exists())


@unittest.skipUnless(pymol_runtime() and pymol_launcher() and desktop_session(), "needs the pymol launcher and a desktop session")
class WindowLifecycleTests(unittest.TestCase):
    def test_the_window_is_reused_and_closes_on_stop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "peptide.cif").write_text(PEPTIDE_CIF, encoding="utf-8")
            state = work / "state.json"
            env = {key: value for key, value in os.environ.items() if key != "QT_QPA_PLATFORM"}
            env["PYMOL_CTL_STATE_FILE"] = str(state)
            ctl = [sys.executable, str(SCRIPTS / "pymol_ctl.py")]

            def ask(*args: object) -> dict:
                done = subprocess.run(ctl + [str(arg) for arg in args], cwd=work, env=env, capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                return json.loads(done.stdout)

            first = ask("start", "--pymol-bin", str(pymol_launcher()))
            self.assertEqual((first["mode"], first["reused"]), ("window", False))
            self.assertEqual(ask("load", str(work / "peptide.cif"))["object"], "peptide")
            self.assertEqual(ask("start")["reused"], True)
            self.assertEqual(ask("stop"), {"stopped": True})
            self.assertFalse(state.exists())
            done = subprocess.run(ctl + ["status"], cwd=work, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 1)
            self.assertIn("No active PyMOL session", done.stderr)


class DataTests(SessionCase):
    def test_inspect_sequence_and_listing(self) -> None:
        loaded = self.load()
        self.assertEqual((loaded["object"], loaded["atom_count"], loaded["states"], loaded["kind"]), ("pred", 8, 1, "molecule"))
        info = self.ask("inspect", "pred")
        self.assertEqual((info["chains"][0]["chain"], info["chains"][0]["non_natural"], [item["resn"] for item in info["ligands"]]),
                         ("A", ["U73"], ["LIG"]))
        self.assertEqual((info["metals"], info["solvent_atoms"], info["hydrogens"], info["altlocs"]), (["ZN"], 1, 0, 0))
        self.ask("object", "create", "ligand", "pred and resn LIG")
        self.assertEqual([(entry["name"], entry["type"], entry["atoms"]) for entry in self.ask("inspect")["objects"]],
                         [("pred", "molecule", 8), ("ligand", "molecule", 2)])
        chain = self.ask("sequence", "pred and polymer")["chains"][0]
        self.assertEqual(chain["chain"], "A")
        self.assertIn("Object 'ghost' is not loaded", self.fails("inspect", "ghost"))

    def test_mirrored_helix_keeps_its_pose_and_author_assignments(self) -> None:
        self.ask("py", "cmd.fab('AAAAAAAAAAAA', 'helix', ss=1, chain='B'); cmd.remove('hydro'); "
                 "cmd.alter_state(1, 'helix', 'x=-x'); cmd.alter('helix', \"ss=''\")")
        path = self.work / "helix.pdb"
        self.ask("save", path, "--selection", "helix")
        loaded = self.ask("load", path, "--name", "mirror")
        self.assertGreaterEqual(self.count("mirror and name CA and ss H"), 8)
        self.assertEqual(self.names(), ["helix", "mirror"])
        self.ask("py", "stored.xyz=cmd.get_coords('mirror').tolist(); cmd.alter('mirror and resi 5', \"ss='S'\")")
        self.ask("style", "complex", "mirror")
        self.assertEqual(self.count("mirror and resi 5 and name CA and ss S"), 1)
        self.ask("edit", "recompute-ss", "mirror")
        self.assertGreaterEqual(self.count("mirror and name CA and ss H"), 8)
        self.ask("py", "assert stored.xyz == cmd.get_coords('mirror').tolist()")
        self.assertEqual(loaded["atom_count"], self.count("mirror"))

    def test_saving_follows_the_file_type_and_the_state(self) -> None:
        self.load()
        self.ask("object", "copy", "second", "pred")
        self.ask("states", "join", "both", "pred", "second")
        everything = self.ask("save", self.work / "both.pdb", "--selection", "object both", "--state", "all")
        one = self.ask("save", self.work / "one.pdb", "--selection", "object both", "--state", "2")
        self.assertGreater(everything["bytes"], one["bytes"])
        for name in ("ligand.sdf", "receptor.pqr", "chain.fasta", "view.wrl"):
            self.assertGreater(self.ask("save", self.work / name, "--selection", "pred and polymer")["bytes"], 0)
        self.assertGreater(self.ask("save", self.work / "session.pse")["bytes"], 0)
        self.ask("cmd", "delete all")
        self.assertEqual(self.ask("load", self.work / "session.pse")["loaded"], ["pred", "second", "both"])
        self.assertEqual(len(self.ask("load", self.work / "both.pdb", "--name", "states", "--split-states")["objects"]), 2)
        self.assertEqual(self.ask("load", self.work / "both.pdb", "--name", "second_only", "--state", "2")["states"], 1)
        self.assertIn("holds the whole session", self.fails("save", self.work / "part.pse", "--selection", "pred"))

    def test_states_are_split_and_joined(self) -> None:
        self.load()
        self.ask("object", "copy", "copy", "pred")
        self.assertEqual(self.ask("states", "join", "joined", "pred", "copy")["states"], 2)
        self.assertEqual(self.ask("states", "split", "joined")["created"], ["joined_state0001", "joined_state0002"])
        self.assertIn("has one state", self.fails("states", "split", "pred"))
        self.ask("object", "delete", "joined", "joined_state0001", "joined_state0002", "copy")
        self.assertEqual(self.ask("object", "list")["objects"], [{"name": "pred", "type": "molecule", "atoms": 8, "states": 1}])

    def test_local_plip_uses_a_separate_optional_overlay(self) -> None:
        if not self.ask("doctor").get("plip_bin"):
            self.skipTest("PLIP is not installed")
        if not rcsb_reachable():
            self.skipTest("files.rcsb.org is not reachable")
        self.ask("load", "3PTB", "--name", "trypsin", timeout=180)
        selections = ("trypsin and polymer", "trypsin and resn BEN")
        view = self.ask("camera", "get")
        profile = self.ask("plip", *selections)
        self.assertEqual((profile["mode"], profile["ligand_residues"]), ("small-molecule", 1))
        self.assertTrue(profile["interactions"])
        self.assertIsNone(profile["object"])
        self.assertEqual(self.names(), ["trypsin"])
        overlay = self.ask("plip", *selections, "--types", "hydrophobic_interaction", "--show", "contacts_layer")
        self.assertEqual(overlay["object"], "contacts_layer")
        self.assertEqual(set(overlay["counts"]), {"hydrophobic_interaction"})
        self.assertEqual(self.ask("camera", "get"), view)
        self.ask("object", "delete", "contacts_layer")
        self.assertEqual(self.names(), ["trypsin"])

    def test_structures_are_fetched_from_the_rscb_and_analysed(self) -> None:
        if not rcsb_reachable():
            self.skipTest("files.rcsb.org is not reachable")
        fetched = self.ask("load", "3PTB", "--name", "trypsin", "--assembly", "1", timeout=180)
        self.assertEqual((fetched["source"], fetched["kind"], fetched["assembly"]), ("rcsb:3ptb", "molecule", 1))
        self.assertGreater(fetched["atom_count"], 1000)
        self.assertTrue(Path(fetched["file"]).is_file())
        charged = self.ask("electrostatics", "trypsin")
        self.assertEqual((charged["object"], charged["method"], charged["range_kt_e"]), ("trypsin_esp", "coulomb_local", [-3.0, 3.0]))
        self.assertEqual(self.ask("inspect", "trypsin")["hydrogens"], 0)
        density = self.ask("load", "3PTB", "--type", "2fofc", "--name", "density", timeout=240)
        self.assertEqual(density["kind"], "map")
        self.assertGreater(self.ask("map", "info", "density")["max"], 1.0)
        mesh = self.ask("map", "mesh", "density", "trypsin and resn BEN")
        self.assertEqual([entry["type"] for entry in self.ask("object", "list")["objects"] if entry["name"] == mesh["mesh"]], ["mesh"])
        self.assertIn("Could not fetch", self.fails("load", "0ZZZ"))


class ObjectTests(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.load()
        self.build_receptor()

    def test_selections_are_named_listed_and_read(self) -> None:
        created = self.ask("select", "pocket", "pred and polymer")
        self.assertEqual((created["atoms"], created["residues"], created["sample"]), (3, 2, ["A/GLY1", "A/GLY2"]))
        self.assertEqual(self.ask("select", "pocket")["atoms"], 3)
        self.assertEqual(self.ask("select")["selections"], [{"name": "pocket", "atoms": 3}])
        self.assertIn("matched 0 atoms", self.fails("select", "void", "resn ZZZ"))
        self.assertIn("is an object", self.fails("select", "pred", "polymer"))
        self.assertEqual(self.ask("select", "pocket", "--delete")["selections"], [])
        page = self.ask("atoms", "receptor and name CA", "--limit", "4")
        self.assertEqual((page["total"], page["count"], page["has_more"], page["atoms"][0]["resi"]), (20, 4, True, "1"))
        self.assertFalse(self.ask("atoms", "receptor and name CA", "--limit", "0")["has_more"])

    def test_objects_are_copied_renamed_split_created_extracted_and_deleted(self) -> None:
        self.ask("object", "copy", "work", "pred")
        self.assertEqual(self.ask("object", "rename", "work", "renamed")["to"], "renamed")
        self.assertIn("already exists", self.fails("object", "rename", "renamed", "receptor"))
        self.ask("py", "cmd.alter('renamed and resn U73', 'chain=\"B\"'); cmd.sort('renamed')")
        split = self.ask("object", "split", "renamed")
        self.assertEqual((split["created"], split["source_kept"]), (["renamed_A", "renamed_B", "renamed_C", "renamed_D"], True))
        created = self.ask("object", "create", "ligand", "resn LIG")
        self.assertEqual((created["atoms"], created["source_objects"]), (6, ["pred", "renamed", "renamed_B"]))
        extracted = self.ask("object", "extract", "ion", "renamed and resn ZN")
        self.assertEqual((extracted["atoms"], extracted["source_objects"]), (1, ["renamed"]))
        self.assertIn("has one chain", self.fails("object", "split", "ligand"))
        self.assertIn("Nothing named 'ghost'", self.fails("object", "delete", "ghost"))
        self.ask("object", "delete", "ligand", "ion", "renamed", "renamed_A", "renamed_B", "renamed_C", "renamed_D")
        self.assertEqual(self.names(), ["pred", "receptor"])

    def test_atoms_are_edited_in_place(self) -> None:
        added = self.ask("edit", "add-hydrogens", "pred")
        self.assertGreater(added["hydrogens_after"], added["hydrogens_before"])
        self.assertGreater(self.ask("inspect", "pred")["hydrogens"], 0)
        self.assertGreater(self.ask("edit", "remove-hydrogens", "pred")["removed"], 0)
        self.assertEqual(self.ask("edit", "remove-waters", "pred")["removed"], 1)
        self.ask("edit", "rename-chain", "pred and resn LIG", "L")
        self.assertEqual(self.ask("inspect", "pred")["ligands"][0]["chain"], "L")
        renumbered = self.ask("edit", "renumber", "pred and polymer", "100", "5")
        self.assertEqual((renumbered["residues"], renumbered["first"], renumbered["last"]), (2, 100, 105))
        self.assertEqual([row["resi"] for row in self.ask("atoms", "pred and polymer", "--limit", "0")["atoms"]], ["100", "100", "105"])
        self.assertEqual(set(self.ask("edit", "recompute-ss", "receptor")), {"recompute-ss", "helix_atoms", "sheet_atoms"})
        removed = self.ask("edit", "remove", "pred and resn ZN")
        self.assertEqual((removed["removed"], removed["emptied_objects"]), (1, []))
        self.assertIn("would empty every object", self.fails("edit", "remove", "all"))
        self.assertEqual(self.ask("edit", "remove", "receptor")["emptied_objects"], ["receptor"])


class ViewTests(SessionCase):
    HEAVY = "receptor and not hydro"

    def setUp(self) -> None:
        super().setUp()
        self.load()
        self.build_receptor()

    def test_representations_are_shown_hidden_and_replaced(self) -> None:
        heavy = self.count(self.HEAVY)
        shown = self.ask("show", "cartoon", self.HEAVY)
        self.assertEqual((shown["atoms"], self.count(f"{self.HEAVY} and rep cartoon")), (heavy, heavy))
        self.ask("show", "sticks", self.HEAVY)
        self.assertGreater(self.count(f"{self.HEAVY} and rep sticks"), 0)
        self.ask("show", "--only", "cartoon", self.HEAVY)
        self.assertEqual(self.count(f"{self.HEAVY} and rep sticks"), 0)
        self.ask("show", "sticks", "pred and resn LIG")
        hidden = self.ask("hide", "sticks", "pred and resn LIG")
        self.assertEqual((hidden["atoms"], self.count("pred and resn LIG and rep sticks")), (2, 0))
        self.usage("show", "sticks2", "pred")
        self.assertIn("Invalid selection name", self.fails("hide", "sticks", "ghost"))

    def test_color_schemes_and_gradients(self) -> None:
        self.assertEqual(self.ask("color", "marine", self.HEAVY)["atoms"], self.count(self.HEAVY))
        self.assertEqual(self.ask("color", "by-chain", "pred and polymer")["colors"], {"A": "0x83B8CB"})
        self.assertEqual(self.ask("color", "by-ss", self.HEAVY)["colors"]["helix"], "atlas_binder")
        self.assertEqual(self.ask("color", "by-element", "pred and resn LIG", "--carbon", "palegreen")["colors"]["carbon"], "palegreen")
        self.assertIn("Unknown color", self.fails("color", "no_such_color", "pred"))
        self.assertEqual(self.ask("spectrum", "b", "pred", "--min", "0", "--max", "100")["range"], [0.0, 100.0])
        self.assertGreater(self.ask("spectrum", "b", "pred", "--putty")["range"][1], 0)

    def test_labels_and_settings(self) -> None:
        labelled = self.ask("label", "receptor and resi 1-3")
        self.assertTrue(labelled["per_residue"])
        self.assertEqual(labelled["layers"], ["receptor_labels"])
        self.assertEqual(self.count("receptor_labels and rep labels"), 3)
        self.assertEqual(self.count("receptor and rep labels"), 0)
        self.ask("save", self.work / "with_labels.cif")
        self.assertNotIn("VLBL", (self.work / "with_labels.cif").read_text())
        self.ask("hide", "labels", "receptor_labels")
        self.assertEqual(self.count("receptor_labels and rep labels"), 0)
        self.ask("show", "labels", "receptor_labels")
        self.ask("label", "receptor and resi 2", "--clear")
        self.assertEqual(self.count("receptor_labels and rep labels"), 2)
        self.ask("render", self.work / "labels.png", "--width", 320, "--height", 240, "--views", 2)
        self.ask("py", "cmd.delete('receptor_labels')")
        self.ask("camera", "turn", "y", "12")
        self.assertEqual(self.count("rep labels"), 0)
        self.ask("label", "receptor and resi 1-3")
        self.ask("label", "receptor", "--clear")
        self.assertEqual(self.count("rep labels"), 0)
        self.assertEqual(self.ask("label", "pred and resn LIG", "--text", "name", "--color", "black")["atoms"], 2)
        self.assertIn("Invalid label text", self.fails("label", "pred", "--text", "no_such_var"))
        self.assertEqual(self.ask("set", "cartoon_transparency", "0.5", "receptor")["value"], "0.50000")
        self.assertEqual(self.ask("set", "cartoon_transparency", "0.5", self.HEAVY),
                         {"setting": "cartoon_transparency", "selection": self.HEAVY, "atoms": self.count(self.HEAVY)})
        self.assertEqual(self.ask("get", "cartoon_transparency", "receptor")["text"], "0.50000")
        self.assertEqual(self.ask("set", "orthoscopic", "off")["value"], "off")
        self.assertEqual(self.ask("get", "orthoscopic")["value"], 0)
        self.assertEqual(self.ask("set", "label_position", "0,0,1.5")["value"], "[ 0.00000, 0.00000, 1.50000 ]")
        self.assertEqual(self.ask("unset", "cartoon_transparency", "receptor")["unset"], True)
        self.assertIn("unknown Setting", self.fails("set", "no_such_setting", "1"))
        self.assertIn("Per-atom values cannot be read back", self.fails("get", "cartoon_transparency", self.HEAVY))
        self.assertEqual(self.ask("setting", "ray_trace_mode")["settings"][0]["name"], "ray_trace_mode")
        self.assertGreater(self.ask("setting", "--prefix", "cartoon_transparency")["count"], 0)
        self.assertIn("No setting named", self.fails("setting", "no_such_setting"))


class AnalysisTests(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.load()
        self.build_receptor()

    def test_measurements_need_single_atoms(self) -> None:
        donor, acceptor = "pred and resn LIG and name O1", "pred and resi 3 and name N"
        distance = self.ask("measure", "distance", donor, acceptor, "--name", "bond")
        self.assertEqual((distance["atoms"], distance["unit"], distance["object"]), (["pred/B/LIG1/O1", "pred/A/U733/N"], "angstrom", "bond"))
        self.assertAlmostEqual(distance["value"], 4.76, places=1)
        self.assertEqual(self.ask("measure", "angle", donor, acceptor, "pred and resi 1 and name N")["unit"], "degree")
        self.assertEqual(self.ask("measure", "dihedral", donor, acceptor, "pred and resi 1 and name N", "pred and resi 2 and name O")["unit"], "degree")
        extent = self.ask("measure", "extent", "pred and resn LIG")
        self.assertEqual(extent["size"], [1.2, 0.0, 0.0])
        self.assertEqual(len(self.ask("measure", "center", "pred and resn LIG")["value"]), 3)
        self.assertGreaterEqual(self.ask("measure", "overlap", "pred and resn ZN", "pred and resn HOH")["value"], 0.0)
        self.assertIn("needs single atoms", self.fails("measure", "distance", "pred and resn LIG", acceptor))
        self.assertIn("takes 2 selection(s)", self.fails("measure", "distance", donor))

    def test_contacts_and_pocket(self) -> None:
        polar = self.ask("contacts", "pred and resn LIG", "pred and chain A", "--cutoff", "5")
        self.assertEqual((polar["count"], [f"{c['atom1'].split('/')[-1]}-{c['atom2'].split('/')[-1]}" for c in polar["contacts"]]), (1, ["O1-N"]))
        self.assertEqual(self.ask("contacts", "pred and resn LIG", "pred and chain A", "--cutoff", "5", "--all")["count"], 3)
        cut = self.ask("contacts", "pred and resn LIG", "pred and chain A", "--cutoff", "5", "--all", "--limit", "2")
        self.assertEqual((len(cut["contacts"]), cut["truncated"]), (2, True))
        self.ask("contacts", "pred and resn LIG", "pred and chain A", "--cutoff", "5", "--show", "hbonds")
        self.assertEqual(self.names().count("hbonds"), 1)
        pocket = self.ask("pocket", "pred and resn LIG", "--object", "pred", "--select", "site")
        self.assertEqual((pocket["count"], pocket["residues"][0]["resn"]), (1, "U73"))
        self.assertEqual(self.ask("select", "site")["name"], "site")
        self.assertIn("matched 0 atoms", self.fails("pocket", "resn ZZZ"))

    def test_surface_areas_count_ligands_and_report_burial(self) -> None:
        ligand = self.ask("sasa", "pred and resn LIG", "--buried-by", "pred and polymer")
        self.assertGreater(ligand["area_angstrom2"], 20)
        self.assertAlmostEqual(1 - ligand["buried_fraction"], ligand["area_in_context_angstrom2"] / ligand["area_angstrom2"], places=3)
        self.assertEqual(self.ask("sasa", "pred and resn LIG", "--molecular")["mode"], "molecular")
        self.assertIn("Leave out --molecular", self.fails("sasa", "pred and resn LIG", "--molecular", "--buried-by", "pred and polymer"))
        relative = self.ask("sasa", "receptor and not hydro", "--per-residue", "--limit", "3")
        self.assertEqual((relative["residue_count"], len(relative["residues"]), relative["truncated"]), (20, 3, True))

    def test_interface_reports_buried_area_and_hotspots(self) -> None:
        interface = self.ask("interface", "receptor and resi 1-12", "receptor and resi 13-20", "--per-residue", "--limit", "3")
        self.assertGreater(interface["buried_surface_area_angstrom2"], 0)
        self.assertAlmostEqual(interface["sasa_complex"],
                               interface["sasa_side1"] + interface["sasa_side2"] - 2 * interface["buried_surface_area_angstrom2"], delta=0.05)
        self.assertTrue(1 <= len(interface["side1_hotspots"]) <= 3)
        self.assertGreaterEqual(interface["side1_hotspots"][0]["buried_angstrom2"], interface["side1_hotspots"][1]["buried_angstrom2"])
        self.ask("py", "cmd.translate([-38, 0, 0], 'pred')")
        self.assertGreaterEqual(self.ask("interface", "receptor", "pred and resn LIG")["buried_surface_area_angstrom2"], 0)

    def test_alignment_moves_measures_and_ranks_residues(self) -> None:
        self.ask("object", "copy", "shifted", "receptor")
        self.ask("cmd", "translate [5, 0, 0], shifted")
        measured = self.ask("align", "shifted", "receptor", "--rmsd-only")
        self.assertEqual((measured["moved"], measured["rmsd_angstrom"]), (False, 5.0))
        moved = self.ask("measure", "distance", "shifted and name CA and resi 1", "receptor and name CA and resi 1")
        self.assertAlmostEqual(moved["value"], 5.0, places=2)
        aligned = self.ask("align", "shifted", "receptor", "--per-residue", "--b-factor", "--limit", "2")
        self.assertEqual((aligned["moved"], aligned["rmsd_angstrom"]), (True, 0.0))
        self.assertGreaterEqual(aligned["residues_aligned"], 16)
        self.assertEqual([row["rmsd_angstrom"] for row in aligned["per_residue"]], [0.0, 0.0])
        self.ask("object", "delete", "shifted")
        self.assertGreater(self.ask("align", "receptor", "receptor", "--method", "cealign")["aligned_residues"], 10)
        self.assertIn("Per-residue deviations need align or super", self.fails("align", "receptor", "receptor", "--method", "cealign", "--per-residue"))


class SceneTests(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.load()
        self.build_receptor()

    def test_scenes_and_the_camera(self) -> None:
        self.ask("scene", "store", "wide", "--message", "overview")
        self.ask("camera", "zoom", "pred and resn LIG", "3")
        zoomed = self.ask("camera", "get")["view"]
        self.ask("scene", "store", "pocket")
        self.assertEqual(self.ask("scene", "list")["scenes"], ["wide", "pocket"])
        self.ask("scene", "recall", "wide")
        self.assertNotEqual(self.ask("camera", "get")["view"], zoomed)
        self.assertEqual(self.ask("scene", "rename", "wide", "--new-name", "overview")["scenes"], ["overview", "pocket"])
        self.assertIn("is not defined", self.fails("scene", "recall", "nosuch"))
        self.ask("camera", "set", " ".join(str(value) for value in zoomed))
        self.assertEqual(self.ask("camera", "get")["view"], zoomed)
        self.ask("camera", "center", "pred and resn LIG")
        self.ask("camera", "turn", "y", "30")
        self.ask("camera", "move", "x", "2")
        self.assertEqual(self.ask("camera", "reset")["view"][:3], [1.0, 0.0, 0.0])
        self.ask("camera", "clip", "near", "5")
        self.assertEqual(self.ask("scene", "clear", "pocket")["scenes"], ["overview"])
        self.assertIn("takes different arguments", self.fails("camera", "turn", "y"))

    def test_rendering_keeps_the_session_and_offers_modes_and_views(self) -> None:
        self.ask("style", "complex", "receptor")
        before = self.ask("camera", "get")["view"]
        mode = self.ask("get", "ray_trace_mode")["text"]
        draft = self.ask("render", self.work / "draft.png", "--draft", "--width", "160", "--height", "120")
        self.assertEqual((draft["width"], draft["height"], draft["draft"], draft["bytes"] > 0), (160, 120, True, True))
        outlined = self.ask("render", self.work / "outline.png", "--draft", "--width", "160", "--height", "120", "--mode", "mono", "--no-shadows", "--transparent")
        self.assertTrue(outlined["bytes"] > 0)
        views = self.ask("render", self.work / "views.png", "--draft", "--width", "120", "--height", "90", "--views", "3")
        self.assertEqual((views["views"], len(views["pngs"]), all(Path(path).is_file() for path in views["pngs"])), (3, 3, True))
        self.assertEqual((self.ask("camera", "get")["view"], self.ask("get", "ray_trace_mode")["text"]), (before, mode))
        self.usage("render", self.work / "x.png", "--mode", "poster")

    def test_movies_are_rendered_as_frames(self) -> None:
        frames = self.ask("movie", "--frames", "3", "--degrees", "90", "--out-dir", self.work / "frames", "--width", "96", "--height", "72")
        self.assertEqual((frames["frames"], frames["video"]), (3, None))
        self.assertEqual(sorted(path.name for path in (self.work / "frames").iterdir()), ["frame_0001.png", "frame_0002.png", "frame_0003.png"])
        self.assertIn("ffmpeg", frames["encode_command"])
        self.usage("movie", "--motion", "spin and jump")

    def test_styles_keep_the_atoms_and_name_their_selections(self) -> None:
        pocket = self.ask("style", "pocket", "pred", "--ligand", "LIG")
        self.assertEqual((pocket["selections"], pocket["polar_contacts"], pocket["cutaway"]), ({"ligand": "pred_lig", "pocket": "pred_pocket"}, None, False))
        self.assertEqual((pocket["series"], pocket["palette"]), ("atlas", "atlas"))
        self.assertEqual(self.count("pred and resn HOH"), 1)
        self.assertEqual(self.count("pred_pocket"), 1)
        cavity = self.ask("style", "pocket", "pred", "--ligand", "LIG", "--cavity", "--surface", "0.5")
        self.assertEqual((cavity["cutaway"], cavity["selections"]["surface"]), (True, "pred_receptor_surface"))
        self.ask("py", "cmd.fab('ACDEFGHIKLMNPQRSTVWY', 'host'); cmd.create('lig', 'pred and resn LIG'); cmd.translate([-5, 0, 0], 'lig'); "
                        "cmd.create('complex', 'host or lig')")
        labelled = self.ask("style", "pocket", "complex", "--ligand", "LIG", "--labels")
        self.assertGreaterEqual(len(labelled["labels"]["labeled"]), 1)
        self.assertEqual((labelled["labels"]["layer"], labelled["series"]), ("complex_labels", "atlas"))
        again = self.ask("style", "pocket", "complex", "--ligand", "LIG", "--labels")
        self.assertEqual(again["labels"]["layer"], "complex_labels")
        self.ask("style", "complex", "complex")
        self.assertNotIn("complex_labels", self.names())
        self.ask("py", "cmd.alter('pred and chain A', \"chain='B'\"); cmd.create('bound', 'host or (pred and chain B and polymer)')")
        blank = self.ask("style", "interface", "bound", "--hotspot")
        self.assertEqual((blank["selections"]["receptor"], blank["selections"]["surface"]), ("bound_receptor", "bound_receptor_surface"))
        self.assertGreater(self.count("bound_receptor and name CA"), 10)
        self.assertEqual(self.ask("style", "complex", "receptor", "--surface", "0.5")["style"], "complex")
        self.assertEqual(self.ask("style", "confidence", "pred", "--scale", "0-1")["thresholds"], [0.5, 0.7, 0.9])
        self.assertNotIn("pred_pocket", [entry["name"] for entry in self.ask("select")["selections"]])
        interface = self.ask("style", "interface", "pred", "--hotspot", "--side-chains", "--series", "journal", "--palette", "npg")
        self.assertEqual((interface["style"], interface["series"], interface["palette"], interface["selections"]["surface"]),
                         ("interface", "journal", "npg", "pred_receptor_surface"))
        self.assertEqual([entry["type"] for entry in self.ask("object", "list")["objects"] if entry["name"] == "pred_receptor_surface"], ["molecule"])
        self.assertEqual(self.ask("style", "surface", "receptor", "--color-by", "yrb")["style"], "surface")
        self.assertEqual(self.ask("style", "studio", "--series", "mono")["series"], "mono")
        self.ask("object", "copy", "mobile", "pred")
        styled = self.ask("style", "align", "mobile", "--target", "pred")
        self.assertEqual((styled["moved"], styled["mobile"], styled["target"]), (True, "mobile", "pred"))
        self.assertIn("requires an object", self.fails("style", "complex"))
        self.assertIn("matched 0 atoms", self.fails("style", "pocket", "receptor", "--ligand", "ZZZ"))


class LabelScaleTests(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.ask("py", "cmd.pseudoatom('p', pos=[0, 0, 0]); cmd.hide('everything', 'p'); cmd.zoom('p', 8); cmd.set('label_color', "
                        "'0x0000FF'); cmd.unset('label_outline_color'); cmd.set('label_size', 18); cmd.set('label_position', [4.0, 0.0, "
                        "0.0], 'p'); cmd.label('p', '\"Ser195\"')")

    def ink(self, name: str, width: int, height: int) -> tuple[float, float, int]:
        self.ask("render", self.work / f"{name}.png", "--draft", "--width", str(width), "--height", str(height))
        found = ink_bounds(self.work / f"{name}.png", blue)
        return (found[0] - width / 2, found[1] - found[0], found[4]) if found else (0.0, 0.0, 0)

    def test_a_label_moves_by_viewport_pixels_while_its_text_scales_with_the_output(self) -> None:
        small = self.ink("small", 480, 360)
        large = self.ink("large", 960, 720)
        self.assertTrue(85 < small[0] < 100 and 85 < large[0] < 105, (small, large))
        self.assertAlmostEqual(large[1] / small[1], 2.0, delta=0.25)
        self.assertGreater(min(small[2], large[2]), 50)

    def test_a_label_depth_is_in_angstrom_and_does_not_scale_with_the_output(self) -> None:
        self.ask("cmd", "clip near, 60")
        self.ask("py", "cmd.show('spheres', 'p'); cmd.set('sphere_scale', 12.0, 'p'); cmd.color('gray50', 'p')")
        self.ask("py", "cmd.set('label_position', [0.0, 0.0, 25.0], 'p')")
        self.assertGreater(self.ink("far", 960, 720)[2], 50)
        self.ask("py", "cmd.set('label_position', [0.0, 0.0, 11.0], 'p')")
        self.assertEqual(self.ink("near", 960, 720)[2], 0)


class MapTests(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.build_receptor()
        write_map(self.work / "density.mrc")
        self.assertEqual(self.ask("load", self.work / "density.mrc", "--name", "density")["kind"], "map")

    def test_maps_are_contoured_colored_and_removed(self) -> None:
        info = self.ask("map", "info", "density")
        self.assertGreater(info["max"], info["sigma"])
        mesh = self.ask("map", "mesh", "density", "receptor and resi 1-5", "--level", "0.5")
        self.assertEqual((mesh["level"], mesh["carve"]), (0.5, 1.6))
        self.assertEqual([entry["type"] for entry in self.ask("object", "list")["objects"] if entry["name"] == "density_mesh"], ["mesh"])
        self.assertEqual(self.ask("map", "level", "density_mesh", "0.9")["level"], 0.9)
        self.assertEqual(self.ask("map", "surface", "density", "receptor and resi 6-10")["map"], "density")
        colored = self.ask("map", "color", "density", "receptor and resi 11-20", "--min", "-1", "--max", "1")
        self.assertEqual((colored["range"], colored["color"]), ([-1.0, 1.0], "density_ramp"))
        self.assertIn("is not a map", self.fails("map", "info", "receptor"))
        self.assertEqual(self.ask("map", "delete", "density_mesh", "density_surface", "density_ramp")["delete"], ["density_mesh", "density_surface", "density_ramp"])

    def test_symmetry_mates_are_created(self) -> None:
        self.ask("py", "cmd.set_symmetry('receptor', 28, 30, 34, 90, 90, 90, 'P 21 21 21')")
        result = self.ask("symmetry", "receptor", "--cutoff", "6", "--cell")
        self.assertGreater(result["count"], 0)
        self.assertTrue(all(name.startswith("receptor_sym") for name in result["created"]))


@unittest.skipUnless(pymol_runtime(), "set PYMOL_SKILL_TEST_PYTHON to the python of a pymol env")
class ReservedNameTest(unittest.TestCase):
    def test_every_sanitized_name_survives_create_unchanged(self) -> None:
        code = (
            "import pymol2\n"
            "from pymol_ops.common import sanitize_object_name\n"
            "names = [chr(x) for x in range(97, 123)] + ['model', 'target', 'lig', 'chain', 'first', '3ptb', '1abc']\n"
            "bad = []\n"
            "with pymol2.PyMOL() as pm:\n"
            "    cmd = pm.cmd\n"
            "    cmd.fab('ACDEFGHIK', 'src')\n"
            "    for name in names:\n"
            "        for obj in cmd.get_object_list('all'):\n"
            "            if obj != 'src': cmd.delete(obj)\n"
            "        safe = sanitize_object_name(name)\n"
            "        cmd.create(safe, 'src')\n"
            "        stored = [o for o in cmd.get_object_list('all') if o != 'src']\n"
            "        if not stored or stored[0] != safe: bad.append((name, safe, stored))\n"
            "print('BAD=' + repr(bad))\n"
        )
        done = subprocess.run([pymol_runtime(), "-c", code], capture_output=True, text=True, timeout=120,
                              env={**os.environ, "PYTHONPATH": str(SCRIPTS)})
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("BAD=[]", done.stdout)


if __name__ == "__main__":
    unittest.main()
