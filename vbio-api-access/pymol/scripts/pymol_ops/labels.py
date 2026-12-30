from __future__ import annotations

import bisect
import math
from typing import Any
from weakref import WeakKeyDictionary

from .common import atom_rows, index_expression, indexes_by_object, natural_residue_key, object_names
from .framing import camera_point, half_height, read_view

LAYER_MARK = "segi VLBL and name LBL and elem PS"
BASE_FONT = 18.0
BASE_HEIGHT = 720.0
CHAR_WIDTH = (0.0343, 0.042, 0.031)
BOX_TOP = -0.0333
BOX_BOTTOM = 0.0409
PADDING = 0.013
GAP = 0.02
EDGE = 0.03
BOX_GAP = 0.012
OBSTACLE_CELL = 0.03
ATOM_CLEARANCE = 1.0
CONTACT_CUTOFF = 4.0
DEFAULT_ASPECT = 4 / 3
MIN_VIEWPORT = 64
OUTWARD_BIAS = 0.05
LADDER = (0.0, 0.04, 0.08, 0.13, 0.19, 0.26, 0.34, 0.44, 0.56, 0.7, 0.86, 1.04)
Box = tuple[float, float, float, float]
Placement = tuple[str, int, Box]
Obstacles = tuple[list[float], list[tuple[float, float]], float]
LAYOUTS: WeakKeyDictionary = WeakKeyDictionary()
DRAWN: WeakKeyDictionary = WeakKeyDictionary()


def viewport(cmd: Any) -> tuple[int, int]:
    try:
        width, height = cmd.get_viewport()
    except (TypeError, ValueError):
        return 0, 0
    return (int(width), int(height)) if width and height else (0, 0)


def viewport_aspect(cmd: Any) -> float:
    width, height = viewport(cmd)
    return width / height if width >= MIN_VIEWPORT and height >= MIN_VIEWPORT else DEFAULT_ASPECT


def output_scale(cmd: Any, height: float) -> float:
    viewport_height = viewport(cmd)[1]
    return height / viewport_height if viewport_height >= MIN_VIEWPORT else 1.0


def ranked_residues(cmd: Any, selection: str, partner: str | None, limit: int | None) -> list[dict[str, Any]]:
    residues: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in atom_rows(cmd, f"({selection}) and name CA"):
        if row["elem"] == "C" and row["q"] > 0:
            key = row["object"], row["chain"], row["resi"]
            if key not in residues or row["q"] > residues[key]["q"]:
                residues[key] = row
    if not residues:
        raise ValueError(f"Selection '{selection}' has no residue to label. Labels sit on the C-alpha of a residue.")
    rows = list(residues.values())
    for row in rows:
        residue = f"(byres ({row['object']} and index {row['index']}))"
        row["contacts"] = int(cmd.count_atoms(f"({partner}) within {CONTACT_CUTOFF} of {residue}")) if partner else 0
    rows.sort(key=lambda row: (-row["contacts"], natural_residue_key((row["object"], row["chain"], row["resi"], row["resn"]))))
    return rows[:limit]


def _char_width(char: str) -> float:
    if char.isupper():
        return CHAR_WIDTH[1]
    if char.islower():
        return CHAR_WIDTH[2]
    return CHAR_WIDTH[0]


def _text_width(text: str) -> float:
    return sum(_char_width(char) for char in text) * 1.04 + 2 * PADDING


