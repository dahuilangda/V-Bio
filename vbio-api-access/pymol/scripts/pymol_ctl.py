#!/usr/bin/env python3

from __future__ import annotations

import argparse
import http.client
import json
import os
import secrets
import shlex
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
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from pymol_ops import commands
from pymol_ops.common import (
    FETCH_TYPES, HEADLESS_IDLE_TIMEOUT, IDLE_TIMEOUT_ENV, PORT_ENV, SCRIPTS_ENV, STATE_FILE_ENV, TOKEN_ENV, resolve_state_file,
)
from pymol_ops.interactions import COLORS, MODES, plip_executable
from pymol_ops.maps import MAP_ACTIONS
from pymol_ops.measuring import MEASUREMENTS
from pymol_ops.objects import EDIT_ACTIONS, OBJECT_ACTIONS
from pymol_ops.palettes import DEFAULT_PALETTE, PALETTES
from pymol_ops.rendering import LAYOUTS, RAY_MODES
from pymol_ops.series import DEFAULT_SERIES, SERIES
from pymol_ops.styling import COLORINGS, STYLES
from pymol_ops.viewing import REPRESENTATIONS, SPECTRUM_EXPRESSIONS

SERVER_SCRIPT = SCRIPT_DIR / "pymol_server.py"
WINDOW_SCRIPT = SCRIPT_DIR / "pymol_window.py"
SERVER_LOG = "server.log"
NO_DISPLAY = (
    "This machine has no desktop session, so a PyMOL window cannot open here. "
    "Run the assistant on the user's desktop."
)
PING_TIMEOUT = 10
SHUTDOWN_TIMEOUT = 15
DEFAULT_TIMEOUT = 300
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
TIMEOUT_ERRORS = (TimeoutError, socket.timeout)
PYMOL_BIN_HELP = "PyMOL executable, when it is neither on PATH nor in the environment given by --env."
ENV_HELP = "Conda environment that holds PyMOL (default: pymol)."
CONTROL_KEYS = ("op", "session", "timeout")
PATH_KEYS = ("path", "out", "out_dir", "encode")
READ_ONLY = " (read-only)"
EPILOG = """\
examples:
  %(prog)s start
  %(prog)s load model.cif --name complex
  %(prog)s inspect complex
  %(prog)s style pocket complex --cavity
  %(prog)s status

exit codes:
  0  success
  1  the session reported an error or could not be reached
  2  invalid usage
"""


class SessionUnreachable(ValueError):
    pass


class SessionError(ValueError):
    def __init__(self, message: str, traceback_text: str = "") -> None:
        super().__init__(message)
        self.traceback = traceback_text


