from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .common import atom_rows, object_names, require_atoms
from .labels import clear_labels, ranked_residues, residue_layer
from .series import active
from .palettes import DEFAULT_PALETTE, ELEMENTS, register_palette
from .styling import color_elements, recolor

REPRESENTATIONS = (
    "lines", "spheres", "sticks", "ribbon", "cartoon", "dots", "surface", "mesh", "labels", "nonbonded", "nb_spheres",
    "slice", "dashes", "angles", "dihedrals", "cgo", "cell", "everything",
)
SPECTRUM_EXPRESSIONS = ("b", "q", "count", "pc")
SETTING_TYPES = {1: "boolean", 2: "integer", 3: "float", 4: "float3", 5: "color", 6: "string"}
MAX_SETTINGS = 200


def _representation(representation: str) -> str:
    if representation not in REPRESENTATIONS:
        raise ValueError(f"Unknown representation '{representation}'. Choose one of: {', '.join(REPRESENTATIONS)}.")
    return representation


def show(cmd: Any, representation: str, selection: str = "all", only: bool = False) -> dict[str, Any]:
    _representation(representation)
    require_atoms(cmd, selection)
    if only:
        cmd.show_as(representation, selection)
    else:
        cmd.show(representation, selection)
    return {
        "representation": representation, "selection": selection, "only": only,
        "atoms": int(cmd.count_atoms(f"({selection}) and rep {representation}")),
    }


def hide(cmd: Any, representation: str = "everything", selection: str = "all") -> dict[str, Any]:
    _representation(representation)
    hidden = require_atoms(cmd, selection)
    cmd.hide(representation, selection)
    return {"representation": representation, "selection": selection, "atoms": hidden}


def _color_name(cmd: Any, color: str) -> str:
    name = f"0x{color[1:]}" if color.startswith("#") else color
    if name != "default" and cmd.get_color_tuple(name) is None:
        raise ValueError(f"Unknown color '{color}'. Use a PyMOL color name such as marine or palegreen, or 0xRRGGBB.")
    return name


def color(cmd: Any, color: str, selection: str = "all", carbon: str | None = None, palette: str = DEFAULT_PALETTE) -> dict[str, Any]:
    count = require_atoms(cmd, selection)
    colors: dict[str, str] = {}
    if color == "by-role":
        recolor(cmd, selection, palette)
        colors = {"palette": palette}
    elif color == "by-chain":
        chains = register_palette(cmd, palette)["chains"]
        for index, chain in enumerate(sorted({row["chain"] for row in atom_rows(cmd, selection)})):
            hex_code = f"0x{chains[index % len(chains)]}"
            cmd.color(f"{palette}_chain_{index % len(chains) + 1}", f"({selection}) and chain '{chain}'")
            colors[chain] = hex_code
    elif color == "by-ss":
        register_palette(cmd, palette)
        colors = {"helix": f"{palette}_binder", "sheet": f"{palette}_pocket", "loop": f"{palette}_surface"}
        cmd.color(colors["helix"], f"({selection}) and ss H")
        cmd.color(colors["sheet"], f"({selection}) and ss S")
        cmd.color(colors["loop"], f"({selection}) and polymer.protein and not ss H+S")
    elif color == "by-element":
        register_palette(cmd, palette)
        color_elements(cmd, selection, _color_name(cmd, carbon) if carbon else None)
        colors = {**{element: f"0x{code}" for element, code in ELEMENTS.items()}, "carbon": carbon or "unchanged"}
    else:
        cmd.color(_color_name(cmd, color), selection)
    return {"color": color, "selection": selection, "atoms": count, "colors": colors}


def spectrum(cmd: Any, expression: str = "b", selection: str = "all", palette: str = "gray90 marine", minimum: float | None = None,
             maximum: float | None = None, byres: bool = True, putty: bool = False) -> dict[str, Any]:
    if expression not in SPECTRUM_EXPRESSIONS:
        raise ValueError(f"Unknown spectrum expression '{expression}'. Choose one of: {', '.join(SPECTRUM_EXPRESSIONS)}.")
    require_atoms(cmd, selection)
    target = selection
    if putty:
        target = f"({selection}) and (name CA or name P) and present"
        require_atoms(cmd, target)
        cmd.show("cartoon", target)
        cmd.set("cartoon_flat_sheets", 0, selection)
        cmd.cartoon("putty", target)
    low, high = cmd.spectrum(expression, palette, target, minimum, maximum, byres=1 if byres else 0)
    return {"expression": expression, "palette": palette, "selection": selection, "range": [float(low), float(high)],
            "putty": putty, "residue_wise": byres}


