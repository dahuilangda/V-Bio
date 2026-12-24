from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from typing import Any, Iterator

from .common import (
    BLANK_CHAIN, CHAIN_SELECTION, SOLVENT_RESN, STANDARD_AA, object_names, require_object, selection_names,
    validate_chain_spec,
)
from .framing import cut_in_front, face, frame
from .inspection import inspect_object
from .labels import forget_labels, place_labels, settle_labels
from .measuring import align_structures, find_contacts
from .palettes import PALETTES, YRB_CARBON, entity_color, register_palette
from .series import DEFAULT_SERIES, active, apply_series, stick_radius

STYLES = ("studio", "complex", "pocket", "interface", "confidence", "surface", "align")
COLORINGS = ("chain", "yrb")
HELPERS = ("lig", "pocket", "receptor", "binder", "interface", "binder_interface", "receptor_surface", "labels_leaders", "hbonds")
CONTACT_CUTOFF = 3.5
INTERFACE_REACH = 3.8
HOTSPOT_REACH = 4.0
FRAME_ROOM = 0.08
LABEL_ROOM = 0.25
_NON_NATURAL = f"byres (({CHAIN_SELECTION}) and name CA and not resn {'+'.join(sorted(STANDARD_AA))})"


def _polymer(obj: str) -> str:
    return f"({obj}) and ({CHAIN_SELECTION})"


def color_elements(cmd: Any, selection: str, carbon_color: str | None = None) -> None:
    if carbon_color:
        cmd.color(carbon_color, f"({selection}) and elem C")
    for symbol in ("N", "O", "S", "F", "Cl", "P"):
        cmd.color(f"element_{symbol.lower()}", f"({selection}) and elem {symbol}")


def _ligand_selection(info: dict[str, Any], obj: str, explicit: str | None) -> str:
    if explicit:
        text = explicit.strip()
        return f"({obj}) and resn {text}" if " " not in text else f"({obj}) and ({text})"
    if info["ligands"]:
        resns = "+".join(sorted({item["resn"] for item in info["ligands"]}))
        return f"({obj}) and resn {resns} and not polymer"
    return f"({obj}) and organic and not resn " + "+".join(sorted(SOLVENT_RESN))


def _sides(info: dict[str, Any], receptor: str | None, binder: str | None) -> tuple[str | None, str | None]:
    polymers = info["chains"]
    rec = validate_chain_spec(receptor) if receptor else None
    bnd = validate_chain_spec(binder) if binder else None
    if rec and bnd:
        if set(rec.split("+")) & set(bnd.split("+")):
            raise ValueError(f"Receptor ({rec}) and binder ({bnd}) share a chain.")
        return rec, bnd
    if len(polymers) >= 2:
        if rec or bnd:
            known = set((rec or bnd).split("+"))
            others = [chain["chain"] for chain in polymers if chain["chain"] not in known]
            if not others:
                raise ValueError(f"No chain left in '{info['object']}' besides {(rec or bnd)}.")
            return (rec, "+".join(others)) if rec else ("+".join(others), bnd)
        shortest = min(polymers, key=lambda chain: chain["residue_count"])["chain"]
        return "+".join(chain["chain"] for chain in polymers if chain["chain"] != shortest), shortest
    if len(polymers) == 1:
        return rec or polymers[0]["chain"], bnd
    return rec, bnd


def _chain_scope(target: str, chain: str, named: str) -> str:
    if chain != BLANK_CHAIN:
        return f"{target} and chain {chain}"
    return f"{target} and not chain {named}" if named else target


def _show_ligand(cmd: Any, selection: str, palette: str) -> None:
    if cmd.count_atoms(selection) == 0:
        return
    cmd.show("sticks", selection)
    cmd.set("stick_radius", stick_radius(cmd, "ligand"), selection)
    color_elements(cmd, selection, f"{palette}_ligand")


def _show_metals(cmd: Any, obj: str, palette: str) -> None:
    metals = f"({obj}) and metals"
    if cmd.count_atoms(metals) > 0:
        cmd.show("spheres", metals)
        cmd.color(f"{palette}_pocket", metals)