def _absolute(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def _candidate_env_roots(env_name: str = "pymol") -> list[Path]:
    home = Path.home()
    roots: list[Path] = []
    for var in ("CONDA_PREFIX", "MAMBA_ROOT_PREFIX", "CONDA_ROOT"):
        value = os.environ.get(var, "").strip()
        if value:
            roots.append(Path(value) if var == "CONDA_PREFIX" else Path(value) / "envs" / env_name)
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
    return list(dict.fromkeys(roots))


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

    roots = _candidate_env_roots(env_name)
    if env_name == "pymol":
        roots.append(Path.home() / ".local" / "share" / "vbio" / "pymol")
    for root in roots:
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
        base = root.parent.parent if root.parent.name == "envs" else root
        path = os.pathsep.join(str(base / folder) for folder in ("bin", "condabin"))
        for name in names:
            found = shutil.which(name, path=path)
            if found:
                return found
    return None


def _install_commands(manager: str) -> dict[str, str]:
    manager = shlex.quote(manager)
    return {
        "create": f"{manager} create -n pymol -c conda-forge -c schrodinger pymol-open-source -y",
        "apbs": f"{manager} install -n pymol -c conda-forge apbs pdb2pqr -y",
        "verify": f"{manager} run -n pymol pymol -cq -d \"import pymol; print('PyMOL', pymol.cmd.get_version()[0])\"",
    }


def _runtime_version(command: list[str]) -> str | None:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=25, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in proc.stdout.splitlines() if proc.returncode == 0 else ():
        if line.startswith("VER="):
            return line.split("=", 1)[1].strip()
    return None


def _probe_runtime(pymol_bin: str | None, python_bin: str | None) -> tuple[bool, str | None]:
    probes = [[python_bin, "-c", "import pymol2; pm = pymol2.PyMOL(); pm.start(); print('VER=' + pm.cmd.get_version()[0]); pm.stop()"]] if python_bin else []
    if pymol_bin:
        probes.append([pymol_bin, "-cq", "-d", "import pymol; print('VER=' + pymol.cmd.get_version()[0])"])
    for command in probes:
        version = _runtime_version(command)
        if version:
            return True, version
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


def _has_desktop() -> bool:
    return not sys.platform.startswith("linux") or any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY"))


def _read_state(session_file: Path) -> dict[str, Any]:
    if not session_file.is_file():
        raise ValueError(
            f"No active PyMOL session at {session_file}. Run 'start' to open a PyMOL window, "
            "'start --headless' for a session without a window, or 'connect' for a PyMOL started with 'pymol -R'."
        )
    try:
        state = json.loads(session_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"The session state file {session_file} cannot be read ({exc}). Run 'start' to replace it.") from None
    if not isinstance(state, dict) or "url" not in state:
        raise ValueError(f"The session state file {session_file} is incomplete. Run 'start' to replace it.")
    return state


def _session_marker(state: dict[str, Any]) -> str:
    return WINDOW_SCRIPT.name if state.get("mode") == "window" else SERVER_SCRIPT.name


def _session_process(session_file: Path) -> tuple[int | None, str]:
    try:
        state = json.loads(session_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, SERVER_SCRIPT.name
    if not isinstance(state, dict):
        return None, SERVER_SCRIPT.name
    pid = state.get("pid")
    return (pid if isinstance(pid, int) else None), _session_marker(state)


def _session_running(pid: int | None, marker: str = SERVER_SCRIPT.name) -> bool:
    if pid is None or sys.platform == "win32":
        return False
    if sys.platform.startswith("linux"):
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
        return marker.encode() in cmdline
    try:
        done = subprocess.run(["ps", "-p", str(pid), "-o", "args="], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return marker in done.stdout


def _discard_stale(session_file: Path, reason: str) -> None:
    pid, marker = _session_process(session_file)
    if _session_running(pid, marker):
        raise ValueError(f"{reason}\nThe session process {pid} is still running. Run 'stop', or end it with: kill {pid}")
    session_file.unlink(missing_ok=True)


def _wait_for_exit(pid: int | None, marker: str = SERVER_SCRIPT.name, timeout: float = SHUTDOWN_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while _session_running(pid, marker):
        if time.monotonic() > deadline:
            raise ValueError(f"The PyMOL session {pid} is still shutting down after {timeout:g} s. Run 'status' later.")
        time.sleep(0.05)


def _closed_connection(method: str, exc: BaseException, log: Path | None) -> ValueError:
    where = f" See {log}." if log else ""
    return ValueError(
        f"The PyMOL session closed the connection during '{method}' ({type(exc).__name__}). "
        f"The PyMOL process crashed or was told to quit.{where}"
    )


def _http_call(state: dict[str, Any], method: str, params: dict[str, Any], timeout: float = DEFAULT_TIMEOUT,
               log: Path | None = None) -> Any:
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
        if isinstance(exc.reason, (http.client.HTTPException, BrokenPipeError, ConnectionResetError)):
            raise _closed_connection(method, exc.reason, log) from None
        raise SessionUnreachable(
            f"Could not reach the PyMOL session at {state['url']} ({exc.reason}). Run 'start' to launch a new session."
        ) from None
    except TIMEOUT_ERRORS:
        raise ValueError(
            f"PyMOL did not finish '{method}' within {timeout:g} s and is still running it. "
            "Check with 'status', or pass a larger --timeout."
        ) from None
    except (http.client.HTTPException, ConnectionError) as exc:
        raise _closed_connection(method, exc, log) from None


_XMLRPC_COMMANDS = {
    "cmd": lambda proxy, p: proxy.do(p["command"]),
    "load": lambda proxy, p: proxy.load(str(Path(p["path"]).expanduser().resolve()), p.get("name") or Path(p["path"]).stem),
    "align": lambda proxy, p: getattr(proxy, p.get("method", "align"))(p["mobile"], p["target"]),
    "render": lambda proxy, p: proxy.png(
        str(Path(p["out"]).expanduser().resolve()),
        int(p.get("width") or 1800), int(p.get("height") or 1350), float(p.get("dpi") or 300), 1,
    ),
    "save": lambda proxy, p: proxy.save(
        str(Path(p["out"]).expanduser().resolve()), p.get("selection", "all")
    ),
}
_XMLRPC_CAMERA = {
    "orient": lambda proxy, p: proxy.orient(p.get("selection") or "all"),
    "zoom": lambda proxy, p: proxy.zoom(p.get("selection") or "all", float(p.get("buffer", 4.0))),
    "turn": lambda proxy, p: proxy.turn(p["axis"], float(p["angle"])),
    "move": lambda proxy, p: proxy.move(p["axis"], float(p["distance"])),
    "clip": lambda proxy, p: proxy.clip(p["mode"], float(p["distance"])),
}


def _xmlrpc_call(state: dict[str, Any], method: str, params: dict[str, Any]) -> Any:
    proxy = xmlrpc.client.ServerProxy(state["url"], allow_none=True)
    if method == "ping":
        return {"ok": True, "mode": "xmlrpc", "version": proxy.get_version()[0], "objects": proxy.get_object_list("all")}
    if method == "cmd":
        for statement in commands.check_command(params["command"]):
            commands.check_crashing(proxy.count_atoms, statement)
        _XMLRPC_COMMANDS["cmd"](proxy, params)
        return {"command": params["command"], "objects": proxy.get_object_list("all")}
    if method == "load":
        if params.get("fetch"):
            raise ValueError("'load <PDB ID>' needs a managed session. Run 'start'.")
        _XMLRPC_COMMANDS["load"](proxy, params)
        return {"object": params.get("name") or Path(params["path"]).stem, "objects": proxy.get_object_list("all")}
    if method == "align":
        return {"method": params.get("method", "align"), "result": _XMLRPC_COMMANDS["align"](proxy, params)}
    if method == "camera":
        action = params["action"]
        if action == "get":
            return {"view": [round(float(v), 6) for v in proxy.get_view()]}
        if action == "set":
            proxy.set_view(params["view"])
        elif action in _XMLRPC_CAMERA:
            _XMLRPC_CAMERA[action](proxy, params)
        else:
            raise ValueError(f"camera {action} needs a managed session. Run 'start'.")
        return {"action": action, "view": [round(float(v), 6) for v in proxy.get_view()]}
    if method in ("render", "save"):
        _XMLRPC_COMMANDS[method](proxy, params)
        return {method: str(Path(params["out"]).expanduser().resolve())}
    raise ValueError(
        f"'{method}' needs a managed session. Run 'start' for the full command set."
    )


def _rpc(session_file: Path, method: str, params: dict[str, Any], timeout: float = DEFAULT_TIMEOUT) -> Any:
    state = _read_state(session_file)
    if state.get("transport") == "xmlrpc":
        socket.setdefaulttimeout(timeout)
        return _xmlrpc_call(state, method, params)
    try:
        return _http_call(state, method, params, timeout=timeout, log=session_file.parent / SERVER_LOG)
    except SessionUnreachable:
        if _session_running(state.get("pid"), _session_marker(state)):
            raise
        session_file.unlink(missing_ok=True)
        raise ValueError(f"No active PyMOL session at {session_file}: the PyMOL process ended. Run 'start'.") from None


def _session_report(session_file: Path, ping: dict[str, Any], reused: bool) -> None:
    print(json.dumps({"reused": reused, **ping, "session_file": str(session_file)}, ensure_ascii=False, indent=2))


def cmd_doctor(args: argparse.Namespace) -> int:
    session_file = resolve_state_file(args.session)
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
    desktop = _has_desktop()
    hints: list[str] = []
    if not ok and not manager and not pymol_bin:
        hints.append("Neither mamba nor conda was found. Install Miniforge first.")
    if not ok and pymol_bin:
        hints.append(f"PyMOL failed to start. Check {pymol_bin} or pass --pymol-bin.")
    if not loopback:
        hints.append("Python cannot connect to this machine's own loopback address. Allow local networking for the assistant's sandbox.")
    if not desktop:
        hints.append("No desktop session on this machine: 'start' needs one, 'start --headless' runs without a window.")
    if session_error:
        hints.append(f"The session state file is stale or the session does not answer: {session_error}")
    report = {
        "pymol_found": bool(pymol_bin),
        "pymol_bin": pymol_bin,
        "pymol_python": python_bin,
        "plip_bin": plip_executable(),
        "runtime_ok": ok,
        "version": version,
        "manager": manager,
        "loopback": loopback,
        "desktop": desktop,
        "ffmpeg": shutil.which("ffmpeg"),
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


def _idle_timeout(args: argparse.Namespace) -> int:
    if args.idle_timeout is not None:
        return args.idle_timeout
    return HEADLESS_IDLE_TIMEOUT if args.headless else 0


def _check_mode(ping: dict[str, Any], headless: bool) -> None:
    expected = "headless" if headless else "window"
    mode = ping.get("mode")
    if mode != expected:
        raise ValueError(
            f"The current session is {mode}, expected {expected}. "
            f"Use --session .pymol-session/{expected}.json start with the same options for a separate session."
        )


def cmd_start(args: argparse.Namespace) -> int:
    session_file = resolve_state_file(args.session)
    if session_file.is_file():
        try:
            ping = _rpc(session_file, "ping", {}, timeout=PING_TIMEOUT)
        except ValueError as exc:
            _discard_stale(session_file, f"A session state file exists but does not answer: {exc}")
        else:
            _check_mode(ping, args.headless)
            _session_report(session_file, ping, reused=True)
            return 0

    if not args.headless and not _has_desktop():
        raise ValueError(NO_DISPLAY)
    pymol_bin, python_bin = _find_pymol_runtime(args.pymol_bin, args.env)
    if not pymol_bin:
        manager = _find_manager(args.env)
        advice = (
            f"Install it with:\n  {_install_commands(manager)['create']}"
            if manager else "Install Miniforge first; it provides mamba and conda."
        )
        raise ValueError(f"PyMOL is not installed or not found.\n{advice}")
    if args.headless and not python_bin:
        raise ValueError(f"Could not find Python alongside {pymol_bin}; pass --pymol-bin inside the pymol environment.")
    command = [python_bin, str(SERVER_SCRIPT)] if args.headless else [pymol_bin, "-r", str(WINDOW_SCRIPT)]

    session_file.parent.mkdir(parents=True, exist_ok=True)
    log_path = session_file.parent / SERVER_LOG
    env = dict(os.environ)
    env[STATE_FILE_ENV] = str(session_file)
    env[TOKEN_ENV] = secrets.token_hex(24)
    env[PORT_ENV] = str(args.port)
    env[IDLE_TIMEOUT_ENV] = str(_idle_timeout(args))
    env[SCRIPTS_ENV] = str(SCRIPT_DIR)
    if args.headless:
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    else:
        env.pop("QT_QPA_PLATFORM", None)
    with log_path.open("wb") as log_fh:
        proc = subprocess.Popen(command, stdout=log_fh, stderr=subprocess.STDOUT, env=env, start_new_session=True)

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
                _check_mode(ping, args.headless)
                _session_report(session_file, ping, reused=True)
                return 0
        time.sleep(0.15)
    _end_child(proc)
    raise ValueError(f"Timed out waiting for the PyMOL session to start. See {log_path}.")


def cmd_connect(args: argparse.Namespace) -> int:
    session_file = resolve_state_file(args.session)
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
    session_file = resolve_state_file(args.session)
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
    _wait_for_exit(state.get("pid"), _session_marker(state))
    session_file.unlink(missing_ok=True)
    print(json.dumps({"stopped": True}))
    return 0


def _given(args: argparse.Namespace) -> dict[str, Any]:
    return {key: value for key, value in vars(args).items() if key not in CONTROL_KEYS and value is not None}


def _load_request(args: argparse.Namespace) -> dict[str, Any]:
    params = _given(args)
    source = str(args.path).strip()
    if Path(source).expanduser().exists():
        params["path"] = _absolute(source)
    elif source.isalnum() and len(source) == 4:
        params.pop("path")
        params["fetch"] = source
    else:
        raise ValueError(f"File not found: {Path(source).expanduser().resolve()}. A PDB entry ID has four characters, for example 3PTB.")
    return params


def _py_request(args: argparse.Namespace) -> dict[str, Any]:
    return {"code": args.file.expanduser().read_text(encoding="utf-8") if args.file else args.code}


def _camera_request(args: argparse.Namespace) -> dict[str, Any]:
    action = args.action
    given = args.args
    params: dict[str, Any] = {"action": action}
    try:
        if action == "set":
            params["view"] = [float(value) for value in " ".join(given).replace(",", " ").split()]
        elif action == "face":
            if not given:
                raise ValueError("camera face takes <selection> [<context>].")
            params["selection"], params["context"] = given[0], given[1] if len(given) > 1 else None
        elif action in ("orient", "zoom", "center"):
            params["selection"] = given[0] if given else "all"
            if action == "zoom" and len(given) >= 2:
                params["buffer"] = float(given[1])
        elif action == "turn":
            params["axis"], params["angle"] = given[0], float(given[1])
        elif action == "move":
            params["axis"], params["distance"] = given[0], float(given[1])
        elif action == "clip":
            params["mode"], params["distance"] = given[0], float(given[1])
    except (IndexError, ValueError):
        usage = {"set": "camera set <18 view values>", "turn": "camera turn <x|y|z> <degrees>", "move": "camera move <x|y|z> <angstrom>",
                 "clip": "camera clip <near|far|move|slab|atoms> <distance>"}
        raise ValueError(f"{usage.get(action, 'camera ' + action)} takes different arguments. Run 'camera --help'.") from None
    return params


def _negated(source: str, target: str) -> Any:
    def build(args: argparse.Namespace) -> dict[str, Any]:
        params = _given(args)
        params.pop(source, None)
        params[target] = not getattr(args, source)
        return params
    return build


_BUILDERS = {
    "load": _load_request,
    "py": _py_request,
    "camera": _camera_request,
    "contacts": _negated("all_contacts", "polar_only"),
    "sasa": _negated("molecular", "solvent"),
}
METHOD_NAMES = {"status": "ping"}


def request(args: argparse.Namespace) -> tuple[str, dict[str, Any]]:
    builder = _BUILDERS.get(args.op)
    params = builder(args) if builder else _given(args)
    for key in PATH_KEYS:
        if key in params:
            params[key] = _absolute(params[key])
    return METHOD_NAMES.get(args.op, args.op), params


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Operate PyMOL in a window on this machine, with optional headless batch mode.",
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

    st = sub.add_parser("start", help="Start a PyMOL window the user can watch and the assistant operates. It stays up until stopped.")
    st.add_argument("--pymol-bin", help=PYMOL_BIN_HELP)
    st.add_argument("--env", default="pymol", help=ENV_HELP)
    st.add_argument("--port", type=int, default=0, help="Fixed loopback port (default: a free port).")
    st.add_argument("--headless", action="store_true", help="Run an explicit batch session without a window.")
    st.add_argument("--idle-timeout", type=int,
                    help=f"Seconds of inactivity before an idle session exits (default: never with a window, {HEADLESS_IDLE_TIMEOUT} with --headless).")

    conn = sub.add_parser("connect", help="Attach to a running PyMOL started with 'pymol -R' (add -K when headless).")
    conn.add_argument("--url", default="http://127.0.0.1:9123", help="URL of the XML-RPC server (default: http://127.0.0.1:9123).")

    sub.add_parser("stop", help="Close the PyMOL window, stop a headless session, or detach from an attached one.")
    sub.add_parser("status", help="Report the session, its loaded objects and whether it is busy." + READ_ONLY)
    sub.add_parser("history", help="Show the operations run in this session." + READ_ONLY)

    ld = sub.add_parser("load", help="Load a structure, a result ZIP, a map, a saved session, or a PDB entry.")
    ld.add_argument("path", help="File path, or a PDB entry ID such as 3PTB.")
    ld.add_argument("--name", help="Object name (default: the file stem or the entry ID).")
    ld.add_argument("--member", help="One structure file inside a ZIP or .vbio archive.")
    ld.add_argument("--with-template", action="store_true", default=None, help="Also load the receptor template of a .vbio workspace.")
    ld.add_argument("--type", choices=FETCH_TYPES, help="What to fetch for a PDB entry (default: cif). 2fofc and fofc load maps.")
    ld.add_argument("--assembly", type=int, help="Biological assembly number of a mmCIF entry.")
    ld.add_argument("--state", type=int, help="Load only this model of a multi-model file.")
    ld.add_argument("--split-states", action="store_true", default=None, help="Load every model of a multi-model file as its own object.")

    sv = sub.add_parser("save", help="Save a .pse session, a structure file (.cif/.pdb/.sdf/.mol2/.pqr/.fasta) or 3D geometry (.wrl/.obj/.pov).")
    sv.add_argument("out", help="Output file; the extension selects the format.")
    sv.add_argument("--selection", help="Atoms to save (default: all).")
    sv.add_argument("--state", help="A state number, or all for every state (default: the current state).")

    ins = sub.add_parser("inspect", help="Inspect loaded objects, chains, ligands, non-natural residues, states and B-factors." + READ_ONLY)
    ins.add_argument("object", nargs="?", help="One object (default: every object).")

    seq = sub.add_parser("sequence", help="Report the sequence of each chain in FASTA form." + READ_ONLY)
    seq.add_argument("selection", nargs="?", help="Atoms to read (default: all).")

    sel = sub.add_parser("select", help="Name a selection, report one, list them, or delete one. A new selection reports its atoms.")
    sel.add_argument("name", nargs="?", help="Selection name.")
    sel.add_argument("expression", nargs="?", help="Selection expression. Without it the selection is reported.")
    sel.add_argument("--delete", action="store_true", default=None, help="Delete the named selection.")

    at = sub.add_parser("atoms", help="List the atoms of a selection with residue, element, B-factor and coordinates." + READ_ONLY)
    at.add_argument("selection", help="Atoms to list.")
    at.add_argument("--limit", type=int, help="Rows to return (default: 200; 0 returns all).")
    at.add_argument("--offset", type=int, help="Rows to skip first (default: 0).")

    obj = sub.add_parser("object", help="Manage objects: list, create, extract, copy, rename, delete or split them.")
    obj.add_argument("action", choices=OBJECT_ACTIONS,
                     help="list: every object and selection; create <new> <selection>: copy atoms into a new object; "
                          "extract <new> <selection>: move atoms into a new object; copy <new> <source>; rename <object> <new name>; "
                          "delete <name>...; split <object>: one object per chain, source kept.")
    obj.add_argument("args", nargs="*", help="Arguments of the action.")

    sta = sub.add_parser("states", help="Split the states of one object into separate objects, or join objects into one multi-state object.")
    sta.add_argument("action", choices=("split", "join"), help="split <object>: one object per state, source kept; join <new> <objects...>.")
    sta.add_argument("args", nargs="*", help="Arguments of the action.")

    ed = sub.add_parser("edit", help="Change atoms in place: hydrogens, waters, chain IDs, residue numbers, secondary structure.")
    ed.add_argument("action", choices=EDIT_ACTIONS,
                    help="add-hydrogens [selection]; remove-hydrogens [selection]; remove-waters [selection]; remove <selection>; "
                         "rename-chain <selection> <chain ID>; renumber <selection> <first number> [step]; recompute-ss [selection].")
    ed.add_argument("args", nargs="*", help="Arguments of the action.")

    sh = sub.add_parser("show", help="Show a representation for a selection.")
    sh.add_argument("representation", choices=REPRESENTATIONS, help="Representation to show.")
    sh.add_argument("selection", nargs="?", help="Atoms to show (default: all).")
    sh.add_argument("--only", action="store_true", default=None, help="Turn every other representation off for the selection first.")

    hd = sub.add_parser("hide", help="Hide a representation for a selection.")
    hd.add_argument("representation", nargs="?", choices=REPRESENTATIONS,
                    help="Representation to hide (default: everything).")
    hd.add_argument("selection", nargs="?", help="Atoms to hide (default: all).")

    co = sub.add_parser("color", help="Color a selection with one color, or by chain, secondary structure or element.")
    co.add_argument("color", help="A PyMOL color name, 0xRRGGBB, or by-chain, by-ss, by-element, by-role.")
    co.add_argument("selection", nargs="?", help="Atoms to color (default: all).")
    co.add_argument("--carbon", help="Carbon color for by-element.")
    co.add_argument("--palette", choices=PALETTES,
                    help=f"Palette for by-role, by-chain, by-ss and by-element (default: {DEFAULT_PALETTE}).")

    sp = sub.add_parser("spectrum", help="Color a selection by a gradient of B-factor, occupancy or chain position.")
    sp.add_argument("expression", nargs="?", choices=SPECTRUM_EXPRESSIONS, help="Property to map (default: b).")
    sp.add_argument("selection", nargs="?", help="Atoms to color (default: all).")
    sp.add_argument("--palette", help="Gradient or quoted colors (default 'gray90 marine').")
    sp.add_argument("--min", dest="minimum", type=float, help="Fixed lower end of the range.")
    sp.add_argument("--max", dest="maximum", type=float, help="Fixed upper end of the range.")
    sp.add_argument("--no-byres", dest="byres", action="store_false", default=None, help="Color each atom by its own value.")
    sp.add_argument("--putty", action="store_true", default=None, help="Also draw a cartoon whose thickness follows the value.")

    la = sub.add_parser("label", help="Label residues or atoms.")
    la.add_argument("selection", help="Selection to label. Residue labels use a separate object by default.")
    la.add_argument("--text", help='Python expression for the text, for example \'"%%s%%s" %% (resn, resi)\' or name.')
    la.add_argument("--size", type=float, help="Label size in points; negative values are angstrom.")
    la.add_argument("--color", help="Label color.")
    la.add_argument("--outline", help="Outline color, usually white.")
    la.add_argument("--position", type=float, nargs=3, metavar=("X", "Y", "Z"), help="Label offset in angstrom.")
    la.add_argument("--every-atom", action="store_true", default=None, help="Label every atom instead of one atom per residue.")
    la.add_argument("--clear", action="store_true", default=None, help="Remove the labels of the selection.")

    se = sub.add_parser("set", help="Set a PyMOL setting, globally or for one selection.")
    se.add_argument("name", help="Setting name. Look it up with 'setting'.")
    se.add_argument("value", help="Value.")
    se.add_argument("selection", nargs="?", help="Atoms the setting applies to (default: global).")

    ge = sub.add_parser("get", help="Read a PyMOL setting." + READ_ONLY)
    ge.add_argument("name", help="Setting name.")
    ge.add_argument("selection", nargs="?", help="Atoms the setting is read for (default: global).")

    un = sub.add_parser("unset", help="Remove a setting from a selection, or its global value.")
    un.add_argument("name", help="Setting name.")
    un.add_argument("selection", nargs="?", help="Atoms the setting is removed for (default: global).")

    de = sub.add_parser("setting", help="Describe a setting from the PyMOL reference, or list a family by prefix." + READ_ONLY)
    de.add_argument("name", nargs="?", help="Setting name.")
    de.add_argument("--prefix", help="List the settings whose name starts with this text.")
    de.add_argument("--limit", type=int, help="Rows to return (default: 200).")

    sty = sub.add_parser("style", help="Apply a figure series and a representation to an object.")
    sty.add_argument("style", choices=STYLES,
                     help="studio applies the series look only; align takes the mobile object and --target.")
    sty.add_argument("object", nargs="?", help="Object to style; the mobile object when style is align.")
    sty.add_argument("--target", help="Target object when style is align.")
    sty.add_argument("--align-method", choices=("align", "super", "cealign"), help="Alignment method (default: align).")
    sty.add_argument("--keep-view", action="store_true", default=None, help="Preserve the current camera and clipping planes.")
    sty.add_argument("--series", choices=SERIES, help=f"Figure series (default: {DEFAULT_SERIES}).")
    sty.add_argument("--palette", choices=PALETTES, help="Palette; the series palette by default.")
    sty.add_argument("--transparent", action="store_true", default=None, help="Transparent background.")
    sty.add_argument("--surface", type=float,
                    help="Surface transparency from 0 to 1: of the cavity with pocket --cavity, the receptor with interface, "
                         "and the surface of complex and surface.")
    sty.add_argument("--cavity", action="store_true", default=None,
                    help="Cut the receptor surface open in front of the ligand, instead of the cartoon (style pocket).")
    sty.add_argument("--side-chains", action="store_true", default=None,
                     help="Show the side chains of the binder at the interface (style interface).")
    sty.add_argument("--hotspot", action="store_true", default=None,
                    help="Color the receptor surface within 4 Å of the binder in the hotspot color (style interface).")
    sty.add_argument("--ligand", help="Ligand residue name or selection (default: detected).")
    sty.add_argument("--receptor", help="Receptor chain IDs joined by + (style interface).")
    sty.add_argument("--binder", help="Binder chain IDs joined by + (style interface).")
    sty.add_argument("--cutoff", type=float, help="Distance cutoff in Å (default: 4.5).")
    sty.add_argument("--contacts", action="store_true", default=None, help="Draw N/O pairs within 3.5 Å in pocket or interface views.")
    sty.add_argument("--labels", action="store_true", default=None,
                    help="Label the residues around the ligand or at the binder interface, most contacts first.")
    sty.add_argument("--label-limit", type=int, help="Residues to label, most contacts first (default: 4).")
    sty.add_argument("--scale", choices=("auto", "0-1", "0-100"),
                     help="Scale of the B-factor column when style is confidence (default: auto).")
    sty.add_argument("--color-by", choices=COLORINGS, help="Surface coloring (default: chain).")

    me = sub.add_parser("measure", help="Measure a distance, angle or dihedral, or a center, extent or overlap." + READ_ONLY)
    me.add_argument("kind", choices=MEASUREMENTS,
                    help="distance <atom> <atom>; angle <atom> <atom> <atom>; dihedral with four atoms; center <selection>; "
                         "extent <selection>; overlap <selection> <selection>.")
    me.add_argument("args", nargs="+", help="Single atoms, or selections for center, extent and overlap.")
    me.add_argument("--name", help="Also draw the measurement in the session under this name.")

    ct = sub.add_parser("contacts", help="List polar or heavy-atom contacts between two selections." + READ_ONLY)
    ct.add_argument("sel1", help="First selection.")
    ct.add_argument("sel2", help="Second selection.")
    ct.add_argument("--cutoff", type=float, help="Distance cutoff in Å (default: 3.5).")
    ct.add_argument("--all", dest="all_contacts", action="store_true", default=None,
                    help="List every pair of heavy atoms, not only N or O on both sides.")
    ct.add_argument("--limit", type=int, help="Rows to return, nearest first (default: 200; 0 returns all).")
    ct.add_argument("--show", dest="show_name", help="Draw the contacts as dashes under this object name.")
    ct.add_argument("--color", help="Color of the dashes (default: the color of the series).")

    ip = sub.add_parser("plip", help="Classify interactions locally with PLIP. Draw only with --show.")
    ip.add_argument("receptor", help="Receptor selection in the complex.")
    ip.add_argument("ligand", help="Ligand selection, including any peptide linkers.")
    ip.add_argument("--mode", choices=MODES, help="Ligand type. Auto detects peptide chains.")
    ip.add_argument("--show", dest="show_name", help="Draw the reported contacts in a separate object.")
    ip.add_argument("--types", choices=tuple(COLORS), nargs="+", help="Limit results and dashes to these interaction types.")
    ip.add_argument("--nohydro", action="store_true", default=None, help="Keep existing hydrogens without adding any.")

    pk = sub.add_parser("pocket", help="List chain residues within a cutoff of a ligand." + READ_ONLY)
    pk.add_argument("ligand", help="Ligand selection.")
    pk.add_argument("--object", help="Object that holds the pocket (default: every object).")
    pk.add_argument("--cutoff", type=float, help="Distance cutoff in Å (default: 4.5).")
    pk.add_argument("--select", dest="select_name", help="Keep the pocket residues as a selection under this name.")

    iface = sub.add_parser("interface", help="Report interface residues and buried surface area." + READ_ONLY)
    iface.add_argument("sel1", help="First side.")
    iface.add_argument("sel2", help="Second side.")
    iface.add_argument("--cutoff", type=float, help="Distance cutoff in Å (default: 4.5).")
    iface.add_argument("--per-residue", action="store_true", default=None, help="Also rank the residues of each side by buried area.")
    iface.add_argument("--limit", type=int, help="Residues to rank (default: 30).")

    sa = sub.add_parser("sasa", help="Compute solvent-accessible or molecular surface area." + READ_ONLY)
    sa.add_argument("selection", help="Atoms to measure.")
    sa.add_argument("--molecular", action="store_true", default=None, help="Molecular surface instead of solvent-accessible area.")
    sa.add_argument("--per-residue", action="store_true", default=None, help="Also report the relative exposure of every residue, most buried first.")
    sa.add_argument("--buried-by", metavar="SELECTION", help="Also report how much of the area is buried by these neighbouring atoms.")
    sa.add_argument("--limit", type=int, help="Residues to return (default: 200).")

    al = sub.add_parser("align", help="Superpose the mobile object onto the target and report RMSD.")
    al.add_argument("mobile", help="Object that moves.")
    al.add_argument("target", help="Object that stays in place.")
    al.add_argument("--method", choices=("align", "super", "cealign"),
                    help="align above 30 percent sequence identity, super below it, cealign for remote homologs (default: align).")
    al.add_argument("--selection", help="Atoms of both objects that take part (default: polymer).")
    al.add_argument("--rmsd-only", action="store_true", default=None, help="Measure the RMSD without moving anything." + READ_ONLY)
    al.add_argument("--per-residue", action="store_true", default=None, help="After the fit, rank residues by deviation.")
    al.add_argument("--b-factor", action="store_true", default=None, help="Store the per-residue deviation in the B-factor of the mobile object.")
    al.add_argument("--limit", type=int, help="Residues to rank (default: 30).")

    el = sub.add_parser("electrostatics", help="Show the vacuum electrostatic surface of an object on a charged copy of it.")
    el.add_argument("object", help="Protein object.")
    el.add_argument("--range", type=float, help="Range of the color ramp in kT/e, positive and negative (default: 3).")

    sy = sub.add_parser("symmetry", help="Create the crystal symmetry mates of an object.")
    sy.add_argument("object", help="Object with crystal symmetry.")
    sy.add_argument("--cutoff", type=float, help="Create mates with atoms within this distance in Å (default: 5).")
    sy.add_argument("--around", help="Only mates near these atoms.")
    sy.add_argument("--cell", action="store_true", default=None, help="Also draw the unit cell.")

    mp = sub.add_parser("map", help="Work with density or potential maps: mesh, surface, level, color, info, delete.")
    mp.add_argument("action", choices=MAP_ACTIONS,
                    help="mesh <map> <selection>; surface <map> <selection>; level <object> <level>; color <map> [selection]; "
                         "info <map>; delete <name>...")
    mp.add_argument("args", nargs="*", help="Arguments of the action.")
    mp.add_argument("--name", help="Name of the new mesh, surface or ramp.")
    mp.add_argument("--level", type=float, help="Contour level (default: 1).")
    mp.add_argument("--buffer", type=float, help="Å around the selection to draw (default: 5).")
    mp.add_argument("--carve", type=float, help="Å around the selection to keep (default: 1.6).")
    mp.add_argument("--min", dest="minimum", type=float, help="Lower end of a color ramp (default: -3).")
    mp.add_argument("--max", dest="maximum", type=float, help="Upper end of a color ramp (default: 3).")

    cam = sub.add_parser("camera", help="Adjust or query the camera.")
    cam.add_argument("action", choices=("get", "set", "orient", "zoom", "center", "turn", "move", "clip", "face", "reset"),
                     help="Camera action. face <selection> [<context>] turns the scene to see the selection from outside the context. "
                          "get and reset are read-only in effect.")
    cam.add_argument("args", nargs="*", help="A selection, 18 view values, axis and amount, or clip mode and distance.")

    scn = sub.add_parser("scene", help="Store, recall and list scenes. A scene keeps the view, the representations and the colors.")
    scn.add_argument("action", choices=("store", "recall", "clear", "rename", "list"), help="What to do with the scene.")
    scn.add_argument("name", nargs="?", help="Scene name.")
    scn.add_argument("--new-name", help="New name for rename.")
    scn.add_argument("--message", help="Text shown with the scene.")

    ren = sub.add_parser("render", help="Render the current view to PNG." + READ_ONLY)
    ren.add_argument("out", help="Output PNG file.")
    ren.add_argument("--layout", choices=LAYOUTS, help="Pixel size preset (default: hd).")
    ren.add_argument("--width", type=int, help="Width in pixels (default: from the layout).")
    ren.add_argument("--height", type=int, help="Height in pixels (default: from the layout).")
    ren.add_argument("--dpi", type=int, help="Resolution (default: from the layout).")
    ren.add_argument("--transparent", action="store_true", default=None, help="Transparent background.")
    ren.add_argument("--draft", action="store_true", default=None, help="960 px wide at 150 dpi, for a quick look.")
    ren.add_argument("--mode", choices=RAY_MODES, help="plain, outline, mono for black outlines on white, or cartoon.")
    ren.add_argument("--shadows", dest="shadows", action="store_true", default=None, help="Draw shadows.")
    ren.add_argument("--no-shadows", dest="shadows", action="store_false", default=None, help="Draw no shadows.")
    ren.add_argument("--views", type=int, help="Render this many views turned about the vertical axis.")
    ren.add_argument("--state", type=int, help="Render this state, then return to the current one.")

    mv = sub.add_parser("movie", help="Render the frames of a spinning or rocking turntable." + READ_ONLY)
    mv.add_argument("--motion", choices=("spin", "rock"), help="A full turn, or a rocking swing (default: spin).")
    mv.add_argument("--frames", type=int, help="Frames to render (default: 60).")
    mv.add_argument("--degrees", type=float, help="Degrees of the turn, or of the swing for rock (default: 360).")
    mv.add_argument("--out-dir", default="frames", help="Directory for the frames (default: frames).")
    mv.add_argument("--width", type=int, help="Width in pixels (default: 960, or 1920 without --draft).")
    mv.add_argument("--height", type=int, help="Height in pixels.")
    mv.add_argument("--full", dest="draft", action="store_false", default=None, help="Render at full size and 300 dpi.")
    mv.add_argument("--fps", type=int, help="Frames per second of the video (default: 30).")
    mv.add_argument("--encode", help="MP4 file to encode with ffmpeg after the frames are rendered.")

    c = sub.add_parser("cmd", help="Run one or more PyMOL commands in the session. Python belongs in 'py'.")
    c.add_argument("command", help="PyMOL command line. Statements separated by ; or a new line run in order.")

    py = sub.add_parser("py", help="Run Python with cmd, util and stored in scope inside the session.")
    py_src = py.add_mutually_exclusive_group(required=True)
    py_src.add_argument("code", nargs="?", help="Python source. Assign to result to return a value.")
    py_src.add_argument("--file", type=Path, help="Python file to run.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    session_file = resolve_state_file(args.session)
    try:
        if args.op == "doctor":
            return cmd_doctor(args)
        if args.op == "start":
            return cmd_start(args)
        if args.op == "connect":
            return cmd_connect(args)
        if args.op == "stop":
            return cmd_stop(args)
        method, params = request(args)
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
