from __future__ import annotations

import contextlib
import math
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .common import require_atoms
from .framing import face
from .labels import has_labels, print_labels, reflow_labels, viewport_aspect
from .series import active

LAYOUTS: dict[str, tuple[int, int, int]] = {
    "single": (1051, 840, 300),
    "one-half": (1417, 1063, 300),
    "wide": (2161, 1440, 300),
    "square": (1800, 1800, 300),
    "tall": (1440, 2000, 300),
    "hd": (2400, 1800, 300),
    "slide": (2400, 1350, 150),
}
RAY_MODES = {"plain": 0, "outline": 1, "mono": 2, "cartoon": 3}
CLIP_MODES = ("near", "far", "move", "slab", "atoms")
FRAME_PATTERN = "frame_{index:04d}.png"
IDENTITY_VIEW = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, -100.0, 100.0]
RENDER_SETTINGS = ("ray_opaque_background", "antialias", "ray_trace_mode", "ray_shadow", "max_threads")
RENDER_THREADS = min(16, os.cpu_count() or 1)


def _view(cmd: Any) -> list[float]:
    return [round(float(value), 6) for value in cmd.get_view()]


def camera_action(cmd: Any, action: str, selection: str | None = None, buffer: float = 4.0, axis: str | None = None,
                  angle: float = 0.0, distance: float = 0.0, mode: str | None = None,
                  view: list[float] | None = None, context: str | None = None) -> dict[str, Any]:
    if action == "get":
        return {"action": action, "view": _view(cmd)}
    if action == "set":
        values = [float(value) for value in view or []]
        if len(values) != 18:
            raise ValueError(f"camera set requires 18 floats, got {len(values)}.")
        cmd.set_view(values)
    elif action in ("orient", "zoom", "center"):
        target = selection or "all"
        require_atoms(cmd, target)
        if action == "zoom":
            cmd.zoom(target, float(buffer))
        else:
            getattr(cmd, action)(target)
    elif action in ("turn", "move"):
        axis = str(axis or "").strip().lower()
        if axis not in ("x", "y", "z"):
            raise ValueError("Axis must be x, y, or z.")
        if action == "turn":
            cmd.turn(axis, float(angle))
        else:
            cmd.move(axis, float(distance))
    elif action == "clip":
        mode = str(mode or "").strip().lower()
        if mode not in CLIP_MODES:
            raise ValueError(f"Clip mode must be one of: {', '.join(CLIP_MODES)}.")
        cmd.clip(mode, float(distance))
    elif action == "face":
        require_atoms(cmd, selection or "all")
        face(cmd, selection or "all", context or f"(visible) and not ({selection or 'all'})")
    elif action == "reset":
        cmd.set_view(IDENTITY_VIEW)
        cmd.origin(position=[0.0, 0.0, 0.0])
        cmd.zoom("all", 5.0)
    else:
        raise ValueError(f"Unknown camera action '{action}'.")
    return {"action": action, "selection": selection, "context": context, "view": _view(cmd)}


def scene(cmd: Any, action: str, name: str | None = None, new_name: str | None = None,
          message: str | None = None) -> dict[str, Any]:
    if action == "list":
        return {"scenes": list(cmd.get_scene_list())}
    if not name:
        raise ValueError(f"scene {action} takes a scene name.")
    if action == "store":
        cmd.scene(name, "store", message=message or "")
    elif action == "recall":
        cmd.scene(name, "recall")
    elif action == "clear":
        cmd.scene(name, "clear")
    elif action == "rename":
        if not new_name:
            raise ValueError("scene rename takes the old name and --new-name.")
        cmd.scene(name, "rename", new_key=new_name)
    else:
        raise ValueError(f"Unknown scene action '{action}'. Choose store, recall, clear, rename or list.")
    return {"action": action, "scene": new_name if action == "rename" else name, "scenes": list(cmd.get_scene_list())}


def _render_size(layout: str, width: int | None, height: int | None, dpi: int | None, draft: bool) -> tuple[int, int, int]:
    if layout not in LAYOUTS:
        raise ValueError(f"Unknown layout '{layout}'. Available: {', '.join(LAYOUTS)}.")
    base_w, base_h, base_dpi = LAYOUTS[layout]
    w = int(width or (min(960, base_w) if draft else base_w))
    h = int(height or (int(round(w * base_h / base_w)) if draft else base_h))
    return w, h, int(dpi or (150 if draft else base_dpi))


@contextlib.contextmanager
def _print_frame(cmd: Any, width: int, height: int) -> Iterator[float | None]:
    look = active(cmd)
    scale = None
    settings = {name: cmd.get(name) for name in RENDER_SETTINGS}
    view = cmd.get_view()
    labeled = has_labels(cmd)
    if labeled:
        settings.update({key: cmd.get(key) for key in ("label_size", "label_outline_color")})
    try:
        cmd.set("max_threads", RENDER_THREADS)
        if look["series"] == "atlas" and (labeled or cmd.count_atoms("enabled and rep labels")):
            cmd.set("ray_trace_mode", 0)
        if labeled:
            scale = print_labels(cmd, width, height, look["label_size"], look["outline"])
        yield scale
    finally:
        cmd.set_view(view)
        for name, value in settings.items():
            cmd.set(name, value)
        if labeled:
            reflow_labels(cmd, viewport_aspect(cmd))