def _hide_solvent(cmd: Any, obj: str) -> None:
    cmd.hide("everything", f"({obj}) and resn {'+'.join(sorted(SOLVENT_RESN))}")
    cmd.hide("everything", f"({obj}) and hydro and (elem C extend 1)")


def _sequences(cmd: Any, obj: str) -> dict[str, str]:
    sequences: dict[str, str] = {}
    chain = None
    for line in cmd.get_fastastr(_polymer(obj)).splitlines():
        if line.startswith(">"):
            chain = line[len(obj) + 2:] or BLANK_CHAIN
            sequences.setdefault(chain, "")
        elif chain is not None:
            sequences[chain] += line.strip()
    return sequences


def _color_chains(cmd: Any, obj: str, palette: str, info: dict[str, Any]) -> None:
    sequences = _sequences(cmd, obj)
    named = "+".join(chain for chain in sequences if chain != BLANK_CHAIN)
    nucleic = {row["chain"] for row in info["chains"] if row["kind"] == "nucleic"}
    colors = PALETTES[palette]
    entities: dict[str, dict[str, int]] = {"chain": {}, "nucleic": {}}
    copies: Counter[tuple[str, int]] = Counter()
    for chain, sequence in sequences.items():
        group = "nucleic" if chain in nucleic and colors.get("nucleic") else "chain"
        indices = entities[group]
        index = indices.setdefault(sequence, len(indices))
        color = entity_color(palette, group, index, copies[group, index])
        copies[group, index] += 1
        cmd.color(color, _chain_scope(_polymer(obj), chain, named))


CYLINDER_THRESHOLD = 600


def present(cmd: Any, obj: str) -> dict[str, Any]:
    require_object(cmd, obj)
    palette = active(cmd)["palette"]
    register_palette(cmd, palette)
    cmd.dss(obj)
    info = inspect_object(cmd, obj)
    cmd.hide("everything", obj)
    if info["chains"]:
        cmd.show("cartoon", _polymer(obj))
        if active(cmd)["series"] == "atlas" and sum(c["residue_count"] for c in info["chains"]) >= CYLINDER_THRESHOLD:
            cmd.set("cartoon_cylindrical_helices", 2, obj)
            cmd.set("cartoon_helix_radius", 1.78, obj)
        _color_chains(cmd, obj, palette, info)
        non_natural = f"({obj}) and ({_NON_NATURAL})"
        if cmd.count_atoms(non_natural) > 0:
            cmd.show("sticks", non_natural)
            color_elements(cmd, non_natural, f"{palette}_non_natural")
    _show_ligand(cmd, _ligand_selection(info, obj, None), palette)
    _show_metals(cmd, obj, palette)
    _hide_solvent(cmd, obj)
    cmd.orient(obj)
    cmd.zoom(obj, 4)
    return {"style": "complex", "object": obj, "chains": len(info["chains"]), "ligands": len(info["ligands"])}


def _reset(cmd: Any, obj: str) -> None:
    cmd.unset("cartoon_cylindrical_helices", obj)
    cmd.unset("cartoon_helix_radius", obj)
    forget_labels(cmd, f"{obj}_labels")
    loaded = set(object_names(cmd)) | set(selection_names(cmd))
    if f"{obj}_pocket" in loaded or f"{obj}_binder" in loaded:
        cmd.unset("stick_radius", f"({obj})")
        cmd.unset("cartoon_color", _polymer(obj))
        cmd.unset("cartoon_transparency", _polymer(obj))
    for suffix in HELPERS:
        if f"{obj}_{suffix}" in loaded:
            cmd.delete(f"{obj}_{suffix}")


def _surface_object(cmd: Any, name: str, selection: str, palette: str, transparency: float | None = None) -> None:
    cmd.create(name, selection, zoom=0)
    cmd.show("surface", name)
    cmd.color(f"{palette}_surface", name)
    if transparency is not None:
        cmd.set("transparency", float(transparency), name)


def _contacts(cmd: Any, obj: str, first: str, second: str) -> int:
    return find_contacts(cmd, first, second, cutoff=CONTACT_CUTOFF, polar_only=True, show_name=f"{obj}_hbonds")["count"]


