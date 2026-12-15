from __future__ import annotations

from typing import Any
from weakref import WeakKeyDictionary

from .palettes import register_palette

DEFAULT_SERIES = "baker"

_RIBBON = {
    "cartoon_fancy_helices": 0, "cartoon_round_helices": 1, "cartoon_smooth_loops": 1, "cartoon_flat_sheets": 0,
    "cartoon_highlight_color": -1, "cartoon_discrete_colors": 1, "cartoon_oval_width": 0.26,
    "cartoon_loop_radius": 0.24, "cartoon_oval_length": 0.8, "cartoon_transparency": 0.0,
}
_MATERIAL = {
    "stick_radius": 0.14, "stick_h_scale": 1.0, "valence": 1, "sphere_scale": 0.35, "surface_quality": 1,
    "transparency_mode": 2, "two_sided_lighting": 1, "dash_length": 0.14, "dash_gap": 0.36, "dash_radius": 0.06,
    "dash_round_ends": 1, "label_font_id": 7, "label_shadow_mode": 0,
}
_CAMERA = {"orthoscopic": 1, "depth_cue": 0, "antialias": 2, "ray_opaque_background": 1}
_MATTE = {
    "ray_shadows": 0, "ambient": 0.62, "direct": 0.36, "specular": 0.0, "shininess": 60, "light_count": 4,
    "ambient_occlusion_mode": 2, "ambient_occlusion_scale": 3,
}

SERIES: dict[str, dict[str, Any]] = {
    "baker": {
        "palette": "baker", "background": "white", "label": "0x1F2933", "outline": "white", "veil": 0.35, "leader": None,
        "label_size": 15, "screen_label_size": 22,
        "settings": {**_CAMERA, **_RIBBON, **_MATERIAL, **_MATTE, "ray_trace_mode": 0},
    },
    "journal": {
        "palette": "npg", "background": "white", "label": "0x1F2933", "outline": "white", "veil": 0.35, "leader": None,
        "label_size": 15, "screen_label_size": 22,
        "settings": {
            **_CAMERA, **_RIBBON, **_MATERIAL, **_MATTE,
            "ray_trace_mode": 1, "ray_trace_color": "0x3D434C", "ray_trace_gain": 0.04,
        },
    },
    "slides": {
        "palette": "tableau", "background": "0x14181D", "label": "0x14181D", "outline": "white", "veil": 0.55,
        "leader": "0xE6EBF2", "label_size": 18, "screen_label_size": 26,
        "settings": {**_CAMERA, **_RIBBON, **_MATERIAL, **_MATTE, "ray_trace_mode": 0},
    },
    "mono": {
        "palette": "mono", "background": "white", "label": "0x1F2933", "outline": "white", "veil": 0.3, "leader": None,
        "label_size": 15, "screen_label_size": 22,
        "settings": {
            **_CAMERA, **_RIBBON, **_MATERIAL, **_MATTE,
            "ray_trace_mode": 1, "ray_trace_color": "0x14181D", "ray_trace_gain": 0.08,
        },
    },
}


ACTIVE: WeakKeyDictionary = WeakKeyDictionary()


def series(name: str) -> dict[str, Any]:
    if name not in SERIES:
        raise ValueError(f"Unknown series '{name}'. Choose one of: {', '.join(SERIES)}.")
    return SERIES[name]


def _look(name: str, palette: str | None, transparent: bool) -> dict[str, Any]:
    chosen = series(name)
    return {"series": name, "palette": palette or chosen["palette"], "transparent": transparent, "veil": chosen["veil"],
            "label_size": chosen["label_size"], "screen_label_size": chosen["screen_label_size"],
            "outline": chosen["outline"], "leader": chosen["leader"] or f"{palette or chosen['palette']}_contact",
            "colors": palette or chosen["palette"]}


def active(cmd: Any) -> dict[str, Any]:
    return ACTIVE.get(cmd, _look(DEFAULT_SERIES, None, False))


def apply_series(cmd: Any, name: str, *, palette: str | None = None, transparent: bool = False) -> dict[str, Any]:
    chosen = series(name)
    colors = register_palette(cmd, palette or chosen["palette"])
    cmd.bg_color(chosen["background"])
    for setting, value in chosen["settings"].items():
        cmd.set(setting, value)
    cmd.set("ray_opaque_background", 0 if transparent else 1)
    cmd.set("label_color", chosen["label"])
    cmd.unset("label_outline_color")
    cmd.set("label_size", chosen["screen_label_size"])
    look = _look(name, palette, transparent)
    look["colors"] = colors
    ACTIVE[cmd] = look
    return look
