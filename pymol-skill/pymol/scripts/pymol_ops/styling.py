from __future__ import annotations

from typing import Any

from .common import CHAIN_SELECTION, SOLVENT_RESN, require_object, validate_chain_spec
from .loading import inspect_object
from .measuring import align_structures, find_contacts

LAYOUTS: dict[str, tuple[int, int, int]] = {
    "single": (1051, 840, 300),
    "one-half": (1417, 1063, 300),
    "wide": (2161, 1440, 300),
    "square": (1800, 1800, 300),
    "tall": (1440, 2000, 300),
    "hd": (2400, 1800, 300),
}

PALETTES: dict[str, dict[str, Any]] = {
    "nature": {
        "receptor_muted": "0xC7D0D8",
        "pocket_carbon": "0x7F8F9F",
        "ligand_carbon": "0xE64B35",
        "peptide_accent": "0x00A087",
        "non_natural": "0xF39B7F",
        "hbond": "0x36495E",
        "chains": [
            "0x3C5488", "0x00A087", "0xE64B35", "0x4DBBD5",
            "0xF39B7F", "0x8491B4", "0x91D1C2", "0xB09C85",
        ],
    },
    "cell": {
        "receptor_muted": "0xCBD2D9",
        "pocket_carbon": "0x85909B",
        "ligand_carbon": "0xD96B52",
        "peptide_accent": "0x5B8DB8",
        "non_natural": "0xE0B05C",
        "hbond": "0x3B4B59",
        "chains": [
            "0x5B8DB8", "0xD96B52", "0x6BA38B", "0xE0B05C",
            "0x9B7BB5", "0x7FA6C9", "0xC98D7A", "0x92A89C",
        ],
    },
    "science": {
        "receptor_muted": "0xC8D1D9",
        "pocket_carbon": "0x7B8894",
        "ligand_carbon": "0xE07A38",
        "peptide_accent": "0x2E6B9E",
        "non_natural": "0xD9AE38",
        "hbond": "0x2F4154",
        "chains": [
            "0x2E6B9E", "0xE07A38", "0x3D8B68", "0x8C5383",
            "0xD9AE38", "0x5E9AC2", "0xC45B4D", "0x70A88C",
        ],
    },
    "okabe-ito": {
        "receptor_muted": "0xCED4DA",
        "pocket_carbon": "0x7C8792",
        "ligand_carbon": "0xD55E00",
        "peptide_accent": "0x0072B2",
        "non_natural": "0xE69F00",
        "hbond": "0x344454",
        "chains": [
            "0x0072B2", "0xE69F00", "0x009E73", "0xD55E00",
            "0x56B4E9", "0xCC79A7", "0xF0E442", "0x7F8C8D",
        ],
    },
    "monochrome": {
        "receptor_muted": "0xD0D7DE",
        "pocket_carbon": "0x8C96A0",
        "ligand_carbon": "0x1F6E6C",
        "peptide_accent": "0xC84B31",
        "non_natural": "0xD99A2B",
        "hbond": "0x2F3E4E",
        "chains": [
            "0xC8D1D9", "0x1F6E6C", "0xC84B31", "0x6E8296",
            "0x94A3B3", "0xB3BEC9",
        ],
    },
}


