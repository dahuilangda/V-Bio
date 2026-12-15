from __future__ import annotations

import bisect
import math
from typing import Any
from weakref import WeakKeyDictionary

from .common import atom_rows, index_expression, indexes_by_object, natural_residue_key, selection_names
from .framing import bring_to_front, camera_point, cut_in_front, half_height, model_point, view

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
DEFAULT_TEXT = '"%s%s" % (resn.capitalize(), resi)'
LADDER = (0.0, 0.04, 0.08, 0.13, 0.19, 0.26, 0.34, 0.44, 0.56, 0.7, 0.86, 1.04)
Box = tuple[float, float, float, float]
Obstacles = tuple[list[float], list[tuple[float, float]], float]


class Registry(WeakKeyDictionary):
    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return super().get(key, default)
        except TypeError:
            return default


LAYOUTS: Registry = Registry()
DRAWN: Registry = Registry()


def viewport(cmd: Any) -> tuple[int, int]:
    try:
        width, height = cmd.get_viewport()
    except (TypeError, ValueError):
        return 0, 0
    return (int(width), int(height)) if width and height else (0, 0)


def viewport_aspect(cmd: Any) -> float:
    width, height = viewport(cmd)
    return width / height if width >= MIN_VIEWPORT and height >= MIN_VIEWPORT else DEFAULT_ASPECT


def _scale(cmd: Any, height: float) -> float:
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
        atom = f"{row['object']} and chain '{row['chain']}' and resi {row['resi']} and name CA"
        row["contacts"] = int(cmd.count_atoms(f"({partner}) within {CONTACT_CUTOFF} of (byres ({atom}))")) if partner else 0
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


def _candidates(anchor: list[float], width: float, height: float, font: float) -> list[tuple[str, int, Box]]:
    ax, ay = anchor
    top, bottom = ay + BOX_TOP * font, ay + BOX_BOTTOM * font
    out: list[tuple[str, int, Box]] = []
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


def _place(anchors: list[list[float]], texts: list[str], obstacles: Obstacles, aspect: float,
           font: float) -> list[tuple[str, int, Box]]:
    middle = [sum(point[axis] for point in anchors) / len(anchors) for axis in range(2)]
    placed: list[Box] = []
    out: list[tuple[str, int, Box]] = []
    for anchor, text in zip(anchors, texts):
        candidates = _candidates(anchor, _text_width(text) * font, (BOX_BOTTOM - BOX_TOP) * font, font)
        chosen = None
        for relax in range(3):
            best = None
            for kind, sign, box in candidates:
                inside = -aspect + EDGE <= box[0] and box[2] <= aspect - EDGE and -1 + EDGE <= box[1] and box[3] <= 1 - EDGE
                if (relax < 2 and not inside) or (relax < 1 and _hits(box, obstacles)):
                    continue
                if any(_overlaps(box, other) for other in placed):
                    continue
                cost = _distance(anchor, box) - OUTWARD_BIAS * _outward(anchor, box, middle)
                if best is None or cost < best[0]:
                    best = (cost, kind, sign, box)
            if best:
                chosen = best
                break
        chosen = chosen or (0.0, *candidates[0])
        placed.append(chosen[3])
        out.append(chosen[1:])
    return out


def _offsets(kind: str, sign: int, box: Box, anchor: list[float], units: float) -> list[float]:
    x = 1.0 + (box[0] - anchor[0]) * units if sign > 0 else -1.0 - (anchor[0] - box[2]) * units
    if kind == "side":
        return [x, 0.0]
    y = 1.0 + (box[1] - anchor[1]) * units if kind == "up" else -1.0 - (anchor[1] - box[3]) * units
    return [x if sign else 0.0, y]


def _depth(depth: float) -> float:
    if depth > 0:
        return 1.0 + depth
    return -1.0 + depth if depth < 0 else 0.0


def _obstacles(cmd: Any, selection: str, current: list[float], aspect: float) -> Obstacles:
    cells: dict[tuple[int, int], list[list[float]]] = {}
    half = half_height(cmd, current, 0.0)
    for row in atom_rows(cmd, selection):
        camera = camera_point(current, row["coord"])
        point = [camera[0] / (half * aspect), camera[1] / half]
        if -aspect - 0.3 < point[0] < aspect + 0.3 and -1.3 < point[1] < 1.3:
            cells.setdefault((round(point[0] / OBSTACLE_CELL), round(point[1] / OBSTACLE_CELL)), []).append(point)
    points = sorted((sum(point[0] for point in group) / len(group), sum(point[1] for point in group) / len(group))
                    for group in cells.values())
    return [x for x, _ in points], points, OBSTACLE_CELL / 2 + PADDING + ATOM_CLEARANCE / half


