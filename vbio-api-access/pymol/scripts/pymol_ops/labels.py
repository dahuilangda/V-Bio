from __future__ import annotations

import bisect
import math
from collections import Counter
from typing import Any
from weakref import WeakKeyDictionary

from .common import RESIDUE_LABEL, atom_rows, index_expression, indexes_by_object, natural_residue_key, selection_names
from .framing import bring_to_front, camera_point, cut_in_front, half_height, model_point, read_view

AMINO_ACIDS = dict(zip(
    "ALA ARG ASN ASP CYS GLN GLU GLY HIS ILE LEU LYS MET PHE PRO SER THR TRP TYR VAL".split(),
    "ARNDCQEGHILKMFPSTWYV",
))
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
LEADER_START = 1.0
LEADER_GAP = 0.25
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


def _ranked(cmd: Any, selection: str, partner: str | None, limit: int) -> list[dict[str, Any]]:
    residues: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in atom_rows(cmd, f"({selection}) and name CA"):
        residues.setdefault((row["object"], row["chain"], row["resi"]), row)
    if not residues:
        raise ValueError(f"Selection '{selection}' has no residue to label. Labels sit on the C-alpha of a residue.")
    rows = sorted(residues.values(), key=lambda row: natural_residue_key((row["object"], row["chain"], row["resi"], row["resn"])))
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


def _direct(anchors: list[list[float]], texts: list[str], obstacles: Obstacles, aspect: float, font: float) -> dict[int, Placement]:
    placed: dict[int, Placement] = {}
    boxes: list[Box] = []
    for index, (anchor, text) in enumerate(zip(anchors, texts)):
        candidates = _candidates(anchor, _text_width(text) * font, (BOX_BOTTOM - BOX_TOP) * font, font)
        nearby = [item for item in candidates if _inside(item[2], aspect) and _distance(anchor, item[2]) <= 0.23
                  and not any(_overlaps(item[2], box) for box in boxes)]
        if not nearby:
            continue
        clear = [item for item in nearby if not _hits(item[2], obstacles)]
        if not clear:
            continue
        best = min(clear, key=lambda item: _distance(anchor, item[2]))
        placed[index] = best
        boxes.append(best[2])
    return placed


def _offsets(kind: str, sign: int, box: Box, anchor: list[float], units: float) -> list[float]:
    x = 1.0 + (box[0] - anchor[0]) * units if sign > 0 else -1.0 - (anchor[0] - box[2]) * units
    if kind == "side":
        return [x, 0.0]
    y = 1.0 + (box[1] - anchor[1]) * units if kind == "up" else -1.0 - (anchor[1] - box[3]) * units
    return [x if sign else 0.0, y]


def _depth(offset: float) -> float:
    if offset > 0:
        return 1.0 + offset
    return -1.0 + offset if offset < 0 else 0.0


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


def _segment(anchor: list[float], point: list[float], box: Box, half: float) -> tuple[list[float], list[float]] | None:
    toward = ((min(max(point[0], box[0]), box[2]) - point[0]) * half,
              (min(max(point[1], box[1]), box[3]) - point[1]) * half)
    reach = math.hypot(*toward)
    if reach <= LEADER_START + LEADER_GAP:
        return None
    unit = (toward[0] / reach, toward[1] / reach)
    start = [anchor[0] + unit[0] * LEADER_START, anchor[1] + unit[1] * LEADER_START]
    end = [anchor[0] + unit[0] * (reach - LEADER_GAP), anchor[1] + unit[1] * (reach - LEADER_GAP)]
    return start, end


def _leaders(cmd: Any, name: str, color: str, current: list[float], anchors: list[list[float]], screen: list[list[float]],
             placed: list[Placement], half: float, line_z: float | None) -> None:
    from pymol import cgo

    lines: list[Any] = [cgo.BEGIN, cgo.LINES, cgo.COLOR, *cmd.get_color_tuple(color)]
    for anchor, point, (_, _, box) in zip(anchors, screen, placed):
        segment = _segment(anchor, point, box, half) if line_z is not None else None
        for stop in segment or ():
            lines.extend([cgo.VERTEX, *model_point(current, [stop[0], stop[1], line_z])])
    lines.append(cgo.END)
    cmd.delete(f"{name}_leaders")
    cmd.load_cgo(lines, f"{name}_leaders", 1, zoom=0)


def _depths(cmd: Any, cut: str | None) -> tuple[float | None, float | None]:
    if cut:
        plane = cut_in_front(cmd, cut)
        return plane - 0.15, plane - 0.05
    front = bring_to_front(cmd, read_view(cmd))
    return (front + 0.5, front + 0.2) if front is not None else (None, None)


def _residue_names(rows: list[dict[str, Any]]) -> list[str]:
    names = [f"{AMINO_ACIDS.get(row['resn'], row['resn'])}{row['resi']}" for row in rows]
    counts = Counter(names)
    return [f"{row['chain'] or '_'}:{name}" if counts[name] > 1 else name for row, name in zip(rows, names)]


def _clear_boxes(cmd: Any, layout: dict[str, Any]) -> None:
    previous = layout.get("previous")
    if previous:
        cmd.hide("labels", previous)
        for setting in ("placement_offset", "position", "bg_color", "bg_outline", "bg_transparency", "color"):
            cmd.unset(f"label_{setting}", previous)


def box_style(cmd: Any, selection: str) -> None:
    cmd.set("label_bg_color", "white", selection)
    cmd.set("label_bg_outline", 1, selection)
    cmd.set("label_bg_transparency", 0.0, selection)