def _write(cmd: Any, target: Path, width: int, height: int, dpi: int) -> None:
    if target.exists():
        target.unlink()
    if cmd.count_atoms("enabled and rep labels"):
        cmd.rebuild("enabled and rep labels", "labels")
    cmd.png(str(target), width=width, height=height, dpi=dpi, ray=1, quiet=1)


def _written(targets: list[Path], what: str) -> None:
    for target in targets:
        if not target.is_file() or target.stat().st_size == 0:
            raise RuntimeError(f"PyMOL did not write {what}: {target}")


def render(cmd: Any, out: str, layout: str = "hd", width: int | None = None, height: int | None = None, dpi: int | None = None,
           transparent: bool | None = None, draft: bool = False, mode: str | None = None, shadows: bool | None = None,
           views: int = 1, state: int | None = None) -> dict[str, Any]:
    if mode is not None and mode not in RAY_MODES:
        raise ValueError(f"Unknown render mode '{mode}'. Choose one of: {', '.join(RAY_MODES)}.")
    if views < 1:
        raise ValueError("--views takes a count of one or more.")
    w, h, d = _render_size(layout, width, height, dpi, draft)
    first = Path(out).expanduser().resolve()
    first.parent.mkdir(parents=True, exist_ok=True)
    targets = [first] if views == 1 else [first.with_name(f"{first.stem}_{index:02d}{first.suffix}") for index in range(1, views + 1)]
    frame = int(cmd.get_setting_int("state"))
    with _print_frame(cmd, w, h) as scale:
        if transparent is not None:
            cmd.set("ray_opaque_background", 0 if transparent else 1)
        if draft:
            cmd.set("antialias", 1)
        if mode is not None:
            cmd.set("ray_trace_mode", RAY_MODES[mode])
        if shadows is not None:
            cmd.set("ray_shadow", 1 if shadows else 0)
        if state is not None:
            cmd.frame(int(state))
        try:
            cmd.deselect()
            for index, target in enumerate(targets):
                if scale is not None and (index or state is not None):
                    reflow_labels(cmd, w / h, scale)
                _write(cmd, target, w, h, d)
                if index + 1 < len(targets):
                    cmd.turn("y", 360.0 / views)
        finally:
            if state is not None:
                cmd.frame(frame)
    _written(targets, "image file")
    result: dict[str, Any] = {"png": str(targets[0]), "width": w, "height": h, "dpi": d, "draft": draft,
                              "bytes": targets[0].stat().st_size}
    if views > 1:
        result.update(views=views, pngs=[str(target) for target in targets])
    return result


def _frame_angles(motion: str, frames: int, degrees: float) -> list[float]:
    if motion == "spin":
        return [degrees * index / frames for index in range(frames)]
    return [degrees / 2 * math.sin(2 * math.pi * index / frames) for index in range(frames)]


def _encode_command(directory: Path, fps: int, output: Path) -> list[str]:
    return [
        "ffmpeg", "-y", "-framerate", str(fps), "-i", str(directory / FRAME_PATTERN.format(index=1)),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", str(output),
    ]


def movie(cmd: Any, motion: str = "spin", frames: int = 60, degrees: float = 360.0, out_dir: str = "frames",
          width: int | None = None, height: int | None = None, draft: bool = True, fps: int = 30,
          encode: str | None = None) -> dict[str, Any]:
    if motion not in ("spin", "rock"):
        raise ValueError(f"Unknown movie motion '{motion}'. Choose spin or rock.")
    if frames < 1:
        raise ValueError("--frames takes a count of one or more.")
    directory = Path(out_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    w = int(width or (960 if draft else 1920))
    h = int(height or (720 if draft else 1440))
    d = 150 if draft else 300
    view = cmd.get_view()
    with _print_frame(cmd, w, h) as scale:
        for index, angle in enumerate(_frame_angles(motion, frames, float(degrees))):
            cmd.set_view(view)
            cmd.turn("y", angle)
            if scale is not None:
                reflow_labels(cmd, w / h, scale)
            _write(cmd, directory / FRAME_PATTERN.format(index=index + 1), w, h, d)
    first = directory / FRAME_PATTERN.format(index=1)
    _written([first], "frame file")
    result: dict[str, Any] = {
        "motion": motion, "frames": frames, "directory": str(directory), "first": str(first),
        "width": w, "height": h, "fps": fps, "video": None,
    }
    if encode is not None:
        output = Path(encode).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        command = _encode_command(directory, fps, output)
        if not shutil.which("ffmpeg"):
            raise ValueError(f"ffmpeg is not on PATH, so the {frames} frames in {directory} were not encoded. Encode them with: {' '.join(command)}")
        done = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
        if done.returncode != 0:
            raise ValueError(f"ffmpeg failed with code {done.returncode}: {done.stderr.strip()[-600:]}")
        result["video"] = str(output)
    else:
        result["encode_command"] = " ".join(_encode_command(directory, fps, directory / "movie.mp4"))
    return result