def label(cmd: Any, selection: str, text: str | None = None, size: float | None = None, color: str | None = None,
          outline: str | None = None, position: list[float] | None = None, every_atom: bool = False,
          clear: bool = False) -> dict[str, Any]:
    require_atoms(cmd, selection)
    if clear:
        clear_labels(cmd, selection)
        return {"selection": selection, "cleared": True}
    if position is not None and len(position) != 3:
        raise ValueError("--position takes three numbers x y z.")
    ink = _color_name(cmd, color) if color else active(cmd)["label_color"]
    edge = _color_name(cmd, outline) if outline else None
    target = selection
    per_residue = not every_atom and cmd.count_atoms(f"({target}) and name CA and elem C and q > 0") > 0
    layers = []
    try:
        if per_residue:
            rows = ranked_residues(cmd, target, None, None)
            for obj in dict.fromkeys(row["object"] for row in rows):
                group = [row for row in rows if row["object"] == obj]
                layers.append(residue_layer(cmd, group, text, ink, arrange=position is None and text is None))
            target = " or ".join(layers)
        else:
            cmd.label(target, text or "name")
            if color is not None:
                cmd.set("label_color", ink, target)
    except (NameError, SyntaxError) as exc:
        for layer in layers:
            cmd.delete(layer)
        raise ValueError(f"Invalid label text '{text}': {exc}") from None
    if size is not None:
        for layer in layers or [target]:
            cmd.set("label_size", float(size), layer)
    if edge:
        cmd.set("label_outline_color", edge, target)
    if position is not None:
        cmd.set("label_position", [float(value) for value in position], target)
    return {"selection": selection, "text": text or ("residue" if per_residue else "name"),
            "per_residue": per_residue, "layers": layers, "atoms": int(cmd.count_atoms(f"rep labels and ({target})"))}


def _coerce(kind: int, value: Any) -> Any:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if kind == 4:
        try:
            return [float(part) for part in text.replace(",", " ").split()]
        except ValueError:
            raise ValueError(f"A float3 setting needs three numbers, got '{value}'.") from None
    if kind == 1:
        if text.lower() in ("on", "true", "yes", "1"):
            return 1
        if text.lower() in ("off", "false", "no", "0"):
            return 0
    for cast in (int, float):
        try:
            return cast(text)
        except ValueError:
            continue
    return text


def _kind(cmd: Any, name: str) -> int:
    try:
        return int(cmd.get_setting_tuple(name)[0])
    except KeyError:
        raise ValueError(f"Error: unknown Setting: '{name}'.") from None


def _scope(cmd: Any, name: str, selection: str | None) -> str:
    _kind(cmd, name)
    if selection is None:
        return ""
    if selection not in object_names(cmd):
        require_atoms(cmd, selection)
    return selection


def _readable_text(cmd: Any, name: str, selection: str | None) -> str | None:
    if selection is not None and selection not in object_names(cmd):
        return None
    return cmd.get_setting_text(name, selection or "")


def set_setting(cmd: Any, name: str, value: Any, selection: str | None = None) -> dict[str, Any]:
    scope = _scope(cmd, name, selection)
    previous = _readable_text(cmd, name, selection)
    cmd.set(name, _coerce(_kind(cmd, name), value), scope)
    if previous is None:
        return {"setting": name, "selection": selection, "atoms": require_atoms(cmd, selection)}
    return {"setting": name, "selection": selection, "previous": previous, "value": _readable_text(cmd, name, selection)}


def get_setting(cmd: Any, name: str, selection: str | None = None) -> dict[str, Any]:
    _kind(cmd, name)
    if selection is not None and selection not in object_names(cmd):
        require_atoms(cmd, selection)
        raise ValueError(
            f"Settings are read globally or for one object, and '{selection}' is not an object. Per-atom values cannot be read back."
        )
    kind, values = cmd.get_setting_tuple(name, selection or "")
    return {
        "setting": name, "selection": selection, "type": SETTING_TYPES.get(kind, str(kind)),
        "value": values[0] if len(values) == 1 else list(values), "text": cmd.get_setting_text(name, selection or ""),
    }


def unset_setting(cmd: Any, name: str, selection: str | None = None) -> dict[str, Any]:
    scope = _scope(cmd, name, selection)
    cmd.unset(name, scope)
    return {"setting": name, "selection": selection, "unset": True}


def setting_help_path() -> Path | None:
    import pymol

    root = Path(pymol.__file__).resolve().parent
    for candidate in (root / "pymol_path" / "data" / "setting_help.csv", root / "data" / "setting_help.csv"):
        if candidate.is_file():
            return candidate
    return None


def setting(cmd: Any, name: str | None = None, prefix: str | None = None, limit: int = MAX_SETTINGS) -> dict[str, Any]:
    if name is None and prefix is None:
        raise ValueError("Give a setting name, or --prefix to list a family, for example 'setting cartoon_transparency' or 'setting --prefix cartoon_'.")
    path = setting_help_path()
    if path is None:
        raise ValueError("This PyMOL build ships no setting_help.csv, so setting descriptions are unavailable.")
    rows = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.reader(handle):
            if len(row) < 4 or not row[0][0].isalpha():
                continue
            if (name is not None and row[0] != name) or (prefix is not None and not row[0].startswith(prefix)):
                continue
            rows.append({"name": row[0], "description": row[1], "type": row[2], "default": row[3]})
    if name is not None and not rows:
        raise ValueError(f"No setting named '{name}'. Look it up with --prefix.")
    return {"count": len(rows), "settings": rows[:limit], "truncated": len(rows) > limit}
