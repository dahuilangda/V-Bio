#!/usr/bin/env python3

from __future__ import annotations

import hmac
import json
import os
import secrets
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pymol_ops


class SessionRuntime:
    def __init__(self, cmd: Any, *, mode: str, state_file: Path, token: str, idle_timeout: int) -> None:
        self.cmd = cmd
        self.mode = mode
        self.state_file = state_file
        self.token = token
        self.idle_timeout = idle_timeout
        self.lock = threading.Lock()
        self.last_active = time.monotonic()
        self.history: list[dict[str, Any]] = []
        self.extract_root = state_file.parent / "files"
        self.stop_event = threading.Event()

    def dispatch(self, method: str, params: dict[str, Any]) -> Any:
        self.last_active = time.monotonic()
        with self.lock:
            if method == "ping":
                return {
                    "ok": True,
                    "mode": self.mode,
                    "pid": os.getpid(),
                    "version": self.cmd.get_version()[0],
                    "objects": list(self.cmd.get_object_list("all")),
                }
            if method == "history":
                return {"history": list(self.history)}
            if method == "shutdown":
                self.stop_event.set()
                return {"stopping": True}

            result = self._execute(method, params)
            self.history.append({"method": method, "params": params})
            return result

    def _execute(self, method: str, params: dict[str, Any]) -> Any:
        c = self.cmd
        if method == "load":
            return pymol_ops.load_input(
                c,
                params["path"],
                name=params.get("name"),
                member=params.get("member"),
                with_template=bool(params.get("with_template", False)),
                extract_root=self.extract_root,
            )
        if method == "inspect":
            return pymol_ops.inspect_session(c, obj=params.get("object"))
        if method == "cmd":
            return pymol_ops.run_command(c, params["command"])
        if method == "py":
            return pymol_ops.run_python(c, params["code"])
        if method == "align":
            return pymol_ops.align_structures(
                c,
                params["mobile"],
                params["target"],
                method=params.get("method", "align"),
                selection=params.get("selection", "polymer"),
            )
        if method == "contacts":
            return pymol_ops.find_contacts(
                c,
                params["sel1"],
                params["sel2"],
                cutoff=float(params.get("cutoff", 3.5)),
                polar_only=bool(params.get("polar_only", True)),
                show_name=params.get("show_name"),
                color=params.get("color", "0x36495E"),
            )
        if method == "pocket":
            return pymol_ops.analyze_pocket(
                c,
                params["ligand"],
                obj=params.get("object"),
                cutoff=float(params.get("cutoff", 4.5)),
                select_name=params.get("select_name"),
            )
        if method == "interface":
            return pymol_ops.analyze_interface(
                c,
                params["sel1"],
                params["sel2"],
                cutoff=float(params.get("cutoff", 4.5)),
            )
        if method == "sasa":
            return pymol_ops.compute_sasa(c, params["selection"], solvent=bool(params.get("solvent", True)))
        if method == "studio":
            return pymol_ops.apply_studio(
                c,
                mode=params.get("mode", "standard"),
                transparent=bool(params.get("transparent", False)),
            )
        if method == "style":
            style_name = params["style"]
            if style_name == "align":
                return pymol_ops.style_alignment(
                    c,
                    params["mobile"],
                    params["target"],
                    method=params.get("align_method", "align"),
                    palette=params.get("palette", "nature"),
                    transparent=bool(params.get("transparent", False)),
                )
            return pymol_ops.apply_style(
                c,
                style_name,
                params["object"],
                palette=params.get("palette", "nature"),
                transparent=bool(params.get("transparent", False)),
                surface=params.get("surface"),
                cavity=bool(params.get("cavity", False)),
                ligand=params.get("ligand"),
                receptor=params.get("receptor"),
                binder=params.get("binder"),
                cutoff=float(params.get("cutoff", 4.5)),
                labels=bool(params.get("labels", False)),
                plddt_scale=params.get("plddt_scale", "auto"),
                color_by=params.get("color_by", "chain"),
            )
        if method == "camera":
            action = params["action"]
            rest = {k: v for k, v in params.items() if k != "action"}
            return pymol_ops.camera_action(c, action, **rest)
        if method == "render":
            return pymol_ops.render_image(
                c,
                params["out"],
                layout=params.get("layout", "hd"),
                width=params.get("width"),
                height=params.get("height"),
                dpi=params.get("dpi"),
                transparent=params.get("transparent"),
                draft=bool(params.get("draft", False)),
            )
        if method == "save":
            return pymol_ops.save_output(c, params["out"], selection=params.get("selection", "all"))
        raise ValueError(f"Unknown RPC method: {method}")


def _make_handler(runtime: SessionRuntime):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/rpc":
                self._send(404, {"error": "Not found"})
                return
            auth = self.headers.get("Authorization", "")
            expected = f"Bearer {runtime.token}"
            if not hmac.compare_digest(auth, expected):
                self._send(401, {"error": "Unauthorized"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                method = str(payload.get("method") or "")
                params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
            except (ValueError, UnicodeDecodeError) as exc:
                self._send(400, {"error": f"Invalid JSON request: {exc}"})
                return
            try:
                result = runtime.dispatch(method, params)
            except Exception as exc:
                self._send(400, {"error": str(exc), "type": type(exc).__name__})
                return
            self._send(200, {"result": result})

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


def start_bridge_server(
    cmd: Any,
    *,
    mode: str,
    state_file: Path,
    port: int = 0,
    token: str | None = None,
    idle_timeout: int = 1800,
    background: bool = False,
) -> tuple[ThreadingHTTPServer, SessionRuntime]:
    tok = token or secrets.token_hex(24)
    runtime = SessionRuntime(cmd, mode=mode, state_file=state_file, token=tok, idle_timeout=idle_timeout)
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(runtime))
    bound_port = server.server_address[1]
    _write_state(
        state_file,
        {
            "transport": "http",
            "mode": mode,
            "pid": os.getpid(),
            "url": f"http://127.0.0.1:{bound_port}/rpc",
            "token": tok,
            "pymol_version": cmd.get_version()[0],
        },
    )

    def _watchdog() -> None:
        while not runtime.stop_event.wait(1.0):
            if idle_timeout > 0 and (time.monotonic() - runtime.last_active) > idle_timeout:
                runtime.stop_event.set()
        server.shutdown()
        state_file.unlink(missing_ok=True)

    threading.Thread(target=_watchdog, daemon=True).start()
    if background:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, runtime


def _session_settings() -> tuple[Path, int, str | None, int]:
    return (
        pymol_ops.resolve_state_file(),
        int(os.environ.get("PYMOL_CTL_PORT", "0")),
        os.environ.get("PYMOL_CTL_TOKEN") or None,
        int(os.environ.get("PYMOL_CTL_IDLE_TIMEOUT", "1800")),
    )


def run_headless() -> None:
    import pymol2

    state_file, port, token, idle_timeout = _session_settings()
    with pymol2.PyMOL() as pm:
        server, runtime = start_bridge_server(
            pm.cmd, mode="headless", state_file=state_file, port=port, token=token,
            idle_timeout=idle_timeout, background=True,
        )

        def _handle_sig(_signum: int, _frame: Any) -> None:
            runtime.stop_event.set()

        signal.signal(signal.SIGTERM, _handle_sig)
        signal.signal(signal.SIGINT, _handle_sig)
        try:
            runtime.stop_event.wait()
        finally:
            server.shutdown()
            server.server_close()
            state_file.unlink(missing_ok=True)


if __name__ == "__main__":
    run_headless()
