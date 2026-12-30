from __future__ import annotations

import re
from typing import Any

from .common import atom_rows, natural_residue_key, new_object_name, object_names, require_atoms, require_object, selection_names, summarize, validate_object_name
from .secondary import complete_secondary

MAX_ROWS = 200
_CHAIN_ID_RE = re.compile(r"^[A-Za-z0-9]{1,4}$")


def _selection_list(names: list[str]) -> str:
    return f"Selections: {', '.join(names) or '(none)'}."


def select(cmd: Any, name: str | None = None, expression: str | None = None, delete: bool = False) -> dict[str, Any]:
    names = selection_names(cmd)
    if name is None:
        return {"selections": [{"name": entry, "atoms": int(cmd.count_atoms(entry))} for entry in names]}
    validate_object_name(name)
    if delete:
        if name not in names:
            raise ValueError(f"No selection named '{name}'. {_selection_list(names)}")
        cmd.delete(name)
        return {"deleted": name, "selections": selection_names(cmd)}
    if expression is None:
        if name not in names:
            raise ValueError(f"No selection named '{name}'. {_selection_list(names)}")
        return {"name": name, **summarize(cmd, name)}
    if name in object_names(cmd):
        raise ValueError(f"'{name}' is an object. A selection needs a name of its own.")
    require_atoms(cmd, expression)
    cmd.select(name, expression)
    return {"name": name, "expression": expression, "replaced": name in names, **summarize(cmd, name)}


def atoms(cmd: Any, selection: str, limit: int = MAX_ROWS, offset: int = 0) -> dict[str, Any]:
    total = require_atoms(cmd, selection)
    rows = atom_rows(cmd, selection)
    window = rows[offset:] if limit == 0 else rows[offset:offset + limit]
    for row in window:
        row["coord"] = [round(value, 3) for value in row["coord"]]
    return {
        "selection": selection, "total": total, "offset": offset, "count": len(window),
        "has_more": offset + len(window) < total, "atoms": window,
    }


def _list_objects(cmd: Any, args: list[str]) -> dict[str, Any]:
    if args:
        raise ValueError("object list takes no arguments.")
    listing = []
    for name in object_names(cmd):
        entry: dict[str, Any] = {"name": name, "type": cmd.get_type(name).split(":")[-1]}
        if entry["type"] == "molecule":
            entry["atoms"] = int(cmd.count_atoms(name))
            entry["states"] = int(cmd.count_states(name))
        listing.append(entry)
    selections = [{"name": name, "atoms": int(cmd.count_atoms(name))} for name in selection_names(cmd)]
    return {"objects": listing, "selections": selections}


def _from_selection(cmd: Any, args: list[str], action: str) -> dict[str, Any]:
    if len(args) != 2:
        raise ValueError(f"object {action} takes <new object> <selection>.")
    target = new_object_name(cmd, args[0])
    sources = summarize(cmd, args[1])["objects"]
    require_atoms(cmd, args[1])
    getattr(cmd, action)(target, args[1])
    emptied = [name for name in sources if int(cmd.count_atoms(name)) == 0]
    return {action: target, "from": args[1], "source_objects": sources, "emptied_objects": emptied, **summarize(cmd, target)}