def _box(cmd: Any, row: dict[str, Any], text: str, view: list[float], half: float, box: Box,
         depth: float | None, z: float, ink: str) -> None:
    atom = f"{row['object']} and index {row['index']}"
    center = [(box[0] + box[2]) * half / 2, (box[1] + box[3]) * half / 2, z]
    offset = [a - b for a, b in zip(model_point(view, center), row["coord"])]
    cmd.set("label_placement_offset", offset, atom)
    cmd.set("label_position", [0.0, 0.0, _depth(depth - z) if depth is not None else 0.0], atom)
    box_style(cmd, atom)
    cmd.set("label_color", ink, atom)
    cmd.label(atom, repr(text))


def _draw(cmd: Any, layout: dict[str, Any], aspect: float, scale: float = 1.0) -> dict[str, Any]:
    names = set(selection_names(cmd))
    partner = layout["partner"] if layout["partner"] in names else None
    rows = _ranked(cmd, layout["selection"], partner, layout["limit"])
    current = read_view(cmd)
    half = half_height(cmd, current)
    units = half * scale
    font = float(cmd.get("label_size")) * scale / BASE_FONT
    anchors = [camera_point(current, list(row["coord"])) for row in rows]
    screen = [[point[0] / half, point[1] / half] for point in anchors]
    avoid = layout["avoid"] if layout["avoid"] in names else layout["selection"]
    depth, line_z = _depths(cmd, layout["cut"] if layout["cut"] in names else None)
    DRAWN[cmd] = None
    direct = layout["color"] is None
    if direct:
        texts = _residue_names(rows)
        avoid = layout["avoid"] or layout["selection"]
        obstacles = _obstacles(cmd, f"({avoid}) and rep sticks", current, aspect, half)
        placements = _direct(screen, texts, (*obstacles[:2], PADDING + 0.35 / half), aspect, font)
        _clear_boxes(cmd, layout)
        for i, (_, _, box) in placements.items():
            _box(cmd, rows[i], texts[i], current, half, box, depth, anchors[i][2], layout["ink"])
        rows = [rows[i] for i in placements]
        layout["previous"] = index_expression(indexes_by_object(rows)) if rows else None
    else:
        obstacles = _obstacles(cmd, avoid, current, aspect, half)
        texts = [f"{row['resn'].capitalize()}{row['resi']}" for row in rows]
        placed = _place(screen, texts, obstacles, aspect, font)
        for row, anchor, point, (kind, sign, box) in zip(rows, anchors, screen, placed):
            position = [*_offsets(kind, sign, box, point, units), _depth(depth - anchor[2]) if depth is not None else 0.0]
            cmd.set("label_position", position, f"{row['object']} and index {row['index']}")
        _leaders(cmd, layout["name"], layout["color"], current, anchors, screen, placed, half, line_z)
        target = f"{layout['name']}_target"
        cmd.select(target, index_expression(indexes_by_object(rows)))
        cmd.label(target, RESIDUE_LABEL)
        cmd.delete(target)
    DRAWN[cmd] = tuple(read_view(cmd))
    return {
        "labeled": [{"chain": row["chain"], "resn": row["resn"], "resi": row["resi"], "contacts": row["contacts"]} for row in rows],
        "leaders": None if direct else f"{layout['name']}_leaders",
    }


def _live(cmd: Any) -> list[dict[str, Any]]:
    names = set(selection_names(cmd))
    LAYOUTS[cmd] = [entry for entry in LAYOUTS.get(cmd, []) if entry["selection"] in names]
    return LAYOUTS[cmd]


def place_labels(cmd: Any, selection: str, *, partner: str | None = None, avoid: str | None = None, limit: int = 8,
                 name: str = "labels", color: str | None, ink: str = "black", cut: str | None = None) -> dict[str, Any]:
    if limit < 1:
        raise ValueError("--label-limit takes a count of one or more.")
    layout = {"selection": selection, "partner": partner, "avoid": avoid, "limit": int(limit), "name": name,
              "color": color, "ink": ink, "cut": cut}
    forget_labels(cmd, name)
    LAYOUTS[cmd].append(layout)
    return _draw(cmd, layout, viewport_aspect(cmd))


def forget_labels(cmd: Any, name: str) -> None:
    for entry in LAYOUTS.get(cmd, []):
        if entry["name"] == name:
            _clear_boxes(cmd, entry)
    LAYOUTS[cmd] = [entry for entry in LAYOUTS.get(cmd, []) if entry["name"] != name]


def reflow_labels(cmd: Any, aspect: float, scale: float = 1.0) -> None:
    for layout in _live(cmd):
        _draw(cmd, layout, aspect, scale)


def print_labels(cmd: Any, width: int, height: int, size: float, outline: str) -> float:
    scale = output_scale(cmd, height)
    cmd.set("label_size", size * height / scale / BASE_HEIGHT)
    cmd.set("label_outline_color", outline)
    reflow_labels(cmd, width / height, scale)
    return scale


def screen_labels(cmd: Any, size: float) -> None:
    cmd.set("label_size", float(size))
    cmd.unset("label_outline_color")
    reflow_labels(cmd, viewport_aspect(cmd))


def has_labels(cmd: Any) -> bool:
    return bool(LAYOUTS.get(cmd))


def settle_labels(cmd: Any) -> None:
    if _live(cmd) and DRAWN.get(cmd) != tuple(read_view(cmd)):
        for layout in LAYOUTS[cmd]:
            _draw(cmd, layout, viewport_aspect(cmd))
