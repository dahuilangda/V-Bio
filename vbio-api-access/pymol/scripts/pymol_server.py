#!/usr/bin/env python3

from __future__ import annotations

import hmac
import json
import os
import queue
import secrets
import signal
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pymol_ops
from pymol_ops.common import object_names, resolve_state_file

EXPECTED_ERRORS = (ValueError, RuntimeError, OSError)
MAIN_THREAD_OPERATIONS = frozenset({"load"})


class SessionRuntime:
    def __init__(self, cmd: Any, *, mode: str, state_file: Path, token: str, idle_timeout: int) -> None:
        self.cmd = cmd
        self.mode = mode
        self.state_file = state_file
        self.token = token
        self.idle_timeout = idle_timeout
        self.version = cmd.get_version()[0]
        self.lock = threading.Lock()
        self.main_thread_id = threading.get_ident()
        self.main_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.busy = False
        self.last_active = time.monotonic()
        self.objects: list[str] = []
        self.history: list[dict[str, Any]] = []
        self.extract_root = state_file.parent / "files"

    def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        self.last_active = time.monotonic()
        if method == "ping":
            return {
                "ok": True,
                "mode": self.mode,
                "pid": os.getpid(),
                "version": self.version,
                "busy": self.busy,
                "objects": list(self.objects),
            }
        if method == "history":
            return {"history": list(self.history)}
        if method == "shutdown":
            return {"stopping": True}

        with self.lock:
            self.busy = True
            try:
                if method in MAIN_THREAD_OPERATIONS:
                    result = self.call_on_main(pymol_ops.invoke, method, self.cmd, params)
                else:
                    result = pymol_ops.invoke(method, self.cmd, params)
                self.objects = object_names(self.cmd)
                self.history.append({"method": method, "params": params})
                return result
            finally:
                self.busy = False
                self.last_active = time.monotonic()

    def call_on_main(self, function: Any, *args: Any, **kwargs: Any) -> Any:
        if threading.get_ident() == self.main_thread_id:
            return function(*args, **kwargs)
        outcome: queue.Queue = queue.Queue(maxsize=1)
        self.main_queue.put((function, args, kwargs, outcome))
        ok, value = outcome.get()
        if not ok:
            raise value
        return value

    def pump(self) -> None:
        self.main_thread_id = threading.get_ident()
        try:
            while not self.stop_event.is_set():
                try:
                    function, args, kwargs, outcome = self.main_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    outcome.put((True, function(*args, **kwargs)))
                except BaseException as exc:
                    outcome.put((False, exc))
        finally:
            self.stop_event.set()


def _error_body(exc: BaseException) -> dict[str, Any]:
    body = {"error": str(exc).strip() or type(exc).__name__, "type": type(exc).__name__}
    if not isinstance(exc, EXPECTED_ERRORS) and not type(exc).__module__.startswith("pymol"):
        body["traceback"] = traceback.format_exc()
    return body


def _make_handler(runtime: SessionRuntime):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/rpc":
                self._send(404, {"error": "Not found"})
                return
            auth = self.headers.get("Authorization", "").encode("utf-8")
            if not hmac.compare_digest(auth, f"Bearer {runtime.token}".encode("utf-8")):
                self._send(401, {"error": "Unauthorized"})
                return
            try:
                method, params = self._read_request()
            except ValueError as exc:
                self._send(400, {"error": f"Invalid request: {exc}"})
                return
            try:
                result = runtime.dispatch(method, params)
            except Exception as exc:
                self._send(400, _error_body(exc))
                return
            try:
                self._send(200, {"result": result})
            finally:
                if method == "shutdown":
                    runtime.stop_event.set()

        def _read_request(self) -> tuple[str, dict[str, Any]]:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("the body must be a JSON object.")
            params = payload.get("params")
            if params is not None and not isinstance(params, dict):
                raise ValueError("'params' must be a JSON object.")
            return str(payload.get("method") or ""), params or {}

        def _send(self, status: int, body: dict[str, Any]) -> None:
            data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args: Any) -> None:
            return

    return Handler


def _write_state(state_file: Path, payload: dict[str, Any]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_file.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, state_file)


def _release_state(state_file: Path) -> None:
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(state, dict) and state.get("pid") == os.getpid():
        state_file.unlink(missing_ok=True)


def _watchdog(runtime: SessionRuntime) -> None:
    while not runtime.stop_event.wait(1.0):
        idle = time.monotonic() - runtime.last_active
        if runtime.idle_timeout > 0 and not runtime.busy and idle > runtime.idle_timeout:
            runtime.stop_event.set()


def start_bridge_server(
    cmd: Any,
    *,
    mode: str,
    state_file: Path,
    port: int = 0,
    token: str | None = None,
    idle_timeout: int = 1800,
) -> tuple[ThreadingHTTPServer, SessionRuntime]:
    tok = token or secrets.token_hex(24)
    runtime = SessionRuntime(cmd, mode=mode, state_file=state_file, token=tok, idle_timeout=idle_timeout)
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(runtime))
    _write_state(
        state_file,
        {
            "transport": "http",
            "mode": mode,
            "pid": os.getpid(),
            "url": f"http://127.0.0.1:{server.server_address[1]}/rpc",
            "token": tok,
            "pymol_version": runtime.version,
        },
    )
    threading.Thread(target=_watchdog, args=(runtime,), daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, runtime


def _session_settings() -> tuple[Path, int, str | None, int]:
    return (
        resolve_state_file(),
        int(os.environ.get("PYMOL_CTL_PORT", "0")),
        os.environ.get("PYMOL_CTL_TOKEN") or None,
        int(os.environ.get("PYMOL_CTL_IDLE_TIMEOUT", "1800")),
    )


def serve(server: ThreadingHTTPServer, runtime: SessionRuntime) -> None:
    try:
        runtime.pump()
    finally:
        server.shutdown()
        server.server_close()
        _release_state(runtime.state_file)


def run_headless() -> None:
    import pymol2

    state_file, port, token, idle_timeout = _session_settings()
    with pymol2.PyMOL() as pm:
        server, runtime = start_bridge_server(
            pm.cmd, mode="headless", state_file=state_file, port=port, token=token,
            idle_timeout=idle_timeout,
        )

        def _handle_sig(_signum: int, _frame: Any) -> None:
            runtime.stop_event.set()

        signal.signal(signal.SIGTERM, _handle_sig)
        signal.signal(signal.SIGINT, _handle_sig)
        serve(server, runtime)


if __name__ == "__main__":
    run_headless()
