from __future__ import annotations

import math
from typing import Any

from .common import atom_rows


def view(cmd: Any) -> list[float]:
    return [float(value) for value in cmd.get_view()]


def camera_point(view: list[float], point: list[float]) -> list[float]:
    local = [point[axis] - view[12 + axis] for axis in range(3)]
    return [sum(view[3 * column + row] * local[column] for column in range(3)) for row in range(3)]


def model_point(view: list[float], camera: list[float]) -> list[float]:
    return [view[12 + row] + sum(view[3 * row + column] * camera[column] for column in range(3)) for row in range(3)]


def center(cmd: Any, selection: str) -> list[float]:
    coords = [atom.coord for atom in cmd.get_model(selection).atom]
    if not coords:
        raise ValueError(f"Selection '{selection}' matched 0 atoms.")
    return [sum(float(point[axis]) for point in coords) / len(coords) for axis in range(3)]


def bring_to_front(cmd: Any, current: list[float]) -> float | None:
    extent = cmd.get_extent("visible")
    if current[17] <= 1 or not extent:
        return None
    low, high = extent
    front = max(camera_point(current, [x, y, z])[2]
                for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])) + 1.0
    widened = list(current)
    widened[15] = max(1.0, -current[11] - front - 1.0)
    cmd.set_view(widened)
    return front


def cut_in_front(cmd: Any, selection: str) -> float:
    current = view(cmd)
    front = max(camera_point(current, row["coord"])[2] for row in atom_rows(cmd, selection)) + 0.5
    current[15] = max(1.0, -current[11] - front)
    cmd.set_view(current)
    return front


def extent_size(cmd: Any, selection: str) -> float:
    extent = cmd.get_extent(selection)
    return max(extent[1][axis] - extent[0][axis] for axis in range(3)) if extent else 0.0


def frame(cmd: Any, selection: str, room: float, base: float = 4.0) -> None:
    cmd.zoom(selection, base + room * extent_size(cmd, selection))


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


def _toward(cmd: Any, focus: str, context: str) -> list[float]:
    start = center(cmd, focus)
    toward = [0.0, 0.0, 0.0]
    for row in atom_rows(cmd, context):
        offset = [row["coord"][axis] - start[axis] for axis in range(3)]
        length = math.sqrt(sum(value * value for value in offset))
        if length > 1e-3:
            for axis in range(3):
                toward[axis] += offset[axis] / length
    return toward


def face(cmd: Any, focus: str, context: str) -> list[float]:
    current = view(cmd)
    toward = _toward(cmd, focus, context)
    length = math.sqrt(sum(value * value for value in toward))
    if length < 1e-6:
        return current
    unit = [value / length for value in toward]
    direction = [sum(current[3 * column + row] * unit[column] for column in range(3)) for row in range(3)]
    turn = _turn_away(direction)
    original = list(current)
    for row in range(3):
        for column in range(3):
            current[3 * row + column] = sum(turn[axis][row] * original[3 * axis + column] for axis in range(3))
    cmd.set_view(current)
    return current


def half_height(cmd: Any, view: list[float], depth: float) -> float:
    fov = abs(view[17])
    degrees = fov if fov > 1 else float(cmd.get("field_of_view"))
    distance = -view[11] if view[17] > 1 else -(depth + view[11])
    return max(distance * math.tan(math.radians(degrees) / 2), 1e-6)