def _candidates(anchor: list[float], width: float, height: float, font: float) -> list[Placement]:
    ax, ay = anchor
    top, bottom = ay + BOX_TOP * font, ay + BOX_BOTTOM * font
    out: list[Placement] = []
    for reach in LADDER:
        out.append(("side", 1, (ax + GAP + reach, top, ax + GAP + reach + width, bottom)))
        out.append(("side", -1, (ax - GAP - reach - width, top, ax - GAP - reach, bottom)))
        out.append(("up", 0, (ax - width / 2, ay + GAP + reach, ax + width / 2, ay + GAP + reach + height)))
        out.append(("down", 0, (ax - width / 2, ay - GAP - reach - height, ax + width / 2, ay - GAP - reach)))
        for step in LADDER[1::2]:
            out.append(("up", 1, (ax + GAP + step, ay + GAP + reach, ax + GAP + step + width, ay + GAP + reach + height)))
            out.append(("up", -1, (ax - GAP - step - width, ay + GAP + reach, ax - GAP - step, ay + GAP + reach + height)))
            out.append(("down", 1, (ax + GAP + step, ay - GAP - reach - height, ax + GAP + step + width, ay - GAP - reach)))
            out.append(("down", -1, (ax - GAP - step - width, ay - GAP - reach - height, ax - GAP - step, ay - GAP - reach)))
    return out


def _overlaps(box: Box, other: Box) -> bool:
    return (box[0] - BOX_GAP < other[2] and other[0] - BOX_GAP < box[2]
            and box[1] - BOX_GAP < other[3] and other[1] - BOX_GAP < box[3])


def _inside(box: Box, aspect: float) -> bool:
    return -aspect + EDGE <= box[0] and box[2] <= aspect - EDGE and -1 + EDGE <= box[1] and box[3] <= 1 - EDGE


def _hits(box: Box, obstacles: Obstacles) -> bool:
    xs, points, reach = obstacles
    lo, hi = bisect.bisect_left(xs, box[0] - reach), bisect.bisect_right(xs, box[2] + reach)
    return any(box[1] - reach < y < box[3] + reach for _, y in points[lo:hi])


def _distance(anchor: list[float], box: Box) -> float:
    return math.hypot(max(box[0] - anchor[0], 0.0, anchor[0] - box[2]), max(box[1] - anchor[1], 0.0, anchor[1] - box[3]))


def _outward(anchor: list[float], box: Box, middle: list[float]) -> float:
    to_box = ((box[0] + box[2]) / 2 - anchor[0], (box[1] + box[3]) / 2 - anchor[1])
    away = (anchor[0] - middle[0], anchor[1] - middle[1])
    lengths = math.hypot(*to_box) * math.hypot(*away)
    return sum(first * second for first, second in zip(to_box, away)) / lengths if lengths > 1e-9 else 0.0


def _choose(candidates: list[Placement], anchor: list[float], placed: list[Box], obstacles: Obstacles, aspect: float,
            middle: list[float], strict: int) -> Placement | None:
    best, cost = None, 0.0
    for kind, sign, box in candidates:
        if strict > 1 and not _inside(box, aspect):
            continue
        if strict > 0 and _hits(box, obstacles):
            continue
        if any(_overlaps(box, other) for other in placed):
            continue
        value = _distance(anchor, box) - OUTWARD_BIAS * _outward(anchor, box, middle)
        if best is None or value < cost:
            best, cost = (kind, sign, box), value
    return best


def _place(anchors: list[list[float]], texts: list[str], obstacles: Obstacles, aspect: float, font: float) -> list[Placement]:
    middle = [sum(point[axis] for point in anchors) / len(anchors) for axis in range(2)]
    placed: list[Box] = []
    out: list[Placement] = []
    for anchor, text in zip(anchors, texts):
        candidates = _candidates(anchor, _text_width(text) * font, (BOX_BOTTOM - BOX_TOP) * font, font)
        chosen = None
        for strict in (2, 1, 0):
            chosen = _choose(candidates, anchor, placed, obstacles, aspect, middle, strict)
            if chosen:
                break
        chosen = chosen or candidates[0]
        placed.append(chosen[2])
        out.append(chosen)
    return out