def _pocket(cmd: Any, obj: str, look: dict[str, Any], ligand: str | None, cutoff: float, cavity: bool, surface: float | None,
            labels: bool, label_limit: int) -> dict[str, Any]:
    palette = look["palette"]
    lig, pocket, surface_name = f"{obj}_lig", f"{obj}_pocket", f"{obj}_receptor_surface"
    cmd.select(lig, _ligand_selection(inspect_object(cmd, obj), obj, ligand))
    if cmd.count_atoms(lig) == 0:
        raise ValueError(f"Pocket style needs a ligand in '{obj}', but the ligand selection matched 0 atoms. Name it with --ligand.")
    cmd.select(pocket, f"byres ({_polymer(obj)} within {float(cutoff):.2f} of {lig})")
    cmd.hide("everything", obj)
    if cavity:
        _surface_object(cmd, surface_name, _polymer(obj), palette, surface)
    else:
        cmd.show("cartoon", _polymer(obj))
        cmd.color(f"{palette}_receptor", _polymer(obj))
        cmd.set("cartoon_color", f"{palette}_receptor", _polymer(obj))
        cmd.set("cartoon_transparency", look["context_transparency"], _polymer(obj))
    _show_ligand(cmd, lig, palette)
    cmd.show("sticks", f"{pocket} and not (name C+N+O)")
    if look["series"] == "atlas":
        backbone = f"({pocket} and polymer.protein and name N+O) within {CONTACT_CUTOFF} of ({lig} and elem N+O)"
        cmd.show("sticks", f"(byres ({backbone})) and name N+CA+C+O")
    cmd.set("stick_radius", stick_radius(cmd, "pocket"), pocket)
    color_elements(cmd, pocket, f"{palette}_pocket")
    contacts = _contacts(cmd, obj, lig, pocket)
    face(cmd, lig, pocket)
    frame(cmd, f"{lig} or {pocket}", LABEL_ROOM if labels else FRAME_ROOM)
    selections: dict[str, Any] = {"ligand": lig, "pocket": pocket}
    if cavity:
        selections["surface"] = surface_name
    result: dict[str, Any] = {"style": "pocket", "object": obj, "polar_contacts": contacts, "cutaway": cavity,
                              "selections": selections}
    if labels:
        result["labels"] = place_labels(cmd, pocket, partner=lig, avoid=f"{lig} or {pocket}", limit=label_limit,
                                        name=f"{obj}_labels", color=look["leader"] if look["series"] != "atlas" else None,
                                        ink=look["label_color"], cut=lig if cavity else None)
    elif cavity:
        cut_in_front(cmd, lig)
    return result


