from __future__ import annotations

import inspect
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from pymol_support import parser_commands, sample_args
import pymol_ctl
import pymol_ops

SERVER_METHODS = {"ping", "history", "shutdown"}
SESSION_COMMANDS = {"doctor", "start", "stop", "connect"}
SAMPLES = {
    "status": ["status"], "history": ["history"], "load": ["load", "3ptb"], "save": ["save", "out.pdb"],
    "inspect": ["inspect"], "sequence": ["sequence"], "select": ["select", "pocket", "polymer"], "atoms": ["atoms", "polymer"],
    "object": ["object", "list"], "states": ["states", "split", "m"], "edit": ["edit", "add-hydrogens"],
    "show": ["show", "cartoon", "polymer"], "hide": ["hide", "sticks", "ligand"], "color": ["color", "marine", "polymer"],
    "spectrum": ["spectrum", "b", "polymer"], "label": ["label", "polymer"], "set": ["set", "stick_radius", "0.3", "ligand"],
    "get": ["get", "stick_radius"], "unset": ["unset", "stick_radius", "ligand"], "setting": ["setting", "ray_trace_mode"],
    "style complex": ["style", "complex", "m"], "style studio": ["style", "studio"],
    "style align": ["style", "align", "a", "--target", "b"], "measure": ["measure", "distance", "a", "b"],
    "plip": ["plip", "a", "b"], "contacts": ["contacts", "ligand", "pocket"], "pocket": ["pocket", "resn LIG"], "interface": ["interface", "a", "b"],
    "sasa": ["sasa", "polymer"], "align": ["align", "a", "b"], "electrostatics": ["electrostatics", "m"],
    "symmetry": ["symmetry", "m"], "map": ["map", "info", "density"], "camera": ["camera", "get"],
    "scene": ["scene", "list"], "render": ["render", "fig.png"], "movie": ["movie"], "cmd": ["cmd", "count_atoms"],
    "py": ["py", "result = 1"],
}


class SurfaceTests(unittest.TestCase):
    def test_every_command_reaches_the_server_and_every_operation_has_a_command(self) -> None:
        commands = parser_commands()
        self.assertEqual(len(commands), len(set(commands)))
        methods = {"status": "ping", "stop": "shutdown", "history": "history",
                   **{command: command for command in commands if command not in SESSION_COMMANDS | {"status", "stop", "history"}}}
        self.assertEqual(set(methods.values()), set(pymol_ops.OPERATIONS) | SERVER_METHODS)

    def test_every_command_sends_parameters_its_operation_accepts(self) -> None:
        for command, argv in SAMPLES.items():
            method, params = pymol_ctl.request(sample_args(argv))
            if method in SERVER_METHODS:
                continue
            accepted = set(pymol_ops.PARAMETERS[method])
            with self.subTest(command=command):
                self.assertTrue(set(params) <= accepted, f"{sorted(set(params) - accepted)} are not accepted by {method}")
                for name, parameter in inspect.signature(pymol_ops.OPERATIONS[method]).parameters.items():
                    if name != "cmd" and parameter.default is inspect.Parameter.empty:
                        self.assertIn(name, params)
                self.assertNotIn("timeout", params)
                self.assertNotIn("session", params)

    def test_unset_options_are_not_sent_and_paths_are_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "model.cif").write_text("", encoding="utf-8")
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(tmp)
            _, params = pymol_ctl.request(sample_args(["--session", "other.json", "--timeout", "5", "load", "model.cif", "--name", "m"]))
            self.assertEqual(params, {"path": str(Path(tmp) / "model.cif"), "name": "m"})
            _, params = pymol_ctl.request(sample_args(["movie", "--out-dir", "frames", "--encode", "turn.mp4"]))
            self.assertEqual((params["out_dir"], params["encode"]), (str(Path.cwd() / "frames"), str(Path.cwd() / "turn.mp4")))

    def test_the_server_binds_parameters_by_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown operation 'fly'"):
            pymol_ops.invoke("fly", None, {})
        with self.assertRaisesRegex(ValueError, "'load' takes no parameter 'file'"):
            pymol_ops.invoke("load", None, {"file": "x"})
        with self.assertRaisesRegex(ValueError, "Give a file path or a PDB entry ID"):
            pymol_ops.invoke("load", None, {"name": "m"})
        with self.assertRaisesRegex(ValueError, "'measure' needs the parameter 'kind'"):
            pymol_ops.invoke("measure", None, {})