def _offsets(kind: str, sign: int, box: Box, anchor: list[float], units: float) -> list[float]:
    x = 1.0 + (box[0] - anchor[0]) * units if sign > 0 else -1.0 - (anchor[0] - box[2]) * units
    if kind == "side":
        return [x, 0.0]
    y = 1.0 + (box[1] - anchor[1]) * units if kind == "up" else -1.0 - (anchor[1] - box[3]) * units
    return [x if sign else 0.0, y]


def _obstacles(cmd: Any, selection: str, current: list[float], aspect: float, half: float) -> Obstacles:
    cells: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for row in atom_rows(cmd, selection):
        camera = camera_point(current, row["coord"])
        point = (camera[0] / half, camera[1] / half)
        if -aspect - 0.3 < point[0] < aspect + 0.3 and -1.3 < point[1] < 1.3:
            cells.setdefault((round(point[0] / OBSTACLE_CELL), round(point[1] / OBSTACLE_CELL)), []).append(point)
    points = sorted((sum(point[0] for point in group) / len(group), sum(point[1] for point in group) / len(group))
                    for group in cells.values())
    return [x for x, _ in points], points, OBSTACLE_CELL / 2 + PADDING + ATOM_CLEARANCE / half


def _residue_name(row: dict[str, Any]) -> str:
    prefix = f"{row['chain']}:" if row["chain"] else ""
    return f"{prefix}{row['resn']} {row['resi']}"


def label_layers(cmd: Any) -> list[str]:
    return [name for name in object_names(cmd) if cmd.get_type(name) == "object:molecule"
            and "_labels" in name and cmd.count_atoms(f"({name}) and ({LAYER_MARK})") == cmd.count_atoms(name)]


def _create_layer(cmd: Any, name: str, rows: list[dict[str, Any]], text: str | None, ink: str) -> str:
    layer = cmd.get_unused_name(name, alwaysnumber=0)
    selection = index_expression(indexes_by_object(rows))
    cmd.create(layer, selection, zoom=0)
    try:
        cmd.hide("everything", layer)
        cmd.label(layer, text or '(chain + ":" if chain else "") + resn + " " + resi')
        cmd.alter(layer, "flags=0;segi='VLBL';name='LBL';elem='PS';type='HETATM';q=0.0;ss=''")
        cmd.set("label_color", ink, layer)
        cmd.set("label_bg_outline", 0, layer)
        cmd.set("label_bg_color", "default", layer)
        cmd.set("label_outline_color", -1, layer)
        cmd.set("label_font_id", 7, layer)
    except Exception:
        cmd.delete(layer)
        raise
    return layer


def clear_labels(cmd: Any, selection: str) -> None:
    layers = label_layers(cmd)
    for name in layers:
        source = name.rsplit("_labels", 1)[0]
        if selection in ("all", source, name):
            cmd.delete(name)
            continue
        if source not in object_names(cmd):
            continue
        residues = {(a.chain, a.resi, a.resn) for a in cmd.get_model(f"({source}) and ({selection})").atom}
        if not residues:
            continue
        anchors = cmd.get_model(name).atom
        indexes = [str(a.index) for a in anchors if (a.chain, a.resi, a.resn) in residues]
        if indexes and len(indexes) == len(anchors):
            cmd.delete(name)
        elif indexes:
            visible = {index for _, index in cmd.index(f"{name} and rep labels")}
            kept = [a.index for a in anchors if str(a.index) not in indexes]
            cmd.remove(f"({name}) and index {'+'.join(indexes)}")
            show = [str(i) for i, index in enumerate(kept, 1) if index in visible]
            if show:
                cmd.show("labels", f"{name} and index {'+'.join(show)}")
            DRAWN.pop(cmd, None)
    if selection not in layers:
        target = f"({selection}) and not ({LAYER_MARK})" if layers else selection
        cmd.label(target, "")
        cmd.hide("labels", target)