def _interface(cmd: Any, obj: str, look: dict[str, Any], receptor: str | None, binder: str | None, cutoff: float,
               surface: float | None, labels: bool, label_limit: int, hotspot: bool, side_chains: bool) -> dict[str, Any]:
    palette = look["palette"]
    info = inspect_object(cmd, obj)
    rec, bnd = _sides(info, receptor, binder)
    named = "+".join(chain["chain"] for chain in info["chains"] if chain["chain"] != BLANK_CHAIN)
    binder_selection = _chain_scope(_polymer(obj), bnd, named) if bnd else _ligand_selection(info, obj, None)
    if not rec or cmd.count_atoms(binder_selection) == 0:
        raise ValueError(
            f"Interface style needs a receptor chain and a binder chain or ligand in '{obj}'. "
            "Name them with --receptor and --binder."
        )
    receptor_name, binder_name = f"{obj}_receptor", f"{obj}_binder"
    interface_rec, interface_bnd = f"{obj}_interface", f"{obj}_binder_interface"
    surface_name = f"{obj}_receptor_surface"
    cmd.hide("everything", obj)
    cmd.select(binder_name, binder_selection)
    chains = rec.split("+")
    if receptor is None:
        near = float(cutoff) + 2.0
        touching = [chain for chain in chains
                    if cmd.count_atoms(f"({_chain_scope(_polymer(obj), chain, named)}) within {near:.2f} of ({binder_name})") > 0]
        chains = touching or chains
    cmd.select(receptor_name, " or ".join(_chain_scope(_polymer(obj), chain, named) for chain in chains))
    cmd.select(interface_rec, f"byres ({receptor_name} within {float(cutoff):.2f} of {binder_name})")
    _surface_object(cmd, surface_name, receptor_name, palette, surface)
    if hotspot:
        cmd.color(f"{palette}_hotspot", f"{surface_name} within {HOTSPOT_REACH:.1f} of {binder_name}")
    selections: dict[str, Any] = {"receptor": receptor_name, "binder": binder_name, "interface": interface_rec,
                                  "surface": surface_name}
    polymer_binder = cmd.count_atoms(f"{binder_name} and ({CHAIN_SELECTION})") > 0
    if polymer_binder:
        cmd.show("cartoon", binder_name)
        cmd.color(f"{palette}_binder", binder_name)
        cmd.select(interface_bnd, f"byres ({binder_name} within {INTERFACE_REACH} of {interface_rec})")
        if cmd.count_atoms(interface_bnd) > 0:
            if side_chains:
                cmd.show("sticks", f"{interface_bnd} and not (name C+N+O)")
                cmd.set("stick_radius", stick_radius(cmd, "interface"), interface_bnd)
                color_elements(cmd, interface_bnd, f"{palette}_binder")
            selections["binder_interface"] = interface_bnd
    else:
        _show_ligand(cmd, binder_name, palette)
    contacts = _contacts(cmd, obj, binder_name, interface_rec)
    face(cmd, binder_name, interface_rec)
    frame(cmd, f"{binder_name} or {interface_rec}", LABEL_ROOM if labels else FRAME_ROOM)
    result: dict[str, Any] = {"style": "interface", "object": obj, "polar_contacts": contacts, "selections": selections}
    if labels and polymer_binder and cmd.count_atoms(interface_bnd) > 0:
        result["labels"] = place_labels(cmd, interface_bnd, partner=interface_rec, avoid=f"{binder_name} or {interface_rec}",
                                        limit=label_limit, name=f"{obj}_labels",
                                        color=look["leader"] if look["series"] != "atlas" else None, ink=f"{palette}_binder")
    return result


def _confidence(cmd: Any, obj: str, palette: str, scale: str) -> dict[str, Any]:
    info = inspect_object(cmd, obj)
    low, high = info["bfactor_range"]
    if low is None or high is None or (low == 0.0 and high == 0.0):
        raise ValueError(f"Object '{obj}' has no non-zero B-factor / pLDDT values to color.")
    if scale == "0-1":
        t90, t70, t50 = 0.90, 0.70, 0.50
    elif scale == "0-100":
        t90, t70, t50 = 90.0, 70.0, 50.0
    elif scale == "auto":
        if low < 0.0 or high > 100.5:
            raise ValueError(
                f"B-factor range [{low}, {high}] is outside pLDDT bounds. Pass --scale 0-100 or 0-1 explicitly if intended."
            )
        t90, t70, t50 = (0.90, 0.70, 0.50) if high <= 1.05 else (90.0, 70.0, 50.0)
    else:
        raise ValueError(f"Unsupported scale '{scale}'. Use auto, 0-1, or 0-100.")
    cmd.hide("everything", obj)
    cmd.show("cartoon", _polymer(obj))
    cmd.color("confidence_0", _polymer(obj))
    for threshold, band in ((t50, "50"), (t70, "70"), (t90, "90")):
        cmd.color(f"confidence_{band}", f"{_polymer(obj)} and b > {threshold}")
    _show_ligand(cmd, _ligand_selection(info, obj, None), palette)
    _show_metals(cmd, obj, palette)
    cmd.orient(obj)
    cmd.zoom(obj, 4)
    return {"style": "confidence", "object": obj, "thresholds": [t50, t70, t90], "bfactor_range": [low, high]}


