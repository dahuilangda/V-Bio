from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from pymol_ops import commands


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


if __name__ == "__main__":
    unittest.main()