def _hex_rgb(code: str) -> list[float]:
    raw = code[2:] if code.startswith("0x") else code.lstrip("#")
    return [round(int(raw[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4)]


def register_palette(cmd: Any, palette_name: str) -> dict[str, Any]:
    if palette_name not in PALETTES:
        raise ValueError(f"Unknown palette '{palette_name}'. Available: {', '.join(PALETTES)}.")
    pal = PALETTES[palette_name]
    for key in ("receptor_muted", "pocket_carbon", "ligand_carbon", "peptide_accent", "non_natural", "hbond"):
        cmd.set_color(f"pub_{key}", _hex_rgb(pal[key]))
    for idx, code in enumerate(pal["chains"], start=1):
        cmd.set_color(f"pub_chain_{idx}", _hex_rgb(code))
    cmd.set_color("plddt_vhigh", [0.000, 0.325, 0.839])
    cmd.set_color("plddt_conf", [0.396, 0.796, 0.953])
    cmd.set_color("plddt_low", [1.000, 0.859, 0.075])
    cmd.set_color("plddt_vlow", [1.000, 0.490, 0.271])
    cmd.set_color("pub_ref_gray", [0.745, 0.780, 0.816])
    cmd.set_color("pub_elem_n", [0.188, 0.357, 0.780])
    cmd.set_color("pub_elem_o", [0.839, 0.271, 0.271])
    cmd.set_color("pub_elem_s", [0.851, 0.702, 0.220])
    cmd.set_color("pub_elem_f", [0.400, 0.761, 0.647])
    cmd.set_color("pub_elem_cl", [0.180, 0.620, 0.357])
    cmd.set_color("pub_elem_p", [0.902, 0.541, 0.180])
    return pal


def color_elements(cmd: Any, selection: str, carbon_color: str | None = None) -> None:
    if carbon_color:
        cmd.color(carbon_color, f"({selection}) and elem C")
    cmd.color("pub_elem_n", f"({selection}) and elem N")
    cmd.color("pub_elem_o", f"({selection}) and elem O")
    cmd.color("pub_elem_s", f"({selection}) and elem S")
    cmd.color("pub_elem_f", f"({selection}) and elem F")
    cmd.color("pub_elem_cl", f"({selection}) and elem Cl")
    cmd.color("pub_elem_p", f"({selection}) and elem P")


def _chain_scope(obj: str) -> str:
    return f"({obj}) and ({CHAIN_SELECTION})"


def apply_studio(cmd: Any, mode: str = "standard", transparent: bool = False) -> dict[str, Any]:
    cmd.bg_color("white")
    cmd.set("ray_opaque_background", 0 if transparent else 1)
    cmd.set("orthoscopic", 1)
    cmd.set("depth_cue", 0)
    cmd.set("antialias", 2)
    cmd.set("cartoon_fancy_helices", 1)
    cmd.set("cartoon_smooth_loops", 1)
    cmd.set("cartoon_discrete_colors", 1)
    cmd.set("cartoon_sampling", 14)
    cmd.set("cartoon_loop_radius", 0.22)
    cmd.set("cartoon_oval_width", 0.22)
    cmd.set("cartoon_highlight_color", "0xE3E7ED")
    cmd.set("cartoon_side_chain_helper", 1)
    cmd.set("stick_radius", 0.16)
    cmd.set("stick_h_scale", 1.0)
    cmd.set("valence", 1)
    cmd.set("surface_quality", 2)
    cmd.set("transparency_mode", 2)
    cmd.set("label_font_id", 7)
    cmd.set("label_size", 15)
    cmd.set("label_color", "0x1F2933")
    cmd.set("label_outline_color", "white")
    cmd.set("label_shadow_mode", 0)

    if mode == "silhouette":
        cmd.set("ray_trace_mode", 1)
        cmd.set("ray_trace_color", "0x2B2F36")
        cmd.set("ray_trace_gain", 0.12)
        cmd.set("ray_shadow", 0)
        cmd.set("ambient", 0.58)
        cmd.set("direct", 0.45)
        cmd.set("specular", 0.05)
        cmd.set("light_count", 4)
    elif mode == "surface":
        cmd.set("ray_trace_mode", 1)
        cmd.set("ray_trace_color", "0x45505C")
        cmd.set("ray_trace_gain", 0.08)
        cmd.set("ray_shadow", 1)
        cmd.set("ray_shadow_decay_factor", 0.10)
        cmd.set("ray_shadow_decay_range", 2.0)
        cmd.set("ambient", 0.44)
        cmd.set("direct", 0.55)
        cmd.set("specular", 0.15)
        cmd.set("shininess", 12)
        cmd.set("light_count", 6)
    elif mode == "standard":
        cmd.set("ray_trace_mode", 1)
        cmd.set("ray_trace_color", "0x333B44")
        cmd.set("ray_trace_gain", 0.10)
        cmd.set("ray_shadow", 1)
        cmd.set("ray_shadow_decay_factor", 0.12)
        cmd.set("ray_shadow_decay_range", 2.0)
        cmd.set("ambient", 0.38)
        cmd.set("direct", 0.60)
        cmd.set("specular", 0.22)
        cmd.set("shininess", 15)
        cmd.set("light_count", 4)
    else:
        raise ValueError(f"Unknown studio mode '{mode}'. Use standard, surface, or silhouette.")
    return {"style": "studio", "mode": mode, "transparent": transparent}


def _resolve_ligand_sel(info: dict[str, Any], obj: str, explicit: str | None) -> str:
    if explicit:
        text = explicit.strip()
        if " " not in text:
            return f"({obj}) and resn {text}"
        return f"({obj}) and ({text})"
    if info["ligands"]:
        resns = "+".join(sorted({item["resn"] for item in info["ligands"]}))
        return f"({obj}) and resn {resns} and not polymer"
    return f"({obj}) and organic and not resn " + "+".join(sorted(SOLVENT_RESN))


def _resolve_receptor_binder(info: dict[str, Any], receptor: str | None, binder: str | None) -> tuple[str | None, str | None]:
    poly = info["chains"]
    rec = validate_chain_spec(receptor) if receptor else None
    bnd = validate_chain_spec(binder) if binder else None
    if rec and bnd:
        if set(rec.split("+")) & set(bnd.split("+")):
            raise ValueError(f"Receptor ({rec}) and binder ({bnd}) share a chain.")
        return rec, bnd
    if len(poly) >= 2:
        if rec and not bnd:
            others = [c["chain"] for c in poly if c["chain"] not in set(rec.split("+"))]
            if not others:
                raise ValueError(f"No remaining chain left for binder after receptor '{rec}'.")
            return rec, "+".join(others)
        if bnd and not rec:
            others = [c["chain"] for c in poly if c["chain"] not in set(bnd.split("+"))]
            if not others:
                raise ValueError(f"No remaining chain left for receptor after binder '{bnd}'.")
            return "+".join(others), bnd
        by_len = sorted(poly, key=lambda c: c["residue_count"])
        chosen_bnd = by_len[0]["chain"]
        chosen_rec = "+".join(c["chain"] for c in poly if c["chain"] != chosen_bnd)
        return chosen_rec, chosen_bnd
    if len(poly) == 1:
        return rec or poly[0]["chain"], bnd
    return rec, bnd


def apply_style(
    cmd: Any,
    style: str,
    obj: str,
    *,
    palette: str = "nature",
    transparent: bool = False,
    surface: float | None = None,
    cavity: bool = False,
    ligand: str | None = None,
    receptor: str | None = None,
    binder: str | None = None,
    cutoff: float = 4.5,
    labels: bool = False,
    plddt_scale: str = "auto",
    color_by: str = "chain",
) -> dict[str, Any]:
    require_object(cmd, obj)
    pal = register_palette(cmd, palette)
    studio_mode = "silhouette" if style == "silhouette" else "surface" if style == "surface" else "standard"
    apply_studio(cmd, mode=studio_mode, transparent=transparent)
    cmd.dss(obj)
    info = inspect_object(cmd, obj)
    lig_sel = _resolve_ligand_sel(info, obj, ligand)
    chain_count = len(pal["chains"])
    chain = _chain_scope(obj)
    lig_name, pocket_name, surf_name = f"{obj}_lig", f"{obj}_pocket", f"{obj}_surf"

    cmd.hide("everything", obj)

    if not info["chains"] and info["ligands"]:
        cmd.show("sticks", f"({obj}) and not solvent")
        cmd.set("stick_radius", 0.20, obj)
        color_elements(cmd, f"({obj}) and not solvent", "pub_ligand_carbon")
        cmd.orient(lig_sel)
        cmd.zoom(lig_sel, 3)
        return {"style": style, "object": obj, "mode": "ligand_only"}

    if style in ("complex", "silhouette"):
        cmd.show("cartoon", chain)
        for idx, ch in enumerate(info["chains"]):
            cmd.color(f"pub_chain_{(idx % chain_count) + 1}", f"{chain} and chain {ch['chain']}")
        if surface is not None:
            cmd.show("surface", chain)
            cmd.set("transparency", float(surface), chain)
        if cmd.count_atoms(lig_sel) > 0:
            cmd.show("sticks", lig_sel)
            cmd.set("stick_radius", 0.20, lig_sel)
            color_elements(cmd, lig_sel, "pub_ligand_carbon")
        metal_sel = f"({obj}) and metals"
        if cmd.count_atoms(metal_sel) > 0:
            cmd.show("spheres", metal_sel)
            cmd.set("sphere_scale", 0.45, metal_sel)
        cmd.orient(obj)
        cmd.zoom(obj, 4)

    elif style == "pocket":
        if cmd.count_atoms(lig_sel) == 0:
            raise ValueError(f"Pocket style requires a ligand in '{obj}', but '{lig_sel}' matched 0 atoms. Name it with --ligand.")
        cmd.select(lig_name, lig_sel)
        cmd.select(pocket_name, f"byres ({chain} within {float(cutoff):.2f} of {lig_name})")
        cmd.show("cartoon", chain)
        cmd.color("pub_receptor_muted", chain)
        cmd.set("cartoon_transparency", 0.62, chain)
        cmd.show("sticks", lig_name)
        cmd.set("stick_radius", 0.20, lig_name)
        color_elements(cmd, lig_name, "pub_ligand_carbon")
        cmd.show("sticks", pocket_name)
        cmd.set("stick_radius", 0.15, pocket_name)
        color_elements(cmd, pocket_name, "pub_pocket_carbon")
        contacts = find_contacts(cmd, lig_name, pocket_name, cutoff=3.5, polar_only=True, show_name=f"{obj}_hbonds", color=pal["hbond"])
        if cavity:
            cmd.create(surf_name, chain)
            cmd.hide("everything", surf_name)
            cmd.show("surface", surf_name)
            cmd.set("surface_cavity_mode", 2, surf_name)
            cmd.color("pub_receptor_muted", surf_name)
            cmd.set("transparency", float(surface if surface is not None else 0.72), surf_name)
        if labels:
            cmd.label(f"({pocket_name}) and name CA", '"%s%s" % (resn.capitalize(), resi)')
            cmd.set("label_position", [0, 0, 1.8])
        cmd.orient(lig_name)
        cmd.zoom(f"{lig_name} or {pocket_name}", 3)
        _hide_nonpolar_hydrogens(cmd, obj)
        return {
            "style": style, "object": obj, "polar_contacts": contacts["count"],
            "selections": {"ligand": lig_name, "pocket": pocket_name},
        }

    elif style == "plddt":
        b_min, b_max = info["bfactor_range"]
        if b_min is None or b_max is None or (b_min == 0.0 and b_max == 0.0):
            raise ValueError(f"Object '{obj}' has no non-zero B-factor / pLDDT values to color.")
        if plddt_scale == "0-1":
            t90, t70, t50 = 0.90, 0.70, 0.50
        elif plddt_scale == "0-100":
            t90, t70, t50 = 90.0, 70.0, 50.0
        elif plddt_scale == "auto":
            if b_min < 0.0 or b_max > 100.5:
                raise ValueError(
                    f"B-factor range [{b_min}, {b_max}] is outside pLDDT bounds. Pass --scale 0-100 or 0-1 explicitly if intended."
                )
            t90, t70, t50 = (0.90, 0.70, 0.50) if b_max <= 1.05 else (90.0, 70.0, 50.0)
        else:
            raise ValueError(f"Unsupported plddt_scale '{plddt_scale}'. Use auto, 0-1, or 0-100.")
        cmd.show("cartoon", chain)
        cmd.color("plddt_vlow", chain)
        cmd.color("plddt_low", f"{chain} and b > {t50}")
        cmd.color("plddt_conf", f"{chain} and b > {t70}")
        cmd.color("plddt_vhigh", f"{chain} and b > {t90}")
        if cmd.count_atoms(lig_sel) > 0:
            cmd.show("sticks", lig_sel)
            cmd.set("stick_radius", 0.20, lig_sel)
        cmd.orient(obj)
        cmd.zoom(obj, 4)
        return {"style": style, "object": obj, "thresholds": [t50, t70, t90], "bfactor_range": [b_min, b_max]}

    elif style == "peptide":
        rec, bnd = _resolve_receptor_binder(info, receptor, binder)
        cmd.show("cartoon", chain)
        names: dict[str, str] = {}
        if rec:
            names["receptor"] = f"{obj}_receptor"
            cmd.select(names["receptor"], f"{chain} and chain {rec}")
            cmd.color("pub_receptor_muted", names["receptor"])
            cmd.show("surface", names["receptor"])
            cmd.set("transparency", float(surface if surface is not None else 0.65), names["receptor"])
        if bnd:
            names["peptide"] = f"{obj}_peptide"
            cmd.select(names["peptide"], f"{chain} and chain {bnd}")
            cmd.color("pub_peptide_accent", names["peptide"])
            cmd.set("cartoon_tube_radius", 0.32, names["peptide"])
            cmd.show("sticks", f"{names['peptide']} and not (name C+O+N and not resn PRO)")
            cmd.set("stick_radius", 0.14, names["peptide"])
            color_elements(cmd, names["peptide"], "pub_peptide_accent")
            bnd_set = set(bnd.split("+"))
            non_nat = sorted({rn for c in info["chains"] if c["chain"] in bnd_set for rn in c["non_natural"]})
            if non_nat:
                names["non_natural"] = f"{obj}_non_natural"
                cmd.select(names["non_natural"], f"{names['peptide']} and resn {'+'.join(non_nat)}")
                cmd.show("sticks", names["non_natural"])
                cmd.set("stick_radius", 0.20, names["non_natural"])
                color_elements(cmd, names["non_natural"], "pub_non_natural")
            if rec:
                names["interface"] = f"{obj}_interface"
                cmd.select(names["interface"], f"byres ({names['receptor']} within {float(cutoff):.2f} of {names['peptide']})")
                cmd.show("sticks", names["interface"])
                cmd.set("stick_radius", 0.14, names["interface"])
                color_elements(cmd, names["interface"], "pub_pocket_carbon")
                find_contacts(cmd, names["peptide"], names["interface"], cutoff=3.5, polar_only=True,
                              show_name=f"{obj}_hbonds", color=pal["hbond"])
                if labels:
                    cmd.label(f"({names['interface']} or {names['peptide']}) and name CA", '"%s%s" % (resn.capitalize(), resi)')
            cmd.orient(names["peptide"])
            cmd.zoom(names["peptide"], 6)
        else:
            cmd.color("pub_peptide_accent", chain)
            cmd.orient(obj)
            cmd.zoom(obj, 4)

    elif style == "surface":
        cmd.show("surface", chain)
        if color_by == "yrb":
            cmd.color("white", chain)
            cmd.color("0xF2D16B", f"{chain} and elem C and not (neighbor (elem N+O))")
            cmd.color("pub_elem_o", f"{chain} and ((resn ASP and name OD1+OD2) or (resn GLU and name OE1+OE2))")
            cmd.color("pub_elem_n", f"{chain} and ((resn ARG and name NH1+NH2+NE) or (resn LYS and name NZ))")
        else:
            for idx, ch in enumerate(info["chains"]):
                cmd.color(f"pub_chain_{(idx % chain_count) + 1}", f"{chain} and chain {ch['chain']}")
        if surface is not None:
            cmd.set("transparency", float(surface), chain)
        if cmd.count_atoms(lig_sel) > 0:
            cmd.show("sticks", lig_sel)
            cmd.set("stick_radius", 0.20, lig_sel)
            color_elements(cmd, lig_sel, "pub_ligand_carbon")
        cmd.orient(obj)
        cmd.zoom(obj, 4)
    else:
        raise ValueError(f"Unknown style '{style}'. Use complex, pocket, plddt, peptide, surface, or silhouette.")

    _hide_nonpolar_hydrogens(cmd, obj)
    return {"style": style, "object": obj, "palette": palette}


def _hide_nonpolar_hydrogens(cmd: Any, obj: str) -> None:
    cmd.hide("everything", f"({obj}) and hydro and (elem C extend 1)")


def style_alignment(
    cmd: Any,
    mobile: str,
    target: str,
    *,
    method: str = "align",
    palette: str = "nature",
    transparent: bool = False,
) -> dict[str, Any]:
    register_palette(cmd, palette)
    apply_studio(cmd, mode="standard", transparent=transparent)
    for obj in (mobile, target):
        cmd.dss(obj)
        cmd.hide("everything", obj)
    cmd.show("cartoon", _chain_scope(target))
    cmd.color("pub_ref_gray", _chain_scope(target))
    cmd.set("cartoon_transparency", 0.35, _chain_scope(target))
    cmd.show("cartoon", _chain_scope(mobile))
    cmd.color("pub_chain_1", _chain_scope(mobile))
    info = inspect_object(cmd, mobile)
    lig_sel = _resolve_ligand_sel(info, mobile, None)
    if cmd.count_atoms(lig_sel) > 0:
        cmd.show("sticks", lig_sel)
        cmd.set("stick_radius", 0.20, lig_sel)
        color_elements(cmd, lig_sel, "pub_ligand_carbon")
    stats = align_structures(cmd, mobile, target, method=method)
    cmd.orient(f"({mobile}) or ({target})")
    cmd.zoom(f"({mobile}) or ({target})", 4)
    for obj in (mobile, target):
        _hide_nonpolar_hydrogens(cmd, obj)
    return stats


def style_object(cmd: Any, style: str, object: str | None = None, target: str | None = None, align_method: str = "align",
                 palette: str = "nature", studio_mode: str = "standard", transparent: bool = False, surface: float | None = None,
                 cavity: bool = False, ligand: str | None = None, receptor: str | None = None, binder: str | None = None,
                 cutoff: float = 4.5, labels: bool = False, plddt_scale: str = "auto", color_by: str = "chain") -> dict[str, Any]:
    if style == "studio":
        return apply_studio(cmd, mode=studio_mode, transparent=transparent)
    if style == "align":
        if not object or not target:
            raise ValueError("style align requires a mobile object and --target.")
        return style_alignment(cmd, object, target, method=align_method, palette=palette, transparent=transparent)
    if not object:
        raise ValueError(f"style {style} requires an object name.")
    return apply_style(
        cmd, style, object, palette=palette, transparent=transparent, surface=surface, cavity=cavity, ligand=ligand,
        receptor=receptor, binder=binder, cutoff=cutoff, labels=labels, plddt_scale=plddt_scale, color_by=color_by,
    )
