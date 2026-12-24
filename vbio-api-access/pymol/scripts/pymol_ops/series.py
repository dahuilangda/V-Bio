from __future__ import annotations

from typing import Any
from weakref import WeakKeyDictionary

from .palettes import DEFAULT_PALETTE, register_palette

DEFAULT_SERIES = "atlas"

_STICK_RADII = {"ligand": 0.2, "pocket": 0.12, "interface": 0.11}
_RIBBON = {
    "cartoon_rect_length": 1.4, "cartoon_rect_width": 0.4, "cartoon_sampling": -1, "cartoon_side_chain_helper": 0,
    "cartoon_fancy_helices": 0, "cartoon_round_helices": 1, "cartoon_smooth_loops": 1, "cartoon_flat_sheets": 0,
    "cartoon_highlight_color": -1, "cartoon_discrete_colors": 1, "cartoon_oval_width": 0.26,
    "cartoon_loop_radius": 0.24, "cartoon_oval_length": 0.8, "cartoon_transparency": 0.0,
}
_MATERIAL = {
    "stick_quality": 8, "stick_nub": 0.7, "stick_ball": 0, "stick_ball_ratio": 1.0,
    "stick_radius": 0.14, "stick_h_scale": 1.0, "valence": 1, "sphere_scale": 0.35, "surface_quality": 1,
    "transparency_mode": 2, "two_sided_lighting": 1, "dash_length": 0.14, "dash_gap": 0.36, "dash_radius": 0.06,
    "dash_round_ends": 1, "label_font_id": 7, "label_shadow_mode": 0, "label_padding": [0.2, 0.2, 0.0],
}
_CAMERA = {"orthoscopic": 1, "depth_cue": 0, "antialias": 2, "ray_opaque_background": 1}
_MATTE = {
    "ray_shadows": 0, "ambient": 0.62, "reflect": 0.45, "direct": 0.36, "specular": 0.0, "shininess": 60, "light_count": 4,
    "ambient_occlusion_mode": 2, "ambient_occlusion_scale": 3,
}
_SETTINGS = {**_CAMERA, **_RIBBON, **_MATERIAL, **_MATTE}
_PAPER = {"background": "white", "label_color": "0x1F2933", "outline": "white", "leader": None,
          "label_size": 15, "screen_label_size": 22}

SERIES: dict[str, dict[str, Any]] = {
    "atlas": {
        **_PAPER, "outline": "-1", "label_color": "0x365767", "palette": DEFAULT_PALETTE, "context_transparency": 0.54,
        "stick_radii": {"ligand": 0.14, "pocket": 0.095, "interface": 0.10},
        "detail": {
            "ray_trace_mode": 0, "ray_shadows": 0, "cartoon_smooth_loops": 0, "cartoon_loop_radius": 0.12,
            "cartoon_oval_width": 0.12, "cartoon_rect_width": 0.12, "cartoon_round_helices": 0, "cartoon_flat_sheets": 0,
        },
        "settings": {
            **_SETTINGS, "ray_trace_mode": 1, "ray_trace_color": "0x79737F", "ray_trace_gain": 0.008,
            "ray_shadows": 1, "ambient": 0.50, "direct": 0.22, "reflect": 0.43, "specular": 0.07, "shininess": 45,
            "ambient_occlusion_scale": 2, "cartoon_sampling": 14, "cartoon_smooth_loops": 1,
            "cartoon_loop_radius": 0.13, "cartoon_oval_width": 0.19, "cartoon_oval_length": 1.05,
            "cartoon_rect_width": 0.15, "cartoon_rect_length": 0.96, "cartoon_flat_sheets": 1,
            "stick_quality": 20, "stick_nub": 0.25, "stick_ball": 1, "stick_ball_ratio": 1.03, "valence": 0,
            "label_font_id": 5, "label_padding": [0.14, 0.08, 0.0], "dash_radius": 0.045, "dash_gap": 0.24,
        },
    },
    "journal": {
        **_PAPER, "palette": "npg", "context_transparency": 0.35,
        "settings": {**_SETTINGS, "ray_trace_mode": 1, "ray_trace_color": "0x3D434C", "ray_trace_gain": 0.04},
    },
    "slides": {
        "palette": "tableau", "background": "0x14181D", "label_color": "0x14181D", "outline": "white",
        "leader": "0xE6EBF2", "label_size": 18, "screen_label_size": 26, "context_transparency": 0.55,
        "settings": {**_SETTINGS, "ray_trace_mode": 0},
    },
    "mono": {
        **_PAPER, "palette": "mono", "context_transparency": 0.3,
        "settings": {**_SETTINGS, "ray_trace_mode": 1, "ray_trace_color": "0x14181D", "ray_trace_gain": 0.08},
    },
}

ACTIVE: WeakKeyDictionary = WeakKeyDictionary()


def series(name: str) -> dict[str, Any]:
    if name not in SERIES:
        raise ValueError(f"Unknown series '{name}'. Choose one of: {', '.join(SERIES)}.")
    return SERIES[name]


def look(name: str, palette: str | None = None, transparent: bool = False) -> dict[str, Any]:
    chosen = series(name)
    colors = palette or chosen["palette"]
    return {
        "series": name, "palette": colors, "transparent": transparent,
        "context_transparency": chosen["context_transparency"], "label_color": chosen["label_color"],
        "outline": chosen["outline"], "leader": chosen["leader"] or f"{colors}_contact",
        "label_size": chosen["label_size"], "screen_label_size": chosen["screen_label_size"],
    }


def active(cmd: Any) -> dict[str, Any]:
    return ACTIVE.get(cmd) or look(DEFAULT_SERIES)


def stick_radius(cmd: Any, role: str) -> float:
    return series(active(cmd)["series"]).get("stick_radii", _STICK_RADII)[role]


def apply_series(cmd: Any, name: str, *, palette: str | None = None, transparent: bool = False,
                 detail: bool = False) -> dict[str, Any]:
    chosen = series(name)
    register_palette(cmd, palette or chosen["palette"])
    cmd.bg_color(chosen["background"])
    settings = chosen["settings"] | (chosen.get("detail", {}) if detail else {})
    for setting, value in settings.items():
        cmd.set(setting, value)
    cmd.set("ray_opaque_background", 0 if transparent else 1)
    cmd.set("label_color", chosen["label_color"])
    cmd.unset("label_outline_color")
    cmd.set("label_size", chosen["screen_label_size"])
    ACTIVE[cmd] = applied = look(name, palette, transparent)
    return applied