def _surface(cmd: Any, obj: str, palette: str, transparency: float | None, color_by: str) -> dict[str, Any]:
    cmd.hide("everything", obj)
    cmd.show("surface", _polymer(obj))
    info = inspect_object(cmd, obj)
    if color_by == "yrb":
        cmd.color("white", _polymer(obj))
        cmd.color(YRB_CARBON, f"{_polymer(obj)} and elem C and not (neighbor (elem N+O))")
        cmd.color("element_o", f"{_polymer(obj)} and ((resn ASP and name OD1+OD2) or (resn GLU and name OE1+OE2))")
        cmd.color("element_n", f"{_polymer(obj)} and ((resn ARG and name NH1+NH2+NE) or (resn LYS and name NZ))")
    else:
        _color_chains(cmd, obj, palette, info)
    if transparency is not None:
        cmd.set("transparency", float(transparency), _polymer(obj))
    _show_ligand(cmd, _ligand_selection(info, obj, None), palette)
    _show_metals(cmd, obj, palette)
    cmd.orient(obj)
    cmd.zoom(obj, 4)
    return {"style": "surface", "object": obj, "color_by": color_by}


def _align(cmd: Any, mobile: str, target: str, look: dict[str, Any], method: str) -> dict[str, Any]:
    palette = look["palette"]
    for obj in (mobile, target):
        cmd.dss(obj)
        cmd.hide("everything", obj)
        _hide_solvent(cmd, obj)
    cmd.show("cartoon", _polymer(target))
    cmd.color(f"{palette}_pocket", _polymer(target))
    cmd.set("cartoon_transparency", look["context_transparency"], _polymer(target))
    cmd.show("cartoon", _polymer(mobile))
    info = inspect_object(cmd, mobile)
    _color_chains(cmd, mobile, palette, info)
    _show_ligand(cmd, _ligand_selection(info, mobile, None), palette)
    stats = align_structures(cmd, mobile, target, method=method)
    cmd.orient(f"({mobile}) or ({target})")
    cmd.zoom(f"({mobile}) or ({target})", 4)
    return stats


@contextmanager
def _preserve_view(cmd: Any, enabled: bool) -> Iterator[None]:
    view = cmd.get_view() if enabled else None
    try:
        yield
    finally:
        if view is not None:
            cmd.set_view(view)
            settle_labels(cmd)


def style_object(cmd: Any, style: str, object: str | None = None, target: str | None = None, align_method: str = "align",
                 series: str = DEFAULT_SERIES, palette: str | None = None, transparent: bool = False,
                 surface: float | None = None, cavity: bool = False, ligand: str | None = None, receptor: str | None = None,
                 binder: str | None = None, cutoff: float = 4.5, labels: bool = False, label_limit: int = 8,
                 scale: str = "auto", color_by: str = "chain", hotspot: bool = False, side_chains: bool = False,
                 keep_view: bool = False) -> dict[str, Any]:
    if style not in STYLES:
        raise ValueError(f"Unknown style '{style}'. Choose one of: {', '.join(STYLES)}.")
    if color_by not in COLORINGS:
        raise ValueError(f"Unknown surface coloring '{color_by}'. Choose one of: {', '.join(COLORINGS)}.")
    detail = style == "pocket" or (style == "interface" and side_chains)
    look = apply_series(cmd, series, palette=palette, transparent=transparent, detail=detail)
    if style == "studio":
        return look
    with _preserve_view(cmd, keep_view):
        if style == "align":
            if not object or not target:
                raise ValueError("style align requires a mobile object and --target.")
            require_object(cmd, object)
            require_object(cmd, target)
            _reset(cmd, object)
            _reset(cmd, target)
            result = _align(cmd, object, target, look, align_method)
        else:
            if not object:
                raise ValueError(f"style {style} requires an object name.")
            require_object(cmd, object)
            _reset(cmd, object)
            cmd.dss(object)
            if style == "complex":
                result = present(cmd, object)
                if surface is not None:
                    cmd.show("surface", _polymer(object))
                    cmd.set("transparency", float(surface), _polymer(object))
            elif style == "pocket":
                result = _pocket(cmd, object, look, ligand, cutoff, cavity, surface, labels, label_limit)
            elif style == "interface":
                result = _interface(cmd, object, look, receptor, binder, cutoff, surface, labels, label_limit, hotspot, side_chains)
            elif style == "confidence":
                result = _confidence(cmd, object, look["palette"], scale)
            else:
                result = _surface(cmd, object, look["palette"], surface, color_by)
    result.update(series=series, palette=look["palette"])
    return result