def _draw(cmd: Any, layout: dict[str, Any], aspect: float, scale: float) -> dict[str, Any]:
    from pymol import cgo

    names = set(selection_names(cmd))
    partner = layout["partner"] if layout["partner"] in names else None
    rows = _ranked(cmd, layout["selection"], partner, layout["limit"])
    current = view(cmd)
    units = half_height(cmd, current, 0.0) * scale
    font = float(cmd.get("label_size")) * scale / BASE_FONT
    anchors = [camera_point(current, list(row["coord"])) for row in rows]
    heights = [half_height(cmd, current, point[2]) for point in anchors]
    screen = [[point[0] / (half * aspect), point[1] / half] for point, half in zip(anchors, heights)]
    avoid = layout["avoid"] if layout["avoid"] in names else layout["selection"]
    obstacles = _obstacles(cmd, avoid, current, aspect)
    placed = _place(screen, [f"{row['resn'].capitalize()}{row['resi']}" for row in rows], obstacles, aspect, font)
    if layout["cut"] in names:
        plane = cut_in_front(cmd, layout["cut"])
        depth, line_z = plane - 0.15, plane - 0.05
    else:
        front = bring_to_front(cmd, current)
        depth, line_z = (front + 0.5, front + 0.2) if front is not None else (None, None)
    DRAWN[cmd] = None
    lines: list[Any] = [cgo.BEGIN, cgo.LINES, cgo.COLOR, *cmd.get_color_tuple(layout["color"])]
    for row, anchor, point, half, (kind, sign, box) in zip(rows, anchors, screen, heights, placed):
        z = depth - anchor[2] if depth is not None else 0.0
        cmd.set("label_position", [*_offsets(kind, sign, box, point, units), _depth(z)],
                f"{row['object']} and index {row['index']}")
        toward = [(min(max(point[0], box[0]), box[2]) - point[0]) * half * aspect,
                  (min(max(point[1], box[1]), box[3]) - point[1]) * half]
        reach = math.hypot(*toward)
        if line_z is None or reach <= LEADER_START + LEADER_GAP:
            continue
        for distance in (LEADER_START, reach - LEADER_GAP):
            lines.extend([cgo.VERTEX, *model_point(current, [anchor[0] + toward[0] / reach * distance,
                                                              anchor[1] + toward[1] / reach * distance, line_z])])
    lines.append(cgo.END)
    cmd.delete(f"{layout['name']}_leaders")
    cmd.load_cgo(lines, f"{layout['name']}_leaders", 1, zoom=0)
    target = f"{layout['name']}_target"
    cmd.select(target, index_expression(indexes_by_object(rows)))
    cmd.label(target, layout["text"] or DEFAULT_TEXT)
    cmd.delete(target)
    DRAWN[cmd] = tuple(view(cmd))
    return {
        "labeled": [{"chain": row["chain"], "resn": row["resn"], "resi": row["resi"], "contacts": row["contacts"]} for row in rows],
        "leaders": f"{layout['name']}_leaders",
    }


def place_labels(cmd: Any, selection: str, *, partner: str | None = None, avoid: str | None = None, limit: int = 8,
                 text: str | None = None, name: str = "labels", color: str = "0x5B6478",
                 cut: str | None = None) -> dict[str, Any]:
    if limit < 1:
        raise ValueError("--label-limit takes a count of one or more.")
    layout = {"selection": selection, "partner": partner, "avoid": avoid, "limit": int(limit), "text": text, "name": name,
              "color": color, "cut": cut}
    LAYOUTS[cmd] = [entry for entry in LAYOUTS.get(cmd, []) if entry["name"] != name] + [layout]
    return _draw(cmd, layout, viewport_aspect(cmd), 1.0)


def forget_labels(cmd: Any, name: str) -> None:
    LAYOUTS[cmd] = [entry for entry in LAYOUTS.get(cmd, []) if entry["name"] != name]


def reflow_labels(cmd: Any, aspect: float, scale: float = 1.0) -> None:
    names = set(selection_names(cmd))
    LAYOUTS[cmd] = [entry for entry in LAYOUTS.get(cmd, []) if entry["selection"] in names]
    for layout in LAYOUTS[cmd]:
        _draw(cmd, layout, aspect, scale)


def print_labels(cmd: Any, width: int, height: int, size: float, outline: str) -> float:
    scale = _scale(cmd, height)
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
    if LAYOUTS.get(cmd):
        names = set(selection_names(cmd))
        LAYOUTS[cmd] = [entry for entry in LAYOUTS[cmd] if entry["selection"] in names]
    if LAYOUTS.get(cmd) and DRAWN.get(cmd) != tuple(view(cmd)):
        reflow_labels(cmd, viewport_aspect(cmd))