class HelpTests(unittest.TestCase):
    def commands(self) -> list[str]:
        return parser_commands()

    def test_every_option_explains_itself(self) -> None:
        parser = pymol_ctl.build_parser()
        pending = [parser]
        while pending:
            for action in pending.pop()._actions:
                if action.dest != "op":
                    self.assertTrue(action.help, f"{action.dest} has no help text")
                elif action.choices:
                    pending.extend(action.choices.values())
                    for command, subparser in action.choices.items():
                        for subaction in subparser._actions:
                            if subaction.dest != "help":
                                self.assertTrue(subaction.help, f"{command} {subaction.dest} has no help text")

    def test_help_exits_with_zero_and_a_usage_error_with_two(self) -> None:
        for argv in ([], ["--help"], *([command, "--help"] for command in self.commands())):
            with self.subTest(argv=argv), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                sample_args(argv)
            self.assertEqual(caught.exception.code, 0 if "--help" in argv else 2, argv)

    def test_read_only_commands_are_marked(self) -> None:
        action = next(action for action in pymol_ctl.build_parser()._actions if action.dest == "op")
        shown = {choice.dest: choice.help for choice in action._choices_actions}
        self.assertEqual(shown["status"], "Report the session, its loaded objects and whether it is busy. (read-only)")
        for command in ("history", "inspect", "sequence", "atoms", "get", "setting", "contacts", "pocket", "interface", "sasa", "render", "movie"):
            with self.subTest(command=command):
                self.assertTrue(shown[command].endswith("(read-only)"), shown[command])
        for command in ("align", "style", "edit", "load"):
            with self.subTest(command=command):
                self.assertFalse(shown[command].endswith("(read-only)"), shown[command])

    def test_invalid_choices_are_usage_errors_before_any_session_is_used(self) -> None:
        for argv in (["show", "sticks2", "ligand"], ["spectrum", "nope"], ["edit", "mutate"], ["map", "fetch", "x"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                sample_args(argv)
            self.assertEqual(caught.exception.code, 2)


class RequestBuilderTests(unittest.TestCase):
    def test_load_sends_a_path_for_a_file_and_an_entry_id_otherwise(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "3PTB"
            existing.write_text("", encoding="utf-8")
            self.assertEqual(pymol_ctl._load_request(sample_args(["load", str(existing)]))["path"], str(existing))
            self.assertEqual(pymol_ctl._load_request(sample_args(["load", "3ptb"])), {"fetch": "3ptb"})
            self.assertEqual(pymol_ctl._load_request(sample_args(["load", "3PTB", "--type", "2fofc", "--name", "map"]))["type"], "2fofc")
            with self.assertRaisesRegex(ValueError, "File not found"):
                pymol_ctl._load_request(sample_args(["load", "missing-file.cif"]))

    def test_camera_arguments_become_typed_parameters(self) -> None:
        self.assertEqual(pymol_ctl._camera_request(sample_args(["camera", "zoom", "ligand", "3"])), {"action": "zoom", "selection": "ligand", "buffer": 3.0})
        self.assertEqual(pymol_ctl._camera_request(sample_args(["camera", "turn", "y", "30"])), {"action": "turn", "axis": "y", "angle": 30.0})
        self.assertEqual(pymol_ctl._camera_request(sample_args(["camera", "set", "1,0,0", "0,1,0"])), {"action": "set", "view": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0]})
        for argv in (["camera", "turn", "y"], ["camera", "move", "x", "far"], ["camera", "clip", "near"]):
            with self.subTest(argv=argv), self.assertRaisesRegex(ValueError, "Run 'camera --help'"):
                pymol_ctl._camera_request(sample_args(argv))

    def test_flags_are_translated_for_the_operations(self) -> None:
        self.assertEqual(pymol_ctl.request(sample_args(["contacts", "a", "b", "--all", "--limit", "5"]))[1],
                         {"sel1": "a", "sel2": "b", "polar_only": False, "limit": 5})
        self.assertEqual(pymol_ctl.request(sample_args(["contacts", "a", "b"]))[1], {"sel1": "a", "sel2": "b", "polar_only": True})
        self.assertEqual(pymol_ctl.request(sample_args(["sasa", "ligand", "--molecular", "--buried-by", "polymer"]))[1],
                         {"selection": "ligand", "solvent": False, "buried_by": "polymer"})
        self.assertEqual(pymol_ctl.request(sample_args(["spectrum", "--min", "1", "--max", "2"]))[1], {"minimum": 1.0, "maximum": 2.0})
        self.assertEqual(pymol_ctl.request(sample_args(["map", "color", "density", "--max", "5"]))[1],
                         {"action": "color", "args": ["density"], "maximum": 5.0})
        self.assertEqual(pymol_ctl.request(sample_args(["spectrum", "--no-byres"]))[1], {"byres": False})
        self.assertEqual(pymol_ctl.request(sample_args(["style", "confidence", "m", "--scale", "0-1", "--labels"]))[1],
                         {"style": "confidence", "object": "m", "scale": "0-1", "labels": True})


if __name__ == "__main__":
    unittest.main()
