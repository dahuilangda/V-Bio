from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SKILL_DIR = Path(__file__).resolve().parents[1] / "pymol"
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

import pymol_ctl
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

LIGAND_ATOMS = [
    ("B", "LIG", "1", "N", "N", (0.0, 0.0, 0.0)),
    ("B", "LIG", "1", "C", "C", (1.5, 0.0, 0.0)),
    ("B", "LIG", "1", "O", "O", (3.0, 0.0, 0.0)),
]
POCKET_ATOMS = [
    ("A", "ALA", "10", "N", "N", (2.8, 0.0, 0.0)),
    ("A", "ALA", "10", "CA", "C", (2.9, 1.0, 0.0)),
    ("A", "ALA", "10", "O", "O", (4.4, 0.0, 0.0)),
]
LIG_POCKET_PAIRS = [(("obj", 1), ("obj", 4)), (("obj", 1), ("obj", 5)), (("obj", 2), ("obj", 4)), (("obj", 2), ("obj", 5)),
                    (("obj", 3), ("obj", 6)), (("obj", 3), ("obj", 5)), (("obj", 4), ("obj", 4))]


def atom(**fields: Any) -> SimpleNamespace:
    base = dict(index=1, id=1, chain="A", resn="ALA", resi="1", ins_code="", name="CA", symbol="C", b=20.0, q=1.0,
                coord=(0.0, 0.0, 0.0), ss="", vdw=1.7, alt="", model="obj")
    base.update(fields)
    return SimpleNamespace(**base)


def side_atoms(side: str, first_index: int) -> list[SimpleNamespace]:
    source = LIGAND_ATOMS if side == "lig" else POCKET_ATOMS
    return [atom(index=index, chain=chain, resn=resn, resi=resi, name=name, symbol=elem, coord=coord)
            for index, (chain, resn, resi, name, elem, coord) in enumerate(source, start=first_index)]


class FakeCmd:
    def __init__(self, *, objects: tuple = (), selections: tuple = (), atoms: dict | None = None, counts: dict | None = None,
                 returns: dict | None = None) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []
        self.types: dict[str, str] = {**{name: "object:molecule" for name in objects}, **{name: "selection" for name in selections}}
        self.atoms = atoms or {}
        self.counts = defaultdict(lambda: 1, counts or {})
        self.returns = returns or {}

    def named(self, name: str) -> list[tuple]:
        return [args for called, args, _ in self.calls if called == name]

    def kwargs(self, name: str) -> list[dict]:
        return [kwargs for called, _, kwargs in self.calls if called == name]

    def _atoms(self, selection: str) -> list[SimpleNamespace]:
        key = selection.strip()
        if key in self.atoms:
            return self.atoms[key]
        scoped = re.fullmatch(r"\((\w+)\) and \((.*)\)", key)
        if scoped:
            return [entry for entry in self._atoms(scoped.group(2)) if entry.model == scoped.group(1)]
        inner = key[1:-1] if key.startswith("(") and key.endswith(")") else key
        return self.atoms.get(inner, [])

    def _objects_in(self, selection: str) -> list[str]:
        found = self._atoms(selection)
        return sorted({entry.model for entry in found}) if found else (["obj"] if self.counts[selection.strip("()")] else [])

    def __getattr__(self, name: str):
        def call(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            if name in self.returns:
                value = self.returns[name]
                return value(self, *args, **kwargs) if callable(value) else value
            if name == "get_unused_name":
                return args[0]
            if name == "get_names":
                kind = args[0]
                return [entry for entry, kind_of in self.types.items()
                        if kind == "public" or (kind == "objects" and kind_of != "selection")]
            if name == "get_type":
                return self.types.get(args[0], "selection")
            if name == "get_object_list":
                return self._objects_in(str(args[0]))
            if name == "get_model":
                match = re.fullmatch(r"\((\w+)\) and \((.*)\)", str(args[0]))
                if match:
                    return SimpleNamespace(atom=[entry for entry in self._atoms(match.group(2)) if entry.model == match.group(1)], bond=[])
                return SimpleNamespace(atom=list(self._atoms(str(args[0]))), bond=[])
            if name == "count_atoms":
                key = str(args[0])
                if key in self.counts:
                    return self.counts[key]
                return len(self._atoms(key)) if self._atoms(key) else self.counts[key]
            if name == "get_chains":
                return sorted({entry.chain for entry in self._atoms(args[0])})
            if name == "get_version":
                return ("0.0.0",)
            return 0
        return call


def contact_names(result: dict) -> list[str]:
    return [f"{c['atom1'].split('/')[-1]}-{c['atom2'].split('/')[-1]}" for c in result["contacts"]]


class Bridge:
    def __init__(self, cmd: Any, state_file: Path, idle_timeout: int = 0) -> None:
        self.state_file = state_file
        self.finished = threading.Event()
        self.main_thread: list[int] = []
        ready = threading.Event()

        def run() -> None:
            server, runtime = pymol_server.start_bridge_server(
                cmd, mode="headless", state_file=state_file, idle_timeout=idle_timeout
            )
            self.runtime = runtime
            self.main_thread.append(threading.get_ident())
            ready.set()
            pymol_server.serve(server, runtime)
            self.finished.set()

        threading.Thread(target=run, daemon=True).start()
        if not ready.wait(10):
            raise RuntimeError("bridge did not start")

    @property
    def state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def call(self, method: str, params: dict | None = None, timeout: float = 5):
        return pymol_ctl._http_call(self.state, method, params or {}, timeout=timeout,
                                    log=self.state_file.parent / "server.log")

    def post_raw(self, body: bytes, authorization: str | None = None) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.state["url"], data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.state['token'] if authorization is None else authorization}"},
        )
        try:
            with pymol_ctl.OPENER.open(request, timeout=5) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def stop(self) -> None:
        self.runtime.stop_event.set()
        if not self.finished.wait(10):
            raise RuntimeError("bridge did not stop")


class BridgeCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.state_file = self.work / "state.json"
        (self.work / "saved.pse").write_bytes(b"")


def sample_args(argv: list[str]) -> Any:
    return pymol_ctl.build_parser().parse_args(argv)


def parser_commands() -> list[str]:
    parser = pymol_ctl.build_parser()
    action = next(action for action in parser._actions if action.dest == "op")
    return list(action.choices)


def pymol_runtime() -> str | None:
    value = os.environ.get("PYMOL_SKILL_TEST_PYTHON", "").strip()
    return value if value and Path(value).is_file() else None


def desktop_session() -> bool:
    return not sys.platform.startswith("linux") or any(os.environ.get(name) for name in ("DISPLAY", "WAYLAND_DISPLAY"))


def pymol_launcher() -> Path | None:
    launcher = Path(pymol_runtime()).parent / "pymol" if pymol_runtime() else None
    return launcher if launcher and launcher.is_file() else None


def rcsb_reachable() -> bool:
    import socket

    try:
        with socket.create_connection(("files.rcsb.org", 443), timeout=4):
            return True
    except OSError:
        return False


def wait_until(condition: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return condition()
