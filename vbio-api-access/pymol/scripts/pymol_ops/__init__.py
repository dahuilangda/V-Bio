from __future__ import annotations

import inspect
from typing import Any, Callable

from .commands import run_command, run_python
from .labels import settle_labels
from .interactions import plip
from .loading import inspect_session, load, save, sequence
from .maps import electrostatics, map_object, symmetry
from .measuring import align_structures, analyze_interface, analyze_pocket, compute_sasa, find_contacts, measure
from .objects import atoms, edit, object_action, select, states
from .rendering import camera_action, movie, render, scene
from .series import DEFAULT_SERIES, apply_series
from .styling import style_object
from .viewing import color, get_setting, hide, label, set_setting, setting, show, spectrum, unset_setting

OPERATIONS: dict[str, Callable[..., Any]] = {
    "cmd": run_command,
    "py": run_python,
    "load": load,
    "save": save,
    "inspect": inspect_session,
    "sequence": sequence,
    "select": select,
    "atoms": atoms,
    "object": object_action,
    "states": states,
    "edit": edit,
    "show": show,
    "hide": hide,
    "color": color,
    "spectrum": spectrum,
    "label": label,
    "set": set_setting,
    "get": get_setting,
    "unset": unset_setting,
    "setting": setting,
    "style": style_object,
    "measure": measure,
    "contacts": find_contacts,
    "plip": plip,
    "pocket": analyze_pocket,
    "interface": analyze_interface,
    "sasa": compute_sasa,
    "align": align_structures,
    "map": map_object,
    "electrostatics": electrostatics,
    "symmetry": symmetry,
    "camera": camera_action,
    "scene": scene,
    "render": render,
    "movie": movie,
}

PARAMETERS = {
    name: {key: parameter for key, parameter in inspect.signature(function).parameters.items() if key != "cmd"}
    for name, function in OPERATIONS.items()
}


def session_look(cmd: Any) -> dict[str, Any]:
    return apply_series(cmd, DEFAULT_SERIES)


def invoke(method: str, cmd: Any, params: dict[str, Any]) -> Any:
    function = OPERATIONS.get(method)
    if function is None:
        raise ValueError(f"Unknown operation '{method}'. Choose one of: {', '.join(sorted(OPERATIONS))}.")
    parameters = PARAMETERS[method]
    for key in params:
        if key not in parameters:
            raise ValueError(f"'{method}' takes no parameter '{key}'. Parameters: {', '.join(parameters)}.")
    arguments = {}
    for name, parameter in parameters.items():
        value = params.get(name)
        if value is not None:
            arguments[name] = value
        elif parameter.default is inspect.Parameter.empty:
            raise ValueError(f"'{method}' needs the parameter '{name}'.")
    result = function(cmd, **arguments)
    settle_labels(cmd)
    return result