def _draw(cmd: Any, layout: dict[str, Any], aspect: float, scale: float = 1.0) -> None:
    layer = layout["name"]
    rows = atom_rows(cmd, f"{layer} and rep labels")
    if not rows:
        return
    current = read_view(cmd)
    half = half_height(cmd, current)
    units = half * scale
    font = float(cmd.get("label_size")) * scale / BASE_FONT
    anchors = [camera_point(current, row["coord"]) for row in rows]
    screen = [[point[0] / half, point[1] / half] for point in anchors]
    obstacles = _obstacles(cmd, f"({layout['source']}) and (rep sticks or (guide and rep cartoon))", current, aspect, half)
    placed = _place(screen, [_residue_name(row) for row in rows], obstacles, aspect, font)
    for row, anchor, point, (kind, sign, box) in zip(rows, anchors, screen, placed):
        depth = -current[11] - current[15] - anchor[2] - 1.0
        position = [*_offsets(kind, sign, box, point, units), 1.0 + depth]
        cmd.set("label_position", position, f"{layer} and index {row['index']}")


def _live(cmd: Any) -> list[dict[str, Any]]:
    if not LAYOUTS.get(cmd):
        return []
    objects = set(object_names(cmd))
    enabled = set(cmd.get_names("objects", enabled_only=1))
    live = []
    for entry in LAYOUTS[cmd]:
        name = entry["name"]
        if name not in objects or not cmd.count_atoms(f"{name} and ({LAYER_MARK})"):
            continue
        if entry["source"] not in objects:
            cmd.delete(name)
            continue
        live.append(entry)
    LAYOUTS[cmd] = live
    return [entry for entry in live if entry["name"] in enabled]


def clear_style_labels(cmd: Any, source: str) -> None:
    if not LAYOUTS.get(cmd):
        return
    _live(cmd)
    kept = []
    for entry in LAYOUTS[cmd]:
        if entry["source"] == source and entry["automatic"]:
            cmd.delete(entry["name"])
        else:
            kept.append(entry)
    LAYOUTS[cmd] = kept


def residue_layer(cmd: Any, rows: list[dict[str, Any]], text: str | None, ink: str, *, arrange: bool, automatic: bool = False) -> str:
    source = rows[0]["object"]
    layer = _create_layer(cmd, f"{source}_labels", rows, text, ink)
    if arrange:
        LAYOUTS.setdefault(cmd, []).append({"name": layer, "source": source, "automatic": automatic})
        DRAWN[cmd] = None
        settle_labels(cmd)
    return layer


def place_labels(cmd: Any, selection: str, *, partner: str, limit: int, ink: str) -> dict[str, Any]:
    if limit < 1:
        raise ValueError("--label-limit takes a count of one or more.")
    rows = ranked_residues(cmd, selection, partner, limit)
    layer = residue_layer(cmd, rows, None, ink, arrange=True, automatic=True)
    return {
        "layer": layer,
        "labeled": [{"chain": row["chain"], "resn": row["resn"], "resi": row["resi"], "contacts": row["contacts"]} for row in rows],
    }


def reflow_labels(cmd: Any, aspect: float, scale: float = 1.0) -> None:
    for layout in _live(cmd):
        _draw(cmd, layout, aspect, scale)


def print_labels(cmd: Any, width: int, height: int, size: float, outline: str) -> float:
    scale = output_scale(cmd, height)
    cmd.set("label_size", size * height / scale / BASE_HEIGHT)
    cmd.set("label_outline_color", outline)
    reflow_labels(cmd, width / height, scale)
    return scale


def has_labels(cmd: Any) -> bool:
    return bool(_live(cmd))


def settle_labels(cmd: Any) -> None:
    layouts = _live(cmd)
    if not layouts:
        DRAWN.pop(cmd, None)
        return
    state = (tuple(read_view(cmd)), viewport(cmd), tuple(layout["name"] for layout in layouts), cmd.get_state())
    if DRAWN.get(cmd) != state:
        for layout in layouts:
            _draw(cmd, layout, viewport_aspect(cmd))
        DRAWN[cmd] = state
