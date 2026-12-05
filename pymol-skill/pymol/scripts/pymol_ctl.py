#!/usr/bin/env python3

from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xmlrpc.client
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
STATE_FILE_ENV = "PYMOL_CTL_STATE_FILE"
DEFAULT_STATE_FILE = Path(".pymol-session") / "state.json"
import pymol_ops

SERVER_SCRIPT = SCRIPT_DIR / "pymol_server.py"
SERVER_LOG = "server.log"
PING_TIMEOUT = 10
SHUTDOWN_TIMEOUT = 15
DEFAULT_TIMEOUT = 300
DEFAULT_CONTACT_LIMIT = 200
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
TIMEOUT_ERRORS = (TimeoutError, socket.timeout)
PYMOL_BIN_HELP = "PyMOL executable, when it is neither on PATH nor in the environment given by --env."
ENV_HELP = "Conda environment that holds PyMOL (default: pymol)."
EPILOG = """\
examples:
  %(prog)s start
  %(prog)s load model.cif --name complex
  %(prog)s inspect complex
  %(prog)s style pocket complex --cavity
  %(prog)s render draft.png --draft
  %(prog)s stop

exit codes:
  0  success
  1  the session reported an error or could not be reached
  2  invalid usage
"""


class SessionError(ValueError):
    def __init__(self, message: str, traceback_text: str = "") -> None:
        super().__init__(message)
        self.traceback = traceback_text


