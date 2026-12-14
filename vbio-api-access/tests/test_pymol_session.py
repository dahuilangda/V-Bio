from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from pymol_support import Bridge, BridgeCase, FakeCmd
import pymol_ctl
import pymol_server

CmdException = type("CmdException", (Exception,), {"__module__": "pymol"})
QuietException = type("QuietException", (Exception,), {"__module__": "pymol.parsing"})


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
                self.types["pred"] = "object:molecule"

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

    def test_loading_runs_on_the_main_thread_and_every_other_operation_in_place(self) -> None:
        class Recording(FakeCmd):
            def load(self, path, name=None, **kwargs):
                self.calls.append(("load", (path, name), {"thread": threading.get_ident()}))

            def do(self, command, echo=0):
                self.calls.append(("do", (command,), {"thread": threading.get_ident()}))
                self.types["pred"] = "object:molecule"

        cmd = Recording()
        bridge = Bridge(cmd, self.state_file)
        self.addCleanup(bridge.stop)
        bridge.call("load", {"path": str(self.work / "saved.pse")})
        bridge.call("cmd", {"command": "count_atoms pred"})
        threads = {name: extra["thread"] for name, _, extra in cmd.calls if "thread" in extra}
        self.assertEqual(threads["load"], bridge.main_thread[0])
        self.assertNotEqual(threads["do"], bridge.main_thread[0])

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
    def test_missing_parameters_and_malformed_requests_are_refused(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaisesRegex(pymol_ctl.SessionError, "Give a file path or a PDB entry ID"):
            bridge.call("load", {"name": "pred"})
        with self.assertRaisesRegex(pymol_ctl.SessionError, "'load' takes no parameter 'file'"):
            bridge.call("load", {"file": "model.cif"})
        self.assertEqual(bridge.post_raw(b"[1, 2]"), (400, {"error": "Invalid request: the body must be a JSON object."}))
        self.assertEqual(bridge.post_raw(b'{"method": "ping", "params": 3}'), (400, {"error": "Invalid request: 'params' must be a JSON object."}))

    def test_only_the_token_holder_is_heard(self) -> None:
        bridge = Bridge(FakeCmd(), self.state_file)
        self.addCleanup(bridge.stop)
        self.assertEqual(bridge.post_raw(b"{}", authorization="Bearer t\u00f6lken")[0], 401)
        self.assertEqual(bridge.post_raw(b"{}", authorization="Bearer wrong")[0], 401)
        self.assertEqual(bridge.post_raw(b'{"method": "ping"}')[0], 200)

    def test_pymol_errors_are_reported_without_a_traceback_and_defects_with_one(self) -> None:
        class Broken(FakeCmd):
            def do(self, command, echo=0):
                raise TypeError("bad argument")

            def inspect(self, obj=None):
                raise CmdException(' Error: Invalid selection name "lig".')

            def get_setting_tuple(self, name, selection=""):
                raise QuietException("Error: unknown Setting: 'nosuch_setting'.")

        bridge = Bridge(Broken(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaises(pymol_ctl.SessionError) as caught:
            bridge.call("cmd", {"command": "x"})
        self.assertIn("TypeError: bad argument", caught.exception.traceback)
        for method, params, text in (("get", {"name": "nosuch_setting"}, "unknown Setting"), ("cmd", {"command": "python 1+1"}, "Use 'py' for Python")):
            with self.subTest(method=method), self.assertRaisesRegex(pymol_ctl.SessionError, text) as caught:
                bridge.call(method, params)
            self.assertEqual(caught.exception.traceback, "")

    def test_an_unexpected_error_prints_the_traceback_for_the_agent(self) -> None:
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

    def test_stop_removes_the_file_of_a_session_that_died_and_detaches_from_an_attached_one(self) -> None:
        self.write_state(pid=999_999_999)
        self.assertEqual(self.stop(), (0, json.dumps({"stopped": True, "stale": True}) + "\n"))
        self.assertFalse(self.state_file.exists())
        self.state_file.write_text(json.dumps({"transport": "xmlrpc", "url": "http://127.0.0.1:9123/RPC2"}), encoding="utf-8")
        self.assertEqual(self.stop(), (0, json.dumps({"detached": True}) + "\n"))
        self.assertFalse(self.state_file.exists())

    def test_stop_refuses_while_the_session_process_is_alive(self) -> None:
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

    def test_unreadable_state_files_are_named(self) -> None:
        self.state_file.write_text("{not json", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cannot be read"):
            pymol_ctl._read_state(self.state_file)
        self.state_file.write_text(json.dumps({"transport": "http", "token": "x"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "is incomplete"):
            pymol_ctl._read_state(self.state_file)
        with self.assertRaisesRegex(ValueError, "No active PyMOL session"):
            pymol_ctl._read_state(self.work / "missing.json")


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
                self.types["late"] = "object:molecule"

        bridge = Bridge(Slow(), self.state_file)
        self.addCleanup(bridge.stop)
        with self.assertRaisesRegex(ValueError, r"did not finish 'cmd' within 0\.3 s.*--timeout"):
            bridge.call("cmd", {"command": "wait"}, timeout=0.3)
        time.sleep(2.0)
        self.assertEqual(bridge.call("ping")["objects"], ["late"])

    def test_a_dropped_connection_names_the_log(self) -> None:
        for close_before in (False, True):
            listener = socket.socket()
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)

            def drop() -> None:
                conn, _ = listener.accept()
                if close_before:
                    conn.close()
                    return
                conn.recv(65536)
                conn.close()

            threading.Thread(target=drop, daemon=True).start()
            state = {"url": f"http://127.0.0.1:{listener.getsockname()[1]}/rpc", "token": "x"}
            with self.subTest(close_before=close_before), self.assertRaisesRegex(ValueError, "closed the connection during 'load'.*server\\.log"):
                pymol_ctl._http_call(state, "load", {}, log=self.work / "server.log")
            listener.close()
        with self.assertRaisesRegex(ValueError, "Could not reach the PyMOL session"):
            pymol_ctl._http_call(state, "ping", {}, timeout=3)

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
            with self.assertRaisesRegex(ValueError, "needs a managed session"):
                pymol_ctl._xmlrpc_call(state, "load", {"fetch": "3PTB"})
            with self.assertRaisesRegex(ValueError, "needs a managed session"):
                pymol_ctl._xmlrpc_call(state, "label", {"selection": "t"})
            self.assertEqual(pymol_ctl._xmlrpc_call(state, "cmd", {"command": "count_atoms t"}), {"command": "count_atoms t", "objects": ["t"]})
        self.assertEqual(proxy.done, ["count_atoms t"])


if __name__ == "__main__":
    unittest.main()
