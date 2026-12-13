from __future__ import annotations

from typing import Any

from .common import new_object_name, object_names, require_atoms, require_object

MAP_ACTIONS = ("info", "mesh", "surface", "level", "color", "delete")


def _map(cmd: Any, name: str) -> str:
    require_object(cmd, name)
    if cmd.get_type(name) != "object:map":
        loaded = [entry for entry in object_names(cmd) if cmd.get_type(entry) == "object:map"]
        raise ValueError(f"'{name}' is not a map. Loaded maps: {', '.join(loaded) or '(none)'}.")
    return name


def _contour(cmd: Any, args: list[str], kind: str, name: str | None, level: float, buffer: float, carve: float) -> dict[str, Any]:
    if len(args) != 2:
        raise ValueError(f"map {kind} takes <map> <selection>.")
    _map(cmd, args[0])
    require_atoms(cmd, args[1])
    target = new_object_name(cmd, name or f"{args[0]}_{kind}")
    getattr(cmd, "iso" + kind)(target, args[0], float(level), args[1], float(buffer), carve=float(carve))
    return {kind: target, "map": args[0], "selection": args[1], "level": float(level), "buffer": float(buffer), "carve": float(carve)}


def _level(args: list[str]) -> float:
    if len(args) != 2:
        raise ValueError("map level takes <mesh or surface object> <level>.")
    try:
        return float(args[1])
    except ValueError:
        raise ValueError(f"'{args[1]}' is not a number. The level is a contour value in map units.") from None


def _info(cmd: Any, args: list[str]) -> dict[str, Any]:
    if len(args) != 1:
        raise ValueError("map info takes <map>.")
    name = _map(cmd, args[0])
    try:
        minimum, maximum, mean, sigma = cmd.get_volume_histogram(name)[:4]
    except Exception:
        raise ValueError(
            f"PyMOL exposes no statistics for the map '{args[0]}'. They are available for maps loaded from a file."
        ) from None
    return {"map": args[0], "min": round(float(minimum), 4), "max": round(float(maximum), 4),
            "mean": round(float(mean), 4), "sigma": round(float(sigma), 4)}


def _color(cmd: Any, args: list[str], minimum: float, maximum: float) -> dict[str, Any]:
    if len(args) not in (1, 2):
        raise ValueError("map color takes <map> and optionally the selection to color. It shows a surface colored by the map.")
    _map(cmd, args[0])
    selection = args[1] if len(args) == 2 else "polymer"
    require_atoms(cmd, selection)
    ramp = new_object_name(cmd, f"{args[0]}_ramp")
    cmd.ramp_new(ramp, args[0], [float(minimum), (float(minimum) + float(maximum)) / 2, float(maximum)], ["red", "white", "blue"])
    cmd.set("surface_color", ramp, selection)
    cmd.show("surface", selection)
    return {"color": ramp, "map": args[0], "selection": selection, "range": [float(minimum), float(maximum)]}


def _delete(cmd: Any, args: list[str]) -> dict[str, Any]:
    if not args:
        raise ValueError("map delete takes one or more object names.")
    for name in args:
        require_object(cmd, name)
        cmd.delete(name)
    return {"delete": args}


def map_object(cmd: Any, action: str, args: list[str] | None = None, name: str | None = None, level: float | None = None,
               buffer: float = 5.0, carve: float = 1.6, minimum: float = -3.0, maximum: float = 3.0) -> dict[str, Any]:
    args = list(args or [])
    if action == "info":
        return _info(cmd, args)
    if action == "mesh":
        return _contour(cmd, args, "mesh", name, 1.0 if level is None else level, buffer, carve)
    if action == "surface":
        return _contour(cmd, args, "surface", name, 1.0 if level is None else level, buffer, carve)
    if action == "level":
        target = args[0]
        require_object(cmd, target)
        value = _level(args)
        cmd.isolevel(target, value)
        return {"level": value, "object": target}
    if action == "color":
        return _color(cmd, args, minimum, maximum)
    if action == "delete":
        return _delete(cmd, args)
    raise ValueError(f"Unknown map action '{action}'. Choose one of: {', '.join(MAP_ACTIONS)}.")


def electrostatics(cmd: Any, object: str, range: float = 3.0) -> dict[str, Any]:
    require_object(cmd, object)
    from pymol import util

    copy = new_object_name(cmd, f"{object}_esp")
    cmd.copy(copy, object)
    util.protein_assign_charges_and_radii(copy, _self=cmd)
    grid = f"{copy}_map"
    ramp = f"{copy}_ramp"
    cmd.map_new(grid, "coulomb_local", 1.0, f"({copy}) and polymer")
    cmd.ramp_new(ramp, grid, [-float(range), 0.0, float(range)], ["red", "white", "blue"])
    cmd.hide("everything", copy)
    cmd.set("surface_color", ramp, copy)
    cmd.show("surface", f"({copy}) and polymer")
    return {"object": copy, "map": grid, "ramp": ramp, "range_kt_e": [-float(range), float(range)], "method": "coulomb_local"}


def symmetry(cmd: Any, object: str, cutoff: float = 5.0, around: str | None = None, cell: bool = False) -> dict[str, Any]:
    require_object(cmd, object)
    selection = f"({object}) and ({around})" if around else object
    if around:
        require_atoms(cmd, selection)
    before = set(object_names(cmd))
    cmd.symexp(f"{object}_sym", object, selection, float(cutoff))
    created = [name for name in object_names(cmd) if name not in before]
    if cell:
        cmd.show("cell", object)
    return {"object": object, "cutoff": float(cutoff), "created": created, "count": len(created), "cell": cell}