def _copy(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 2:
        raise ValueError("object copy takes <new object> <source object>.")
    target = new_object_name(cmd, args[0])
    require_object(cmd, args[1])
    cmd.copy(target, args[1])
    return {"copy": target, "from": args[1], **summarize(cmd, target)}


def _rename(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 2:
        raise ValueError("object rename takes <object> <new name>. An existing object is never overwritten.")
    require_object(cmd, args[0])
    target = new_object_name(cmd, args[1])
    cmd.set_name(args[0], target)
    return {"rename": args[0], "to": target}


def _delete(cmd: Any, args: list[str]) -> dict[str, Any]:
    if not args:
        raise ValueError("object delete takes one or more object or selection names.")
    known = set(object_names(cmd)) | set(selection_names(cmd))
    unknown = [name for name in args if name not in known]
    if unknown:
        raise ValueError(f"Nothing named '{unknown[0]}' is loaded. Objects: {', '.join(object_names(cmd)) or '(none)'}.")
    for name in args:
        cmd.delete(name)
    return {"delete": args, "objects": object_names(cmd), "selections": selection_names(cmd)}


def _split(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 1:
        raise ValueError("object split takes <object>. It creates one object per chain and keeps the source.")
    require_object(cmd, args[0])
    chains = list(cmd.get_chains(args[0]))
    if len(chains) < 2:
        raise ValueError(f"'{args[0]}' has one chain, so there is nothing to split.")
    created = []
    for chain in chains:
        target = new_object_name(cmd, f"{args[0]}_{chain or 'none'}")
        cmd.create(target, f"({args[0]}) and chain '{chain}'")
        created.append(target)
    return {"split": args[0], "created": created, "source_kept": True}


OBJECT_ACTIONS = {
    "list": _list_objects,
    "create": lambda cmd, args: _from_selection(cmd, args, "create"),
    "extract": lambda cmd, args: _from_selection(cmd, args, "extract"),
    "copy": _copy,
    "rename": _rename,
    "delete": _delete,
    "split": _split,
}


def object_action(cmd: Any, action: str, args: list[str] | None = None) -> dict[str, Any]:
    handler = OBJECT_ACTIONS.get(action)
    if handler is None:
        raise ValueError(f"Unknown object action '{action}'. Choose one of: {', '.join(OBJECT_ACTIONS)}.")
    return handler(cmd, list(args or []))


def states(cmd: Any, action: str, args: list[str] | None = None) -> dict[str, Any]:
    args = list(args or [])
    if action == "split":
        if len(args) != 1:
            raise ValueError("states split takes <object>. It creates one object per state and keeps the source.")
        require_object(cmd, args[0])
        count = int(cmd.count_states(args[0]))
        if count < 2:
            raise ValueError(f"'{args[0]}' has one state, so there is nothing to split.")
        prefix = f"{args[0]}_state"
        created = [new_object_name(cmd, f"{prefix}{index:04d}") for index in range(1, count + 1)]
        cmd.split_states(args[0], 1, 0, prefix)
        return {"split": args[0], "created": created, "source_kept": True}
    if action == "join":
        if len(args) < 3:
            raise ValueError("states join takes <new object> and two or more objects.")
        target = new_object_name(cmd, args[0])
        for name in args[1:]:
            require_object(cmd, name)
        cmd.join_states(target, " or ".join(f"object {name}" for name in args[1:]))
        return {"join": target, "from": args[1:], "states": int(cmd.count_states(target))}
    raise ValueError(f"Unknown states action '{action}'. Choose split or join.")


def _scope(args: list[str], action: str) -> str:
    if len(args) > 1:
        raise ValueError(f"edit {action} takes at most one selection.")
    return args[0] if args else "all"


def _hydrogens(cmd: Any, args: list[str]) -> dict[str, Any]:
    selection = _scope(args, "add-hydrogens")
    before = int(cmd.count_atoms(f"({selection}) and hydro"))
    cmd.h_add(selection)
    return {"add-hydrogens": selection, "hydrogens_before": before, "hydrogens_after": int(cmd.count_atoms(f"({selection}) and hydro"))}


def _remove(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 1:
        raise ValueError("edit remove takes <selection>.")
    selection = args[0]
    if selection.strip().strip("()") == "all":
        raise ValueError("'remove all' would empty every object. Remove objects with 'object delete <object>'.")
    sources = summarize(cmd, selection)["objects"]
    removed = require_atoms(cmd, selection)
    cmd.remove(selection)
    return {"remove": selection, "removed": removed, "emptied_objects": [name for name in sources if int(cmd.count_atoms(name)) == 0]}


def _rename_chain(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 2 or not _CHAIN_ID_RE.match(args[1]):
        raise ValueError("edit rename-chain takes <selection> and a chain ID of one to four letters or digits.")
    sources = summarize(cmd, args[0])["objects"]
    cmd.alter(args[0], f"chain='{args[1]}'")
    for name in sources:
        cmd.sort(name)
    return {"rename-chain": args[0], "chain": args[1], "objects": sources}


def _renumber(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) not in (2, 3):
        raise ValueError("edit renumber takes <selection> <first residue number> [step].")
    try:
        start = int(args[1])
        step = int(args[2]) if len(args) == 3 else 1
    except ValueError:
        raise ValueError("edit renumber needs integer residue numbers.") from None
    residues: dict[tuple[str, str, str, str], list[int]] = {}
    for row in atom_rows(cmd, args[0]):
        residues.setdefault((row["object"], row["chain"], row["resi"], row["resn"]), []).append(row["index"])
    if not residues:
        raise ValueError(f"Selection '{args[0]}' matched 0 atoms.")
    ordered = sorted(residues, key=natural_residue_key)
    for offset, key in enumerate(ordered):
        indexes = "+".join(str(index) for index in residues[key])
        cmd.alter(f"object {key[0]} and index {indexes}", f"resi='{start + offset * step}'")
    for name in sorted({key[0] for key in ordered}):
        cmd.sort(name)
    return {"renumber": args[0], "residues": len(ordered), "first": start, "last": start + (len(ordered) - 1) * step}


def _recompute_ss(cmd: Any, args: list[str]) -> dict[str, Any]:
    selection = _scope(args, "recompute-ss")
    cmd.dss(selection)
    for obj in cmd.get_object_list(selection):
        complete_secondary(cmd, f"({selection}) and object {obj}")
    return {
        "recompute-ss": selection,
        "helix_atoms": int(cmd.count_atoms(f"({selection}) and ss H")),
        "sheet_atoms": int(cmd.count_atoms(f"({selection}) and ss S")),
    }


EDIT_ACTIONS = {
    "add-hydrogens": _hydrogens,
    "remove-hydrogens": lambda cmd, args: _remove_group(cmd, args, "remove-hydrogens", "hydro"),
    "remove-waters": lambda cmd, args: _remove_group(cmd, args, "remove-waters", "solvent"),
    "remove": _remove,
    "rename-chain": _rename_chain,
    "renumber": _renumber,
    "recompute-ss": _recompute_ss,
}


def _remove_group(cmd: Any, args: list[str], action: str, keyword: str) -> dict[str, Any]:
    selection = _scope(args, action)
    removed = int(cmd.count_atoms(f"({selection}) and {keyword}"))
    cmd.remove(f"({selection}) and {keyword}")
    return {action: selection, "removed": removed}


def edit(cmd: Any, action: str, args: list[str] | None = None) -> dict[str, Any]:
    handler = EDIT_ACTIONS.get(action)
    if handler is None:
        raise ValueError(f"Unknown edit action '{action}'. Choose one of: {', '.join(EDIT_ACTIONS)}.")
    return handler(cmd, list(args or []))
