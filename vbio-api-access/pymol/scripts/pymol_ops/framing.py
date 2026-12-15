from __future__ import annotations

import math
from typing import Any

from .common import atom_rows

ROTATION = 0
CAMERA = 9
ORIGIN = 12
NEAR = 15
PROJECTION = 17
FRAME_BUFFER = 4.0


def read_view(cmd: Any) -> list[float]:
    return [float(value) for value in cmd.get_view()]


def orthographic(view: list[float]) -> bool:
    return view[PROJECTION] > 1


def camera_point(view: list[float], point: list[float]) -> list[float]:
    local = [point[axis] - view[ORIGIN + axis] for axis in range(3)]
    return [sum(view[ROTATION + 3 * column + row] * local[column] for column in range(3)) for row in range(3)]


def model_point(view: list[float], camera: list[float]) -> list[float]:
    return [view[ORIGIN + row] + sum(view[ROTATION + 3 * row + column] * camera[column] for column in range(3))
            for row in range(3)]


def half_height(cmd: Any, view: list[float]) -> float:
    fov = abs(view[PROJECTION])
    degrees = fov if orthographic(view) else float(cmd.get("field_of_view"))
    return -view[CAMERA + 2] * math.tan(math.radians(degrees) / 2)


def _open_near(cmd: Any, view: list[float], plane: float) -> None:
    view[NEAR] = max(1.0, -view[CAMERA + 2] - plane)
    cmd.set_view(view)


def bring_to_front(cmd: Any, current: list[float]) -> float | None:
    extent = cmd.get_extent("visible")
    if not orthographic(current) or not extent:
        return None
    low, high = extent
    front = max(camera_point(current, [x, y, z])[2]
                for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])) + 1.0
    _open_near(cmd, current, front + 1.0)
    return front


def cut_in_front(cmd: Any, selection: str) -> float:
    current = read_view(cmd)
    plane = max(camera_point(current, row["coord"])[2] for row in atom_rows(cmd, selection)) + 0.5
    _open_near(cmd, current, plane)
    return plane


def extent_size(cmd: Any, selection: str) -> float:
    extent = cmd.get_extent(selection)
    return max(extent[1][axis] - extent[0][axis] for axis in range(3)) if extent else 0.0


def frame(cmd: Any, selection: str, room: float) -> None:
    cmd.zoom(selection, FRAME_BUFFER + room * extent_size(cmd, selection))


def _turn_away(direction: list[float]) -> list[list[float]]:
    x, y = -direction[1], direction[0]
    cosine = -direction[2]
    if x * x + y * y < 1e-12:
        return [[1.0, 0.0, 0.0], [0.0, cosine, 0.0], [0.0, 0.0, cosine]]
    skew = [[0.0, 0.0, y], [0.0, 0.0, -x], [-y, x, 0.0]]
    factor = 1 / (1 + cosine)
    return [[(1.0 if row == column else 0.0) + skew[row][column]
             + factor * sum(skew[row][inner] * skew[inner][column] for inner in range(3))
             for column in range(3)] for row in range(3)]


def _direction(cmd: Any, focus: str, context: str) -> list[float]:
    anchors = [atom.coord for atom in cmd.get_model(focus).atom]
    if not anchors:
        raise ValueError(f"Selection '{focus}' matched 0 atoms.")
    start = [sum(float(point[axis]) for point in anchors) / len(anchors) for axis in range(3)]
    toward = [0.0, 0.0, 0.0]
    for row in atom_rows(cmd, context):
        offset = [row["coord"][axis] - start[axis] for axis in range(3)]
        length = math.sqrt(sum(value * value for value in offset))
        if length > 1e-3:
            toward = [toward[axis] + offset[axis] / length for axis in range(3)]
    return toward


def face(cmd: Any, focus: str, context: str) -> list[float]:
    current = read_view(cmd)
    toward = _direction(cmd, focus, context)
    length = math.sqrt(sum(value * value for value in toward))
    if length < 1e-6:
        return current
    unit = [value / length for value in toward]
    direction = [sum(current[ROTATION + 3 * column + row] * unit[column] for column in range(3)) for row in range(3)]
    turn = _turn_away(direction)
    original = list(current)
    for row in range(3):
        for column in range(3):
            current[ROTATION + 3 * row + column] = sum(turn[axis][row] * original[ROTATION + 3 * axis + column]
                                                        for axis in range(3))
    cmd.set_view(current)
    return current