def _session_path(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    configured = os.environ.get(STATE_FILE_ENV, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.cwd() / DEFAULT_STATE_FILE).resolve()


def _absolute(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def _candidate_env_roots(env_name: str = "pymol") -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    for var in ("CONDA_PREFIX",):
        val = os.environ.get(var, "").strip()
        if val:
            roots.append(Path(val))
    for var in ("MAMBA_ROOT_PREFIX", "CONDA_ROOT"):
        val = os.environ.get(var, "").strip()
        if val:
            roots.append(Path(val) / "envs" / env_name)
    for base in (
        home / "miniforge3",
        home / "mambaforge",
        home / "miniconda3",
        home / "anaconda3",
        home / "micromamba",
        Path("/opt/conda"),
    ):
        roots.append(base / "envs" / env_name)
    conda_envs_txt = home / ".conda" / "environments.txt"
    if conda_envs_txt.is_file():
        for line in conda_envs_txt.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line:
                p = Path(line)
                if p.name == env_name:
                    roots.insert(0, p)
                else:
                    roots.append(p)
    seen: set[Path] = set()
    unique: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


def _find_pymol_runtime(explicit_bin: str | None = None, env_name: str = "pymol") -> tuple[str | None, str | None]:
    def _pair_from_bin(pymol_path: Path) -> tuple[str, str | None]:
        py_candidate = pymol_path.parent / ("python.exe" if pymol_path.suffix.lower() == ".exe" else "python")
        if py_candidate.is_file() and os.access(py_candidate, os.X_OK):
            return str(pymol_path), str(py_candidate)
        return str(pymol_path), None

    if explicit_bin:
        cand = Path(explicit_bin).expanduser()
        if cand.is_file() and os.access(cand, os.X_OK):
            return _pair_from_bin(cand.resolve())
        resolved = shutil.which(explicit_bin)
        if resolved:
            return _pair_from_bin(Path(resolved).resolve())
        return None, None

    direct = shutil.which("pymol")
    if direct:
        return _pair_from_bin(Path(direct).resolve())

    for root in _candidate_env_roots(env_name):
        for rel in ("bin/pymol", "Scripts/pymol.exe"):
            cand = root / rel
            if cand.is_file() and os.access(cand, os.X_OK):
                return _pair_from_bin(cand.resolve())
    return None, None


def _find_manager(env_name: str = "pymol") -> str | None:
    names = ("mamba", "micromamba", "conda")
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for root in _candidate_env_roots(env_name):
        for name in names:
            for candidate in (root.parent / "bin" / name, root.parent / "condabin" / name):
                if candidate.is_file():
                    return str(candidate)
    return None


def _install_commands(manager: str) -> dict[str, str]:
    return {
        "create": f"{manager} create -n pymol -c conda-forge -c schrodinger pymol-open-source -y",
        "apbs": f"{manager} install -n pymol -c conda-forge apbs pdb2pqr -y",
        "verify": f"{manager} run -n pymol pymol -cq -d \"import pymol; print('PyMOL', pymol.cmd.get_version()[0])\"",
    }


def _probe_runtime(pymol_bin: str | None, python_bin: str | None) -> tuple[bool, str | None]:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    if python_bin:
        try:
            proc = subprocess.run(
                [python_bin, "-c", "import pymol2; pm = pymol2.PyMOL(); pm.start(); print('VER=' + pm.cmd.get_version()[0]); pm.stop()"],
                capture_output=True, text=True, timeout=25, env=env, check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    if line.startswith("VER="):
                        return True, line.split("=", 1)[1].strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    if pymol_bin:
        try:
            proc = subprocess.run(
                [pymol_bin, "-cq", "-d", "import pymol; print('VER=' + pymol.cmd.get_version()[0])"],
                capture_output=True, text=True, timeout=25, env=env, check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    if line.startswith("VER="):
                        return True, line.split("=", 1)[1].strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    return False, None


def _probe_xmlrpc(url: str, timeout: float = 3.0) -> list[Any] | None:
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(timeout)
    try:
        ver = xmlrpc.client.ServerProxy(url, allow_none=True).get_version()
        return list(ver) if isinstance(ver, (list, tuple)) else [str(ver)]
    except (OSError, xmlrpc.client.Fault, ValueError):
        return None
    finally:
        socket.setdefaulttimeout(previous)


def _loopback_ok() -> bool:
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with socket.create_connection(("127.0.0.1", listener.getsockname()[1]), timeout=3):
                return True
    except OSError:
        return False


def _read_state(session_file: Path) -> dict[str, Any]:
    if not session_file.is_file():
        raise ValueError(
            f"No active PyMOL session at {session_file}. Run 'start' for a headless session, "
            "or 'connect' for a PyMOL started with 'pymol -R'."
        )
    try:
        state = json.loads(session_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"The session state file {session_file} cannot be read ({exc}). Run 'start' to replace it.") from None
    if not isinstance(state, dict) or "url" not in state:
        raise ValueError(f"The session state file {session_file} is incomplete. Run 'start' to replace it.")
    return state


def _session_pid(session_file: Path) -> int | None:
    try:
        state = json.loads(session_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = state.get("pid") if isinstance(state, dict) else None
    return pid if isinstance(pid, int) else None


def _session_running(pid: int | None) -> bool:
    if pid is None or sys.platform == "win32":
        return False
    if sys.platform.startswith("linux"):
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
        return b"pymol_server.py" in cmdline
    try:
        done = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "pymol_server.py" in done.stdout


def _discard_stale(session_file: Path, reason: str) -> None:
    pid = _session_pid(session_file)
    if _session_running(pid):
        raise ValueError(f"{reason}\nThe session process {pid} is still running. Run 'stop', or end it with: kill {pid}")
    session_file.unlink(missing_ok=True)


def _wait_for_exit(pid: int | None, timeout: float = SHUTDOWN_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while _session_running(pid):
        if time.monotonic() > deadline:
            raise ValueError(f"The PyMOL session {pid} is still shutting down after {timeout:g} s. Run 'status' later.")
        time.sleep(0.05)


def _http_call(state: dict[str, Any], method: str, params: dict[str, Any], timeout: float = DEFAULT_TIMEOUT, log: Path | None = None) -> Any:
    data = json.dumps({"method": method, "params": params}, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        state["url"],
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {state['token']}",
        },
        method="POST",
    )
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))["result"]
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            error = json.loads(body)
        except ValueError:
            error = None
        if isinstance(error, dict) and "error" in error:
            raise SessionError(str(error["error"]), error.get("traceback", "")) from None
        raise SessionError(f"The PyMOL session returned HTTP {exc.code}: {body[:500]}") from None
    except urllib.error.URLError as exc:
        raise ValueError(
            f"Could not reach the PyMOL session at {state['url']} ({exc.reason}). Run 'start' to launch a new session."
        ) from None
    except TIMEOUT_ERRORS:
        raise ValueError(
            f"PyMOL did not finish '{method}' within {timeout:g} s and is still running it. "
            "Check with 'status', or pass a larger --timeout."
        ) from None
    except (http.client.HTTPException, ConnectionError) as exc:
        where = f" See {log}." if log else ""
        raise ValueError(
            f"The PyMOL session closed the connection during '{method}' ({type(exc).__name__}). "
            f"The PyMOL process crashed or was told to quit.{where}"
        ) from None


_XMLRPC_COMMANDS = {
    "cmd": lambda proxy, p: proxy.do(p["command"]),
    "load": lambda proxy, p: proxy.load(
        str(Path(p["path"]).expanduser().resolve()), p.get("name") or Path(p["path"]).stem
    ),
    "align": lambda proxy, p: getattr(proxy, p.get("method", "align"))(p["mobile"], p["target"]),
    "render": lambda proxy, p: proxy.png(
        str(Path(p["out"]).expanduser().resolve()),
        int(p.get("width") or 1800), int(p.get("height") or 1350), float(p.get("dpi") or 300), 1,
    ),
    "save": lambda proxy, p: proxy.save(
        str(Path(p["out"]).expanduser().resolve()), p.get("selection", "all")
    ),
}
_CAMERA_COMMANDS = {
    "orient": lambda proxy, p: proxy.orient(p.get("selection") or "all"),
    "zoom": lambda proxy, p: proxy.zoom(p.get("selection") or "all", float(p.get("buffer", 4.0))),
    "turn": lambda proxy, p: proxy.turn(p["axis"], float(p["angle"])),
    "move": lambda proxy, p: proxy.move(p["axis"], float(p["distance"])),
    "clip": lambda proxy, p: proxy.clip(p["mode"], float(p["distance"])),
}


def _view(proxy: xmlrpc.client.ServerProxy) -> list[float]:
    return [round(float(v), 6) for v in proxy.get_view()]


def _xmlrpc_call(state: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
    proxy = xmlrpc.client.ServerProxy(state["url"], allow_none=True)
    if method == "ping":
        return {"ok": True, "mode": "xmlrpc", "version": proxy.get_version()[0], "objects": proxy.get_object_list("all")}
    if method == "cmd":
        for statement in pymol_ops.check_command(params["command"]):
            pymol_ops.check_crashing(proxy.count_atoms, statement)
        _XMLRPC_COMMANDS["cmd"](proxy, params)
        return {"command": params["command"], "objects": proxy.get_object_list("all")}
    if method == "load":
        _XMLRPC_COMMANDS["load"](proxy, params)
        return {"object": params.get("name") or Path(params["path"]).stem, "objects": proxy.get_object_list("all")}
    if method == "align":
        return {"method": params.get("method", "align"), "result": _XMLRPC_COMMANDS["align"](proxy, params)}
    if method == "camera":
        action = params["action"]
        if action == "get":
            return {"view": _view(proxy)}
        if action == "set":
            proxy.set_view(params["view"])
        else:
            _CAMERA_COMMANDS[action](proxy, params)
        return {"action": action, "view": _view(proxy)}
    if method in ("render", "save"):
        _XMLRPC_COMMANDS[method](proxy, params)
        return {method: str(Path(params["out"]).expanduser().resolve())}
    raise ValueError(
        f"'{method}' needs a managed session. Run 'start' for a headless session with full analysis."
    )


def _rpc(session_file: Path, method: str, params: dict[str, Any], timeout: float = DEFAULT_TIMEOUT) -> Any:
    state = _read_state(session_file)
    if state.get("transport") == "xmlrpc":
        socket.setdefaulttimeout(timeout)
        return _xmlrpc_call(state, method, params)
    return _http_call(state, method, params, timeout=timeout, log=session_file.parent / SERVER_LOG)


def _session_report(session_file: Path, ping: dict[str, Any], reused: bool) -> None:
    print(json.dumps({"reused": reused, **ping, "session_file": str(session_file)}, ensure_ascii=False, indent=2))


def cmd_doctor(args: argparse.Namespace) -> int:
    session_file = _session_path(args.session)
    pymol_bin, python_bin = _find_pymol_runtime(args.pymol_bin, args.env)
    ok, version = _probe_runtime(pymol_bin, python_bin)
    manager = _find_manager(args.env)
    active_session: dict[str, Any] | None = None
    session_error: str | None = None
    if session_file.is_file():
        try:
            active_session = _rpc(session_file, "ping", {}, timeout=PING_TIMEOUT)
        except ValueError as exc:
            session_error = str(exc).splitlines()[0]
    loopback = _loopback_ok()
    hints: list[str] = []
    if not manager:
        hints.append("Neither mamba nor conda was found. Install Miniforge first.")
    if not loopback:
        hints.append("Python cannot connect to this machine's own loopback address. Allow local networking for the assistant's sandbox.")
    if session_error:
        hints.append(f"The session state file is stale or the session does not answer: {session_error}")
    report = {
        "pymol_found": bool(pymol_bin),
        "pymol_bin": pymol_bin,
        "pymol_python": python_bin,
        "runtime_ok": ok,
        "version": version,
        "manager": manager,
        "loopback": loopback,
        "active_session": active_session,
        "session_error": session_error,
        "rpc_server_9123": _probe_xmlrpc("http://127.0.0.1:9123/RPC2"),
        "install_commands": _install_commands(manager or "mamba"),
        "hints": hints,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def _end_child(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


def cmd_start(args: argparse.Namespace) -> int:
    session_file = _session_path(args.session)
    if session_file.is_file():
        try:
            _session_report(session_file, _rpc(session_file, "ping", {}, timeout=PING_TIMEOUT), reused=True)
            return 0
        except ValueError as exc:
            _discard_stale(session_file, f"A session state file exists but does not answer: {exc}")

    pymol_bin, python_bin = _find_pymol_runtime(args.pymol_bin, args.env)
    if not pymol_bin:
        manager = _find_manager(args.env)
        advice = (
            f"Install it with:\n  {_install_commands(manager)['create']}"
            if manager else "Install Miniforge first; it provides mamba and conda."
        )
        raise ValueError(f"PyMOL is not installed or not found.\n{advice}")
    if not python_bin:
        raise ValueError(f"Could not find Python alongside {pymol_bin}; pass --pymol-bin inside the pymol environment.")

    session_file.parent.mkdir(parents=True, exist_ok=True)
    log_path = session_file.parent / SERVER_LOG
    env = dict(os.environ)
    env[STATE_FILE_ENV] = str(session_file)
    env["PYMOL_CTL_TOKEN"] = secrets.token_hex(24)
    env["PYMOL_CTL_PORT"] = str(args.port)
    env["PYMOL_CTL_IDLE_TIMEOUT"] = str(args.idle_timeout)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    with log_path.open("wb") as log_fh:
        proc = subprocess.Popen(
            [python_bin, str(SERVER_SCRIPT)],
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )

    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            detail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-500:]
            raise ValueError(f"The PyMOL session exited immediately (code {proc.returncode}): {detail}")
        if session_file.is_file():
            try:
                ping = _rpc(session_file, "ping", {}, timeout=3)
            except ValueError:
                ping = None
            if ping:
                if ping.get("pid") == proc.pid:
                    _session_report(session_file, ping, reused=False)
                    return 0
                _end_child(proc)
                _session_report(session_file, ping, reused=True)
                return 0
        time.sleep(0.15)
    _end_child(proc)
    raise ValueError(f"Timed out waiting for the PyMOL session to start. See {log_path}.")


def cmd_connect(args: argparse.Namespace) -> int:
    session_file = _session_path(args.session)
    url = args.url.rstrip("/")
    if not url.endswith("/RPC2"):
        url = f"{url}/RPC2"
    ver = _probe_xmlrpc(url)
    if not ver:
        raise ValueError(f"No PyMOL XML-RPC server responding at {url}. Launch PyMOL with 'pymol -R' first.")
    session_file.parent.mkdir(parents=True, exist_ok=True)
    state = {"transport": "xmlrpc", "mode": "xmlrpc", "url": url, "pymol_version": ver[0]}
    session_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"connected": True, **state, "session_file": str(session_file)}, ensure_ascii=False, indent=2))
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    session_file = _session_path(args.session)
    if not session_file.is_file():
        print(json.dumps({"stopped": False, "reason": "no active session"}))
        return 0
    state = _read_state(session_file)
    if state.get("transport") == "xmlrpc":
        session_file.unlink()
        print(json.dumps({"detached": True}))
        return 0
    try:
        _http_call(state, "shutdown", {}, timeout=5, log=session_file.parent / SERVER_LOG)
    except ValueError as exc:
        _discard_stale(session_file, f"The session did not accept the shutdown request: {exc}")
        print(json.dumps({"stopped": True, "stale": True}))
        return 0
    _wait_for_exit(state.get("pid"))
    print(json.dumps({"stopped": True}))
    return 0


def _style_request(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    if args.style == "studio":
        return "studio", {"mode": args.studio_mode, "transparent": args.transparent}
    if args.style == "align":
        if not args.object or not args.target:
            raise ValueError("style align requires <mobile_object> --target <target_object>.")
        return "style", {
            "style": "align", "mobile": args.object, "target": args.target,
            "align_method": args.align_method, "palette": args.palette, "transparent": args.transparent,
        }
    if not args.object:
        raise ValueError(f"style {args.style} requires an object name.")
    return "style", {
        "style": args.style, "object": args.object, "palette": args.palette,
        "transparent": args.transparent, "surface": args.surface, "cavity": args.cavity,
        "ligand": args.ligand, "receptor": args.receptor, "binder": args.binder,
        "cutoff": args.cutoff, "labels": args.labels, "plddt_scale": args.plddt_scale,
        "color_by": args.color_by,
    }


def _camera_request(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    act = args.action
    a = args.args
    params: dict[str, Any] = {"action": act}
    if act == "set":
        raw = " ".join(a).replace(",", " ").split()
        params["view"] = [float(x) for x in raw]
    elif act in ("orient", "zoom"):
        params["selection"] = a[0] if a else "all"
        if act == "zoom" and len(a) >= 2:
            params["buffer"] = float(a[1])
    elif act == "turn":
        if len(a) != 2:
            raise ValueError("camera turn requires <x|y|z> <degrees>.")
        params["axis"], params["angle"] = a[0], float(a[1])
    elif act == "move":
        if len(a) != 2:
            raise ValueError("camera move requires <x|y|z> <distance>.")
        params["axis"], params["distance"] = a[0], float(a[1])
    elif act == "clip":
        if len(a) != 2:
            raise ValueError("camera clip requires <near|far|move|slab|atoms> <distance>.")
        params["mode"], params["distance"] = a[0], float(a[1])
    elif act == "scene":
        if not a:
            raise ValueError("camera scene requires <name> [store|recall|clear].")
        params["name"] = a[0]
        params["op"] = a[1] if len(a) >= 2 else "store"
    return "camera", params


_REQUESTS = {
    "status": lambda a: ("ping", {}),
    "load": lambda a: ("load", {
        "path": _absolute(a.path), "name": a.name, "member": a.member, "with_template": a.with_template,
    }),
    "inspect": lambda a: ("inspect", {"object": a.object}),
    "cmd": lambda a: ("cmd", {"command": a.command}),
    "py": lambda a: ("py", {"code": a.file.expanduser().read_text(encoding="utf-8") if a.file else a.code}),
    "align": lambda a: ("align", {
        "mobile": a.mobile, "target": a.target, "method": a.method, "selection": a.selection,
    }),
    "contacts": lambda a: ("contacts", {
        "sel1": a.sel1, "sel2": a.sel2, "cutoff": a.cutoff, "polar_only": not a.all_contacts,
        "show_name": a.show_name, "color": a.color, "limit": a.limit,
    }),
    "pocket": lambda a: ("pocket", {
        "ligand": a.ligand, "object": a.object, "cutoff": a.cutoff, "select_name": a.select_name,
    }),
    "interface": lambda a: ("interface", {"sel1": a.sel1, "sel2": a.sel2, "cutoff": a.cutoff}),
    "sasa": lambda a: ("sasa", {"selection": a.selection, "solvent": not a.molecular}),
    "style": _style_request,
    "camera": _camera_request,
    "render": lambda a: ("render", {
        "out": _absolute(a.out), "layout": a.layout, "width": a.width, "height": a.height,
        "dpi": a.dpi, "transparent": a.transparent, "draft": a.draft,
    }),
    "save": lambda a: ("save", {"out": _absolute(a.out), "selection": a.selection}),
    "history": lambda a: ("history", {}),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Operate a live local PyMOL session.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--session", type=Path, help="Session state file (default: .pymol-session/state.json).")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT,
                        help=f"Seconds to wait for one operation (default: {DEFAULT_TIMEOUT}).")
    sub = parser.add_subparsers(dest="op", required=True, metavar="<command>")

    doc = sub.add_parser("doctor", help="Check the PyMOL installation, the active session and the install commands.")
    doc.add_argument("--pymol-bin", help=PYMOL_BIN_HELP)
    doc.add_argument("--env", default="pymol", help=ENV_HELP)

    st = sub.add_parser("start", help="Start a persistent headless PyMOL session.")
    st.add_argument("--pymol-bin", help=PYMOL_BIN_HELP)
    st.add_argument("--env", default="pymol", help=ENV_HELP)
    st.add_argument("--port", type=int, default=0, help="Fixed loopback port (default: a free port).")
    st.add_argument("--idle-timeout", type=int, default=1800, help="Seconds of inactivity before the session exits (default: 1800).")

    conn = sub.add_parser("connect", help="Attach to a running PyMOL started with 'pymol -R' (add -K when headless).")
    conn.add_argument("--url", default="http://127.0.0.1:9123", help="URL of the XML-RPC server (default: http://127.0.0.1:9123).")

    sub.add_parser("stop", help="Stop the headless session, or detach from an attached one.")
    sub.add_parser("status", help="Report the session, its loaded objects and whether it is busy.")

    ld = sub.add_parser("load", help="Load a structure (.cif/.pdb/.sdf/.mol2/.pse/.zip/.vbio) into the session.")
    ld.add_argument("path", help="Structure file, result ZIP or .vbio workspace.")
    ld.add_argument("--name", help="Object name (default: the file stem).")
    ld.add_argument("--member", help="One structure file inside a ZIP or .vbio archive.")
    ld.add_argument("--with-template", action="store_true", help="Also load the receptor template of a .vbio workspace.")

    ins = sub.add_parser("inspect", help="Inspect loaded objects, chains, ligands, non-natural residues and B-factors.")
    ins.add_argument("object", nargs="?", help="One object (default: every object).")

    c = sub.add_parser("cmd", help="Run one PyMOL command in the session. Python belongs in 'py'.")
    c.add_argument("command", help="PyMOL command line. Separate lines run in order.")

    py = sub.add_parser("py", help="Run Python with cmd, util and stored in scope inside the session.")
    py_src = py.add_mutually_exclusive_group(required=True)
    py_src.add_argument("code", nargs="?", help="Python source. Assign to result to return a value.")
    py_src.add_argument("--file", type=Path, help="Python file to run.")

    al = sub.add_parser("align", help="Superpose the mobile object onto the target and report RMSD.")
    al.add_argument("mobile", help="Object that moves.")
    al.add_argument("target", help="Object that stays in place.")
    al.add_argument("--method", choices=("align", "super", "cealign"), default="align", help="Alignment method (default: align).")
    al.add_argument("--selection", default="polymer", help="Atoms of both objects that take part (default: polymer).")

    ct = sub.add_parser("contacts", help="List polar or heavy-atom contacts between two selections.")
    ct.add_argument("sel1", help="First selection.")
    ct.add_argument("sel2", help="Second selection.")
    ct.add_argument("--cutoff", type=float, default=3.5, help="Distance cutoff in Å (default: 3.5).")
    ct.add_argument("--all", dest="all_contacts", action="store_true", help="List every pair of heavy atoms, not only N or O on both sides.")
    ct.add_argument("--limit", type=int, default=DEFAULT_CONTACT_LIMIT,
                    help=f"Rows to return, nearest first (default: {DEFAULT_CONTACT_LIMIT}; 0 returns all).")
    ct.add_argument("--show", dest="show_name", help="Draw the contacts as dashes under this object name.")
    ct.add_argument("--color", default="0x36495E", help="Color of the dashes (default: 0x36495E).")

    pk = sub.add_parser("pocket", help="List chain residues within a cutoff of a ligand.")
    pk.add_argument("ligand", help="Ligand selection.")
    pk.add_argument("--object", help="Object that holds the pocket (default: every object).")
    pk.add_argument("--cutoff", type=float, default=4.5, help="Distance cutoff in Å (default: 4.5).")
    pk.add_argument("--select", dest="select_name", help="Keep the pocket residues as a selection under this name.")

    iface = sub.add_parser("interface", help="Report interface residues and buried surface area.")
    iface.add_argument("sel1", help="First side.")
    iface.add_argument("sel2", help="Second side.")
    iface.add_argument("--cutoff", type=float, default=4.5, help="Distance cutoff in Å (default: 4.5).")

    sa = sub.add_parser("sasa", help="Compute solvent-accessible or molecular surface area.")
    sa.add_argument("selection", help="Atoms to measure.")
    sa.add_argument("--molecular", action="store_true", help="Molecular surface instead of solvent-accessible area.")

    sty = sub.add_parser("style", help="Apply publication lighting and a representation to an object.")
    sty.add_argument("style", choices=("studio", "complex", "pocket", "plddt", "peptide", "align", "surface", "silhouette"),
                     help="Style to apply.")
    sty.add_argument("object", nargs="?", help="Object to style; the mobile object when style is align.")
    sty.add_argument("--target", help="Target object when style is align.")
    sty.add_argument("--align-method", choices=("align", "super", "cealign"), default="align", help="Alignment method (default: align).")
    sty.add_argument("--palette", choices=("nature", "cell", "science", "okabe-ito", "monochrome"), default="nature",
                     help="Color palette (default: nature).")
    sty.add_argument("--studio-mode", choices=("standard", "surface", "silhouette"), default="standard",
                     help="Lighting preset when style is studio (default: standard).")
    sty.add_argument("--transparent", action="store_true", help="Transparent background.")
    sty.add_argument("--surface", type=float, help="Show the surface at this transparency, 0 to 1.")
    sty.add_argument("--cavity", action="store_true", help="Show the pocket cavity surface (style pocket).")
    sty.add_argument("--ligand", help="Ligand residue name or selection (default: detected).")
    sty.add_argument("--receptor", help="Receptor chain IDs joined by + (style peptide).")
    sty.add_argument("--binder", help="Binder chain IDs joined by + (style peptide).")
    sty.add_argument("--cutoff", type=float, default=4.5, help="Distance cutoff in Å (default: 4.5).")
    sty.add_argument("--labels", action="store_true", help="Label pocket or interface residues.")
    sty.add_argument("--scale", dest="plddt_scale", choices=("auto", "0-1", "0-100"), default="auto",
                     help="Scale of the B-factor column when style is plddt (default: auto).")
    sty.add_argument("--color-by", choices=("chain", "yrb"), default="chain", help="Surface coloring (default: chain).")

    cam = sub.add_parser("camera", help="Adjust or query the camera.")
    cam.add_argument("action", choices=("get", "set", "orient", "zoom", "turn", "move", "clip", "scene"),
                     help="Camera action.")
    cam.add_argument("args", nargs="*", help="Arguments of the action: a selection, 18 view values, or axis and amount.")

    ren = sub.add_parser("render", help="Render the current view to PNG.")
    ren.add_argument("out", help="Output PNG file.")
    ren.add_argument("--layout", choices=("single", "one-half", "wide", "square", "tall", "hd"), default="hd",
                     help="Pixel size preset (default: hd).")
    ren.add_argument("--width", type=int, help="Width in pixels (default: from the layout).")
    ren.add_argument("--height", type=int, help="Height in pixels (default: from the layout).")
    ren.add_argument("--dpi", type=int, help="Resolution (default: from the layout).")
    ren.add_argument("--transparent", action="store_true", default=None, help="Transparent background.")
    ren.add_argument("--draft", action="store_true", help="960 px wide at 150 dpi, for a quick look.")

    sv = sub.add_parser("save", help="Save a .pse session or a structure file (.cif/.pdb/.sdf).")
    sv.add_argument("out", help="Output file; the extension selects the format.")
    sv.add_argument("--selection", default="all", help="Atoms to save (default: all).")

    sub.add_parser("history", help="Show the operations run in this session.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    session_file = _session_path(args.session)
    try:
        if args.op == "doctor":
            return cmd_doctor(args)
        if args.op == "start":
            return cmd_start(args)
        if args.op == "connect":
            return cmd_connect(args)
        if args.op == "stop":
            return cmd_stop(args)
        method, params = _REQUESTS[args.op](args)
        out = _rpc(session_file, method, params, timeout=PING_TIMEOUT if method == "ping" else args.timeout)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except SessionError as exc:
        print(f"pymol_ctl: {exc}", file=sys.stderr)
        if exc.traceback:
            print(exc.traceback.rstrip(), file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"pymol_ctl: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
