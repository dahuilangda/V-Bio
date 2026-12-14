from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

STATE_FILE_ENV = "PYMOL_CTL_STATE_FILE"
SCRIPTS_ENV = "PYMOL_CTL_SCRIPTS"
DEFAULT_STATE_FILE = Path(".pymol-session") / "state.json"
CHAIN_SELECTION = "byres (polymer or (neighbor polymer))"
MOLECULE = "object:molecule"
PDB_ID = re.compile(r"[0-9A-Za-z]{4}")
FETCH_TYPES = ("cif", "bcif", "pdb", "pdb1", "mmtf", "2fofc", "fofc", "emd")

STANDARD_AA = frozenset({
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE",
    "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL",
    "MSE", "HID", "HIE", "HIP", "CYX", "ASH", "GLH",
})
NUCLEIC_RESN = frozenset({"A", "C", "G", "U", "DA", "DC", "DG", "DT", "DI", "PSU"})
SOLVENT_RESN = frozenset({"HOH", "WAT", "DOD", "SOL"})
CRYSTALLIZATION_ADDITIVES = frozenset({
    "SO4", "PO4", "GOL", "EDO", "PEG", "DMS", "DMSO", "ACE", "NME", "NH2",
    "ACT", "MES", "TRS", "MPD", "BME", "CIT", "FMT", "PG4", "EPE", "CL",
})
STRUCTURE_EXTS = frozenset({".cif", ".mmcif", ".pdb", ".sdf", ".mol2", ".mol"})
MAP_EXTS = frozenset({".ccp4", ".mrc", ".map", ".dx", ".phi", ".xplor"})

RESERVED_OBJECT_NAMES = frozenset({
    "all", "and", "around", "bycalpha", "bychain", "bymol", "byobject", "byres", "byseg", "center",
    "expand", "extend", "guide", "hetatm", "hydro", "in", "like", "none", "not", "or", "rep",
    "state", "visible", "within", "alt", "chain", "elem", "first", "het", "id", "last", "model",
    "name", "q", "resi", "resn", "segi", "b", "x", "y", "z",
})
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_]+")
_CHAIN_SPEC_RE = re.compile(r"^[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_]*$")


def resolve_state_file(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    configured = os.environ.get(STATE_FILE_ENV, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.cwd() / DEFAULT_STATE_FILE).resolve()


def sanitize_object_name(raw: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", raw.strip()).strip("_") or "obj_model"
    if cleaned.lower() in RESERVED_OBJECT_NAMES:
        cleaned = f"{cleaned}_obj"
    return cleaned[:64]


def validate_object_name(name: str) -> str:
    if not _NAME_RE.match(name) or name.lower() in RESERVED_OBJECT_NAMES:
        raise ValueError(f"'{name}' is not a usable name. Use letters, digits and underscores, and not a PyMOL selection keyword.")
    return name


def validate_chain_spec(spec: str) -> str:
    text = spec.strip()
    if not _CHAIN_SPEC_RE.match(text):
        raise ValueError(f"Invalid chain specification: {spec}")
    return text


def residue_number(atom: Any) -> str:
    return f"{atom.resi}{getattr(atom, 'ins_code', '') or ''}"


def natural_residue_key(key: tuple[str, str, str, str]) -> tuple:
    digits = re.sub(r"\D", "", key[2])
    return key[0], key[1], int(digits) if digits else 0, key[2]


def require_atoms(cmd: Any, selection: str) -> int:
    count = int(cmd.count_atoms(selection))
    if count == 0:
        raise ValueError(
            f"Selection '{selection}' matched 0 atoms. Read the chains, residue names and ligands with 'inspect' first, "
            "and name the object in the selection when several are loaded."
        )
    return count


def object_names(cmd: Any) -> list[str]:
    return [name for name in cmd.get_names("public") if cmd.get_type(name) != "selection"]


def require_object(cmd: Any, name: str) -> None:
    names = object_names(cmd)
    if name not in names:
        raise ValueError(f"Object '{name}' is not loaded. Loaded objects: {', '.join(names) or '(none)'}.")


def new_object_name(cmd: Any, raw: str) -> str:
    if raw and not re.search(r"[A-Za-z0-9]", raw):
        raise ValueError(f"'{raw}' has no letters or digits PyMOL can use in a name. Give a name with ASCII letters or digits, for example 'ligand'.")
    name = validate_object_name(sanitize_object_name(raw))
    if name in object_names(cmd):
        raise ValueError(f"An object named '{name}' already exists. Choose another name, or delete it with 'object delete'.")
    return name


def selection_names(cmd: Any) -> list[str]:
    return sorted(name for name in cmd.get_names("public") if cmd.get_type(name) == "selection")


def atom_lookup(cmd: Any, selection: str) -> dict[tuple[str, int], dict[str, Any]]:
    lookup: dict[tuple[str, int], dict[str, Any]] = {}
    for obj in cmd.get_object_list(f"({selection})"):
        for atom in cmd.get_model(f"({obj}) and ({selection})").atom:
            lookup[(obj, int(atom.index))] = {
                "object": obj,
                "chain": str(atom.chain or ""),
                "resn": str(atom.resn or ""),
                "resi": residue_number(atom),
                "name": str(atom.name or ""),
                "elem": str(atom.symbol or ""),
                "coord": tuple(float(c) for c in atom.coord),
            }
    return lookup


def atom_rows(cmd: Any, selection: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for obj in cmd.get_object_list(f"({selection})"):
        for atom in cmd.get_model(f"({obj}) and ({selection})").atom:
            rows.append({
                "object": obj,
                "index": int(atom.index),
                "chain": str(atom.chain or ""),
                "resn": str(atom.resn or ""),
                "resi": residue_number(atom),
                "name": str(atom.name or ""),
                "elem": str(atom.symbol or ""),
                "b": round(float(atom.b), 2),
                "q": round(float(atom.q), 2),
                "coord": [round(float(c), 3) for c in atom.coord],
            })
    return rows


def residue_keys(rows: list[dict[str, Any]]) -> list[tuple[str, str, str, str]]:
    return sorted({(row["object"], row["chain"], row["resi"], row["resn"]) for row in rows}, key=natural_residue_key)


def summarize(cmd: Any, selection: str, sample: int = 10) -> dict[str, Any]:
    rows = atom_rows(cmd, selection)
    residues = residue_keys(rows)
    return {
        "atoms": len(rows),
        "residues": len(residues),
        "chains": sorted({row["chain"] for row in rows}),
        "objects": sorted({row["object"] for row in rows}),
        "sample": [f"{chain}/{resn}{resi}" for _, chain, resi, resn in residues[:sample]],
    }


def index_expression(groups: dict[str, list[int]]) -> str:
    return " or ".join(f"object {obj} and index {'+'.join(str(index) for index in indexes)}" for obj, indexes in groups.items())


def indexes_by_object(rows: list[dict[str, Any]]) -> dict[str, list[int]]:
    groups: dict[str, list[int]] = {}
    for row in rows:
        groups.setdefault(row["object"], []).append(row["index"])
    return groups
