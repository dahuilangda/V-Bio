from __future__ import annotations

import contextlib
import io
import json
import math
import os
import re
import zipfile
from pathlib import Path
from typing import Any

STANDARD_AA = frozenset({
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE",
    "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL",
    "MSE", "HID", "HIE", "HIP", "CYX", "ASH", "GLH",
})
NUCLEIC_RESN = frozenset({"A", "C", "G", "U", "DA", "DC", "DG", "DT", "DI", "PSU"})
SOLVENT_RESN = frozenset({"HOH", "WAT", "DOD", "SOL"})
CRYSTALLIZATION_ADDITIVES = frozenset({
    "SO4", "PO4", "GOL", "EDO", "PEG", "DMS", "DMSO", "ACE", "NME", "NH2",
    "ACT", "MES", "TRS", "MPD", "BME", "CIT", "FMT", "PG4", "EPE", "CL", "NA", "K",
})
METAL_IONS = frozenset({"MG", "ZN", "FE", "FE2", "CA", "MN", "CU", "CO", "NI", "CD", "HG"})
EXCLUDED_LIGAND_RESN = SOLVENT_RESN | CRYSTALLIZATION_ADDITIVES | METAL_IONS
STRUCTURE_EXTS = frozenset({".cif", ".mmcif", ".pdb", ".sdf", ".mol2", ".mol"})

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

STATE_FILE_ENV = "PYMOL_CTL_STATE_FILE"
DEFAULT_STATE_FILE = Path(".pymol-session") / "state.json"


def resolve_state_file(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    configured = os.environ.get(STATE_FILE_ENV, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.cwd() / DEFAULT_STATE_FILE).resolve()


_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_]+")
_CHAIN_SPEC_RE = re.compile(r"^[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*$")
_RESERVED_OBJECT_NAMES = frozenset({
    "all", "and", "around", "bycalpha", "bychain", "bymol", "byobject", "byres", "byseg", "center",
    "expand", "extend", "guide", "hetatm", "hydro", "in", "like", "none", "not", "or", "rep",
    "state", "visible", "within", "alt", "chain", "elem", "first", "het", "id", "last", "model",
    "name", "q", "resi", "resn", "segi", "b", "x", "y", "z",
})


def _hex_rgb(code: str) -> list[float]:
    raw = code[2:] if code.startswith("0x") else code.lstrip("#")
    return [round(int(raw[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4)]


def _sanitize_object_name(raw: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", raw.strip()).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"obj_{cleaned or 'model'}"
    if cleaned.lower() in _RESERVED_OBJECT_NAMES:
        cleaned = f"{cleaned}_obj"
    return cleaned[:64]


def _validate_chain_spec(spec: str) -> str:
    text = spec.strip()
    if not _CHAIN_SPEC_RE.match(text):
        raise ValueError(f"Invalid chain specification: {spec}")
    return text


_NON_STRUCTURE_TOKENS = (
    "custom_residue", "custom_ccd", "components.cif", "ccd", "residue_def", "topology", "constraint",
    "template", "input", "params", "metadata", "manifest",
)


def _is_structure_member(name: str) -> bool:
    base = Path(name).name.lower()
    return not any(token in base for token in _NON_STRUCTURE_TOKENS) and "__MACOSX" not in name


def _score_member(name: str, preferred: str = "") -> tuple[int, int, str]:
    base = Path(name).name.lower()
    if preferred and base == preferred.lower():
        return (0, len(name), name)
    if any(tok in base for tok in ("sample_0.", "model_0.", "rank_1", "rank_001", "best")):
        return (1, len(name), name)
    if any(tok in base for tok in ("sample_", "model_", "prediction", "complex", "dock", "pose")):
        return (2, len(name), name)
    return (3, len(name), name)


def _extract_archive(
    archive_path: Path,
    dest_dir: Path,
    member: str | None = None,
) -> tuple[Path, dict[str, Any], list[Path]]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    metadata: dict[str, Any] = {}
    templates: list[Path] = []
    with zipfile.ZipFile(archive_path) as outer:
        names = outer.namelist()
        if "workspace.json" in names:
            if "results.zip" not in names:
                raise ValueError(f"Workspace archive {archive_path.name} is missing results.zip.")
            manifest = json.loads(outer.read("workspace.json"))
            task = manifest.get("task") if isinstance(manifest.get("task"), dict) else {}
            metadata = {
                "workflow": manifest.get("workflow"),
                "backend": task.get("backend"),
                "structure_name": task.get("structure_name") or "",
                "name": task.get("name") or "",
            }
            for item in sorted(names):
                if item.startswith("evidence/template_") and Path(item).suffix.lower() in (".pdb", ".cif", ".mmcif"):
                    tpl = dest_dir / Path(item).name
                    tpl.write_bytes(outer.read(item))
                    templates.append(tpl)
            inner = dest_dir / "results.zip"
            inner.write_bytes(outer.read("results.zip"))
            source_zip = inner
        else:
            source_zip = archive_path

    preferred = str(metadata.get("structure_name") or "").strip()
    with zipfile.ZipFile(source_zip) as zf:
        candidates = [
            n for n in zf.namelist()
            if not n.endswith("/") and Path(n).suffix.lower() in STRUCTURE_EXTS and _is_structure_member(n)
        ]
        if not candidates:
            raise ValueError(f"No structure files found in {archive_path.name}.")
        if member:
            matches = [n for n in candidates if n == member or Path(n).name == member]
            if not matches:
                raise ValueError(f"Member '{member}' not found in {archive_path.name}.")
            chosen = matches[0]
        else:
            chosen = sorted(candidates, key=lambda n: _score_member(n, preferred))[0]
        extracted = dest_dir / Path(chosen).name
        extracted.write_bytes(zf.read(chosen))
    return extracted, metadata, templates


def _additive_exclusion_expr() -> str:
    return "not resn " + "+".join(sorted(EXCLUDED_LIGAND_RESN))


def _register_palette(cmd: Any, palette_name: str) -> dict[str, Any]:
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


def _color_elements(cmd: Any, selection: str, carbon_color: str) -> None:
    cmd.color(carbon_color, f"({selection}) and elem C")
    cmd.color("pub_elem_n", f"({selection}) and elem N")
    cmd.color("pub_elem_o", f"({selection}) and elem O")
    cmd.color("pub_elem_s", f"({selection}) and elem S")
    cmd.color("pub_elem_f", f"({selection}) and elem F")
    cmd.color("pub_elem_cl", f"({selection}) and elem Cl")
    cmd.color("pub_elem_p", f"({selection}) and elem P")


def load_input(
    cmd: Any,
    path: str,
    *,
    name: str | None = None,
    member: str | None = None,
    with_template: bool = False,
    extract_root: Path | None = None,
) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError(f"File not found: {source}")

    if source.suffix.lower() == ".pse":
        cmd.load(str(source))
        return {"loaded": cmd.get_object_list("all"), "source": str(source), "kind": "session"}

    metadata: dict[str, Any] = {}
    loaded_templates: list[dict[str, str]] = []
    if source.suffix.lower() in (".vbio", ".zip") or zipfile.is_zipfile(source):
        target_dir = (extract_root or resolve_state_file().parent / "files") / _sanitize_object_name(source.stem)
        struct_path, metadata, templates = _extract_archive(source, target_dir, member=member)
        obj_name = _sanitize_object_name(name or metadata.get("name") or struct_path.stem)
        cmd.load(str(struct_path), obj_name)
        if with_template:
            for idx, tpl in enumerate(templates, start=1):
                tpl_name = f"{obj_name}_template" if idx == 1 else f"{obj_name}_template_{idx}"
                cmd.load(str(tpl), tpl_name)
                loaded_templates.append({"object": tpl_name, "path": str(tpl)})
    else:
        struct_path = source
        obj_name = _sanitize_object_name(name or source.stem)
        cmd.load(str(struct_path), obj_name)

    return {
        "object": obj_name,
        "source": str(source),
        "structure_path": str(struct_path),
        "atom_count": int(cmd.count_atoms(obj_name)),
        "metadata": metadata,
        "templates": loaded_templates,
    }


CHAIN_SELECTION = "byres (polymer or (neighbor polymer))"


def _chain_scope(obj: str) -> str:
    return f"({obj}) and ({CHAIN_SELECTION})"


def inspect_object(cmd: Any, obj: str) -> dict[str, Any]:
    model = cmd.get_model(obj)
    chain_res: dict[str, dict[tuple[str, str], str]] = {}
    ligands_map: dict[tuple[str, str, str], int] = {}
    metals: set[str] = set()
    additives: set[str] = set()
    solvent_atoms = 0
    bfactors: list[float] = []

    chain_indices: set[int] = set()
    cmd.iterate(f"({obj}) and ({CHAIN_SELECTION})", "ids.add(index)", space={"ids": chain_indices})

    for atom in model.atom:
        bfactors.append(float(atom.b))
        resn = str(atom.resn or "").strip().upper()
        chain = str(atom.chain or "").strip() or "_"
        resi = f"{atom.resi}{getattr(atom, 'ins_code', '') or ''}"
        if resn in SOLVENT_RESN:
            solvent_atoms += 1
            continue
        if resn in METAL_IONS:
            metals.add(resn)
            continue
        if resn in CRYSTALLIZATION_ADDITIVES:
            additives.add(resn)
            continue
        if atom.index in chain_indices:
            chain_res.setdefault(chain, {})[(resi, resn)] = resn
        else:
            key = (chain, resi, resn)
            ligands_map[key] = ligands_map.get(key, 0) + 1

    chains: list[dict[str, Any]] = []
    for chain_id in sorted(chain_res):
        residues = chain_res[chain_id]
        resn_values = list(residues.values())
        aa_count = sum(1 for rn in resn_values if rn in STANDARD_AA)
        na_count = sum(1 for rn in resn_values if rn in NUCLEIC_RESN)
        non_std = sorted({rn for rn in resn_values if rn not in STANDARD_AA and rn not in NUCLEIC_RESN})
        if na_count > aa_count:
            kind = "nucleic"
        elif len(residues) <= 35:
            kind = "peptide"
        else:
            kind = "protein"
        chains.append({
            "chain": chain_id,
            "kind": kind,
            "residue_count": len(residues),
            "non_natural": non_std,
        })

    ligands = [
        {"chain": chain, "resi": resi, "resn": resn, "atoms": count}
        for (chain, resi, resn), count in sorted(ligands_map.items())
    ]

    b_min = round(min(bfactors), 3) if bfactors else None
    b_max = round(max(bfactors), 3) if bfactors else None
    if b_min is None or b_max is None or (b_min == 0.0 and b_max == 0.0):
        bfactor_hint = "none"
    elif 0.0 <= b_min and b_max <= 1.05:
        bfactor_hint = "0-1 (consistent with normalized pLDDT or low B-factors)"
    elif 0.0 <= b_min and b_max <= 100.5:
        bfactor_hint = "0-100 (consistent with pLDDT or crystallographic B-factors)"
    else:
        bfactor_hint = "bfactor"

    return {
        "object": obj,
        "atom_count": len(model.atom),
        "chains": chains,
        "ligands": ligands,
        "metals": sorted(metals),
        "additives": sorted(additives),
        "solvent_atoms": solvent_atoms,
        "bfactor_range": [b_min, b_max],
        "bfactor_hint": bfactor_hint,
    }


def inspect_session(cmd: Any, obj: str | None = None) -> dict[str, Any]:
    all_objects = list(cmd.get_object_list("all"))
    if obj:
        if obj not in all_objects:
            raise ValueError(f"Object '{obj}' is not loaded. Loaded objects: {', '.join(all_objects) or '(none)'}.")
        return inspect_object(cmd, obj)
    molecules = {
        name: inspect_object(cmd, name)
        for name in all_objects if cmd.get_type(name) == "object:molecule"
    }
    return {"objects": all_objects, "molecules": molecules}


def _coordinate_rmsd(cmd: Any, sel1: str, sel2: str) -> float | None:
    atoms1 = [atom.coord for atom in cmd.get_model(sel1).atom]
    atoms2 = [atom.coord for atom in cmd.get_model(sel2).atom]
    if not atoms1 or len(atoms1) != len(atoms2):
        return None
    total = sum((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2 for a, b in zip(atoms1, atoms2))
    return round(math.sqrt(total / len(atoms1)), 4)


def align_structures(
    cmd: Any,
    mobile: str,
    target: str,
    *,
    method: str = "align",
    selection: str = "polymer",
) -> dict[str, Any]:
    m_sel = f"({mobile}) and ({selection})" if selection else mobile
    t_sel = f"({target}) and ({selection})" if selection else target
    if cmd.count_atoms(m_sel) == 0:
        raise ValueError(f"Mobile selection '{m_sel}' matched 0 atoms.")
    if cmd.count_atoms(t_sel) == 0:
        raise ValueError(f"Target selection '{t_sel}' matched 0 atoms.")
    rmsd_before = _coordinate_rmsd(cmd, m_sel, t_sel)
    res = _call_with_output(cmd, method, {"cealign": (t_sel, m_sel), "super": (m_sel, t_sel), "align": (m_sel, t_sel)})
    result: dict[str, Any] = {"method": method, "mobile": mobile, "target": target}
    if rmsd_before is not None:
        result["rmsd_before_angstrom"] = rmsd_before
    if method == "cealign":
        result.update(rmsd_angstrom=round(float(res["RMSD"]), 4), aligned_residues=int(res["alignment_length"]))
        return result
    result.update(
        rmsd_angstrom=round(float(res[0]), 4),
        aligned_atoms=int(res[1]),
        cycles=int(res[2]),
        aligned_residues=int(res[6]),
    )
    return result


def _call_with_output(cmd: Any, method: str, args_by_method: dict[str, tuple[str, str]]) -> Any:
    if method not in args_by_method:
        raise ValueError(f"Unsupported align method '{method}'. Use align, super, or cealign.")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            return getattr(cmd, method)(*args_by_method[method])
        except Exception as exc:
            diagnostic = buf.getvalue().strip() or str(exc).strip()
            raise ValueError(f"{method} failed: {diagnostic}") from exc


def _atom_lookup(cmd: Any, selection: str) -> dict[tuple[str, int], dict[str, Any]]:
    lookup: dict[tuple[str, int], dict[str, Any]] = {}
    for obj in cmd.get_object_list(f"({selection})"):
        model = cmd.get_model(f"({obj}) and ({selection})")
        for atom in model.atom:
            lookup[(obj, int(atom.index))] = {
                "object": obj,
                "chain": str(atom.chain or ""),
                "resn": str(atom.resn or ""),
                "resi": f"{atom.resi}{getattr(atom, 'ins_code', '') or ''}",
                "name": str(atom.name or ""),
                "elem": str(atom.symbol or ""),
                "coord": tuple(float(c) for c in atom.coord),
            }
    return lookup


POLAR_ELEMENTS = frozenset({"N", "O"})
MAX_CONTACTS = 200


def find_contacts(
    cmd: Any,
    sel1: str,
    sel2: str,
    *,
    cutoff: float = 3.5,
    polar_only: bool = True,
    show_name: str | None = None,
    color: str = "0x36495E",
    limit: int = MAX_CONTACTS,
) -> dict[str, Any]:
    if cmd.count_atoms(sel1) == 0:
        raise ValueError(f"Selection 1 '{sel1}' matched 0 atoms.")
    if cmd.count_atoms(sel2) == 0:
        raise ValueError(f"Selection 2 '{sel2}' matched 0 atoms.")
    pairs = cmd.find_pairs(sel1, sel2, cutoff=cutoff)
    info1 = _atom_lookup(cmd, sel1)
    info2 = _atom_lookup(cmd, sel2)
    contacts: list[dict[str, Any]] = []
    seen: set[tuple[tuple[str, int], tuple[str, int]]] = set()
    for a_key, b_key in pairs:
        norm = (a_key, b_key) if a_key <= b_key else (b_key, a_key)
        if a_key == b_key or norm in seen:
            continue
        seen.add(norm)
        a = info1.get(a_key)
        b = info2.get(b_key)
        if not a or not b:
            continue
        if polar_only and (a["elem"] not in POLAR_ELEMENTS or b["elem"] not in POLAR_ELEMENTS):
            continue
        contacts.append({
            "atom1": f"{a['object']}/{a['chain']}/{a['resn']}{a['resi']}/{a['name']}",
            "atom2": f"{b['object']}/{b['chain']}/{b['resn']}{b['resi']}/{b['name']}",
            "distance_angstrom": round(math.dist(a["coord"], b["coord"]), 2),
        })
    contacts.sort(key=lambda item: item["distance_angstrom"])
    listed = contacts[:limit] if limit > 0 else contacts
    if show_name:
        if polar_only:
            cmd.distance(show_name, f"({sel1}) and elem N+O", f"({sel2}) and elem N+O", cutoff=cutoff)
        else:
            cmd.distance(show_name, sel1, sel2, cutoff=cutoff)
        cmd.color(color, show_name)
        cmd.set("dash_radius", 0.055, show_name)
        cmd.set("dash_gap", 0.32, show_name)
        cmd.set("dash_length", 0.22, show_name)
        cmd.set("dash_round_ends", 1, show_name)
        cmd.hide("labels", show_name)
    return {
        "cutoff": cutoff,
        "polar_only": polar_only,
        "count": len(contacts),
        "contacts": listed,
        "truncated": len(listed) < len(contacts),
        "object": show_name,
    }


def analyze_pocket(
    cmd: Any,
    ligand_sel: str,
    *,
    obj: str | None = None,
    cutoff: float = 4.5,
    select_name: str | None = None,
) -> dict[str, Any]:
    if cmd.count_atoms(ligand_sel) == 0:
        raise ValueError(f"Ligand selection '{ligand_sel}' matched 0 atoms.")
    scope = f"({obj}) and ({CHAIN_SELECTION})" if obj else CHAIN_SELECTION
    pocket_expr = f"byres (({scope}) within {cutoff:.3f} of ({ligand_sel}))"
    if select_name:
        cmd.select(select_name, pocket_expr)
    lig_atoms = list(_atom_lookup(cmd, ligand_sel).values())
    pocket_atoms = list(_atom_lookup(cmd, f"({pocket_expr}) and not hydro").values())
    by_res: dict[tuple[str, str, str, str], float] = {}
    for atom in pocket_atoms:
        min_d = min(math.dist(atom["coord"], la["coord"]) for la in lig_atoms)
        key = (atom["object"], atom["chain"], atom["resi"], atom["resn"])
        prev = by_res.get(key)
        if prev is None or min_d < prev:
            by_res[key] = min_d
    residues = [
        {"object": o, "chain": c, "resi": r, "resn": rn, "min_distance_angstrom": round(d, 2)}
        for (o, c, r, rn), d in sorted(by_res.items(), key=lambda kv: kv[1])
    ]
    return {
        "ligand": ligand_sel,
        "cutoff": cutoff,
        "selection": select_name,
        "count": len(residues),
        "residues": residues,
    }


def _require_atoms(cmd: Any, selection: str) -> None:
    if cmd.count_atoms(selection) == 0:
        raise ValueError(f"Selection '{selection}' matched 0 atoms.")


def compute_sasa(cmd: Any, selection: str, *, solvent: bool = True) -> dict[str, Any]:
    _require_atoms(cmd, selection)
    prev = cmd.get("dot_solvent")
    try:
        cmd.set("dot_solvent", 1 if solvent else 0)
        area = float(cmd.get_area(selection))
    finally:
        cmd.set("dot_solvent", prev)
    return {
        "selection": selection,
        "mode": "solvent_accessible" if solvent else "molecular",
        "area_angstrom2": round(area, 2),
    }


def analyze_interface(cmd: Any, sel1: str, sel2: str, *, cutoff: float = 4.5) -> dict[str, Any]:
    if cmd.count_atoms(sel1) == 0 or cmd.count_atoms(sel2) == 0:
        raise ValueError("Both interface selections must match at least one atom.")
    res1_expr = f"byres (({sel1}) within {cutoff:.3f} of ({sel2}))"
    res2_expr = f"byres (({sel2}) within {cutoff:.3f} of ({sel1}))"

    def _collect_res(expr: str) -> list[dict[str, str]]:
        seen: set[tuple[str, str, str]] = set()
        for atom in _atom_lookup(cmd, expr).values():
            seen.add((atom["chain"], atom["resi"], atom["resn"]))
        return [{"chain": c, "resi": r, "resn": rn} for c, r, rn in sorted(seen)]

    prev = cmd.get("dot_solvent")
    try:
        cmd.set("dot_solvent", 1)
        s1 = float(cmd.get_area(sel1))
        s2 = float(cmd.get_area(sel2))
        sab = float(cmd.get_area(f"({sel1}) or ({sel2})"))
    finally:
        cmd.set("dot_solvent", prev)
    bsa = max(0.0, (s1 + s2 - sab) / 2.0)
    return {
        "cutoff": cutoff,
        "side1_residues": _collect_res(res1_expr),
        "side2_residues": _collect_res(res2_expr),
        "buried_surface_area_angstrom2": round(bsa, 2),
        "sasa_side1": round(s1, 2),
        "sasa_side2": round(s2, 2),
        "sasa_complex": round(sab, 2),
    }


def apply_studio(cmd: Any, *, mode: str = "standard", transparent: bool = False) -> dict[str, Any]:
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
    return {"mode": mode, "transparent": transparent}


def _resolve_ligand_sel(info: dict[str, Any], obj: str, explicit: str | None) -> str:
    if explicit:
        text = explicit.strip()
        if re.fullmatch(r"[A-Za-z0-9_]{1,12}", text) and " " not in text:
            return f"({obj}) and resn {text}"
        return f"({obj}) and ({text})"
    if info["ligands"]:
        resns = "+".join(sorted({item["resn"] for item in info["ligands"]}))
        return f"({obj}) and resn {resns} and not polymer"
    return f"({obj}) and organic and {_additive_exclusion_expr()}"


def _resolve_receptor_binder(
    info: dict[str, Any],
    receptor: str | None,
    binder: str | None,
) -> tuple[str | None, str | None]:
    poly = info["chains"]
    rec = _validate_chain_spec(receptor) if receptor else None
    bnd = _validate_chain_spec(binder) if binder else None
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
    if obj not in cmd.get_object_list("all"):
        raise ValueError(f"Object '{obj}' is not loaded.")
    pal = _register_palette(cmd, palette)
    studio_mode = "silhouette" if style == "silhouette" else "surface" if style == "surface" else "standard"
    apply_studio(cmd, mode=studio_mode, transparent=transparent)

    cmd.remove(f"({obj}) and resn " + "+".join(sorted(SOLVENT_RESN)))
    cmd.remove(f"({obj}) and hydro and (elem C extend 1)")
    cmd.dss(obj)
    info = inspect_object(cmd, obj)
    lig_sel = _resolve_ligand_sel(info, obj, ligand)
    chain_count = len(pal["chains"])

    cmd.hide("everything", obj)
    chain = _chain_scope(obj)

    if not info["chains"] and info["ligands"]:
        cmd.show("sticks", obj)
        cmd.set("stick_radius", 0.20, obj)
        _color_elements(cmd, obj, "pub_ligand_carbon")
        cmd.orient(obj)
        cmd.zoom(obj, 3)
        return {"style": style, "object": obj, "mode": "ligand_only"}

    if style in ("complex", "silhouette"):
        cmd.show("cartoon", chain)
        for idx, ch in enumerate(info["chains"]):
            cmd.color(f"pub_chain_{(idx % chain_count) + 1}", f"{chain} and chain {ch['chain']}")
        if surface is not None:
            cmd.show("surface", chain)
            cmd.set("transparency", float(surface), obj)
        if cmd.count_atoms(lig_sel) > 0:
            cmd.select("lig", lig_sel)
            cmd.show("sticks", "lig")
            cmd.set("stick_radius", 0.20, "lig")
            _color_elements(cmd, "lig", "pub_ligand_carbon")
        metal_sel = f"({obj}) and resn " + "+".join(sorted(METAL_IONS))
        if cmd.count_atoms(metal_sel) > 0:
            cmd.show("spheres", metal_sel)
            cmd.set("sphere_scale", 0.45, metal_sel)
        cmd.orient(obj)
        cmd.zoom(obj, 4)

    elif style == "pocket":
        if cmd.count_atoms(lig_sel) == 0:
            raise ValueError(f"Pocket style requires a ligand in '{obj}', but '{lig_sel}' matched 0 atoms.")
        cmd.show("cartoon", chain)
        cmd.color("pub_receptor_muted", chain)
        cmd.set("cartoon_transparency", 0.62, chain)
        cmd.select("lig", lig_sel)
        cmd.show("sticks", "lig")
        cmd.set("stick_radius", 0.20, "lig")
        _color_elements(cmd, "lig", "pub_ligand_carbon")
        cmd.select("pocket", f"byres ({chain} within {cutoff:.2f} of lig)")
        cmd.show("sticks", "pocket")
        cmd.set("stick_radius", 0.15, "pocket")
        _color_elements(cmd, "pocket", "pub_pocket_carbon")
        contacts = find_contacts(cmd, "lig", "pocket", cutoff=3.5, polar_only=True, show_name="hbonds", color=pal["hbond"])
        if cavity:
            cmd.delete("pocket_surf")
            cmd.create("pocket_surf", chain)
            cmd.hide("everything", "pocket_surf")
            cmd.show("surface", "pocket_surf")
            cmd.set("surface_cavity_mode", 2, "pocket_surf")
            cmd.color("pub_receptor_muted", "pocket_surf")
            cmd.set("transparency", float(surface if surface is not None else 0.72), "pocket_surf")
        if labels:
            cmd.label("pocket and name CA", '"%s%s" % (resn.capitalize(), resi)')
            cmd.set("label_position", [0, 0, 1.8])
        cmd.orient("lig")
        cmd.zoom("lig or pocket", 3)
        cmd.deselect()
        return {"style": style, "object": obj, "polar_contacts": contacts["count"]}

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
        cmd.color("plddt_vlow", obj)
        cmd.color("plddt_low", f"({obj}) and b > {t50}")
        cmd.color("plddt_conf", f"({obj}) and b > {t70}")
        cmd.color("plddt_vhigh", f"({obj}) and b > {t90}")
        if cmd.count_atoms(lig_sel) > 0:
            cmd.show("sticks", lig_sel)
            cmd.set("stick_radius", 0.20, lig_sel)
        cmd.orient(obj)
        cmd.zoom(obj, 4)
        cmd.deselect()
        return {"style": style, "object": obj, "thresholds": [t50, t70, t90], "bfactor_range": [b_min, b_max]}

    elif style == "peptide":
        rec, bnd = _resolve_receptor_binder(info, receptor, binder)
        cmd.show("cartoon", chain)
        if rec:
            cmd.select("receptor", f"{chain} and chain {rec}")
            cmd.color("pub_receptor_muted", "receptor")
            cmd.show("surface", "receptor")
            cmd.set("transparency", float(surface if surface is not None else 0.65), "receptor")
        if bnd:
            cmd.select("peptide", f"{chain} and chain {bnd}")
            cmd.color("pub_peptide_accent", "peptide")
            cmd.set("cartoon_tube_radius", 0.32, "peptide")
            cmd.show("sticks", "peptide and not (name C+O+N and not resn PRO)")
            cmd.set("stick_radius", 0.14, "peptide")
            _color_elements(cmd, "peptide", "pub_peptide_accent")
            bnd_set = set(bnd.split("+"))
            non_nat = sorted({rn for c in info["chains"] if c["chain"] in bnd_set for rn in c["non_natural"]})
            if non_nat:
                cmd.select("non_natural", f"peptide and resn {'+'.join(non_nat)}")
                cmd.show("sticks", "non_natural")
                cmd.set("stick_radius", 0.20, "non_natural")
                _color_elements(cmd, "non_natural", "pub_non_natural")
            if rec:
                cmd.select("rec_iface", f"byres (receptor within {cutoff:.2f} of peptide)")
                cmd.show("sticks", "rec_iface")
                cmd.set("stick_radius", 0.14, "rec_iface")
                _color_elements(cmd, "rec_iface", "pub_pocket_carbon")
                find_contacts(cmd, "peptide", "rec_iface", cutoff=3.5, polar_only=True, show_name="iface_hbonds", color=pal["hbond"])
                if labels:
                    cmd.label("(rec_iface or peptide) and name CA", '"%s%s" % (resn.capitalize(), resi)')
            cmd.orient("peptide")
            cmd.zoom("peptide", 6)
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
            cmd.set("transparency", float(surface), obj)
        if cmd.count_atoms(lig_sel) > 0:
            cmd.select("lig", lig_sel)
            cmd.show("sticks", "lig")
            cmd.set("stick_radius", 0.20, "lig")
            _color_elements(cmd, "lig", "pub_ligand_carbon")
        cmd.orient(obj)
        cmd.zoom(obj, 4)
    else:
        raise ValueError(f"Unknown style '{style}'. Use complex, pocket, plddt, peptide, surface, or silhouette.")

    cmd.deselect()
    return {"style": style, "object": obj, "palette": palette}


def style_alignment(
    cmd: Any,
    mobile: str,
    target: str,
    *,
    method: str = "align",
    palette: str = "nature",
    transparent: bool = False,
) -> dict[str, Any]:
    _register_palette(cmd, palette)
    apply_studio(cmd, mode="standard", transparent=transparent)
    for obj in (mobile, target):
        cmd.remove(f"({obj}) and resn " + "+".join(sorted(SOLVENT_RESN)))
        cmd.remove(f"({obj}) and hydro and (elem C extend 1)")
        cmd.dss(obj)
        cmd.hide("everything", obj)
    cmd.show("cartoon", _chain_scope(target))
    cmd.color("pub_ref_gray", target)
    cmd.set("cartoon_transparency", 0.35, target)
    cmd.show("cartoon", _chain_scope(mobile))
    cmd.color("pub_chain_1", _chain_scope(mobile))
    info = inspect_object(cmd, mobile)
    lig_sel = _resolve_ligand_sel(info, mobile, None)
    if cmd.count_atoms(lig_sel) > 0:
        cmd.show("sticks", lig_sel)
        cmd.set("stick_radius", 0.20, lig_sel)
        _color_elements(cmd, lig_sel, "pub_ligand_carbon")
    stats = align_structures(cmd, mobile, target, method=method)
    cmd.orient(f"({mobile}) or ({target})")
    cmd.zoom(f"({mobile}) or ({target})", 4)
    cmd.deselect()
    return stats


def camera_action(cmd: Any, action: str, **params: Any) -> dict[str, Any]:
    if action == "get":
        return {"view": [round(float(v), 6) for v in cmd.get_view()]}
    if action == "set":
        values = params["view"]
        if len(values) != 18:
            raise ValueError(f"set_view requires 18 floats, got {len(values)}.")
        cmd.set_view(tuple(float(v) for v in values))
    elif action == "orient":
        selection = params.get("selection") or "all"
        _require_atoms(cmd, selection)
        cmd.orient(selection)
    elif action == "zoom":
        selection = params.get("selection") or "all"
        _require_atoms(cmd, selection)
        cmd.zoom(selection, float(params.get("buffer", 4.0)))
    elif action == "turn":
        axis = str(params["axis"]).strip().lower()
        if axis not in ("x", "y", "z"):
            raise ValueError("Axis must be x, y, or z.")
        cmd.turn(axis, float(params["angle"]))
    elif action == "move":
        axis = str(params["axis"]).strip().lower()
        if axis not in ("x", "y", "z"):
            raise ValueError("Axis must be x, y, or z.")
        cmd.move(axis, float(params["distance"]))
    elif action == "clip":
        mode = str(params["mode"]).strip().lower()
        if mode not in ("near", "far", "move", "slab", "atoms"):
            raise ValueError("Clip mode must be near, far, move, slab, or atoms.")
        cmd.clip(mode, float(params["distance"]))
    elif action == "scene":
        key = str(params["name"]).strip()
        op = str(params.get("op") or "store").strip().lower()
        cmd.scene(key, op)
    else:
        raise ValueError(f"Unknown camera action '{action}'.")
    return {"action": action, "view": [round(float(v), 6) for v in cmd.get_view()]}


def render_image(
    cmd: Any,
    out_path: str,
    *,
    layout: str = "hd",
    width: int | None = None,
    height: int | None = None,
    dpi: int | None = None,
    transparent: bool | None = None,
    draft: bool = False,
) -> dict[str, Any]:
    if layout not in LAYOUTS:
        raise ValueError(f"Unknown layout '{layout}'. Available: {', '.join(LAYOUTS)}.")
    base_w, base_h, base_dpi = LAYOUTS[layout]
    w = int(width or (min(960, base_w) if draft else base_w))
    h = int(height or (int(round(w * base_h / base_w)) if draft else base_h))
    d = int(dpi or (150 if draft else base_dpi))
    dest = Path(out_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    prev_opaque = cmd.get("ray_opaque_background")
    prev_aa = cmd.get("antialias")
    try:
        if transparent is not None:
            cmd.set("ray_opaque_background", 0 if transparent else 1)
        if draft:
            cmd.set("antialias", 1)
        cmd.deselect()
        cmd.png(str(dest), width=w, height=h, dpi=d, ray=1)
    finally:
        if transparent is not None:
            cmd.set("ray_opaque_background", prev_opaque)
        if draft:
            cmd.set("antialias", prev_aa)
    if not dest.is_file() or dest.stat().st_size == 0:
        raise RuntimeError(f"PyMOL did not write image file: {dest}")
    return {
        "png": str(dest),
        "width": w,
        "height": h,
        "dpi": d,
        "draft": draft,
        "bytes": dest.stat().st_size,
    }


def save_output(cmd: Any, out_path: str, *, selection: str = "all") -> dict[str, Any]:
    dest = Path(out_path).expanduser().resolve()
    whole_session = dest.suffix.lower() == ".pse"
    if whole_session and selection != "all":
        raise ValueError("A .pse file holds the whole session. --selection applies to structure files.")
    if whole_session:
        if not cmd.get_object_list("all"):
            raise ValueError("The session holds no objects to save. Load a structure first.")
    else:
        _require_atoms(cmd, selection)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if whole_session:
        cmd.save(str(dest))
    else:
        cmd.save(str(dest), selection)
    if not dest.is_file():
        raise RuntimeError(f"PyMOL did not save file: {dest}")
    return {"path": str(dest), "bytes": dest.stat().st_size}


MAX_OUTPUT = 16000
TAIL_OUTPUT = 2000
BLOCKED_COMMANDS = {
    "python": "The 'python' command leaves the PyMOL interpreter in Python mode for good. Use 'py' for Python.",
    "quit": "'quit' would end the PyMOL process without cleanup. Use 'stop' to end the session.",
    "reinitialize": "'reinitialize' empties the session, every loaded object included. Use 'stop' and then 'start' for a new session.",
}
CRASHING_COMMANDS = {"rms": 2, "rms_cur": 2, "fit": 2, "pair_fit": 0, "intra_rms": 1, "intra_rms_cur": 1}
_ERROR_RE = re.compile(r"(?m)^\s*\S*Error\b|Traceback \(most recent call last\)")
_LEADING_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_EXIT_CALL_RE = re.compile(r"\.\s*(quit|reinitialize)\s*\(")


def split_statements(text: str) -> list[str]:
    statements: list[str] = []
    current: list[str] = []
    quote = ""
    position = 0
    while position < len(text):
        char = text[position]
        if char == "\\" and text[position + 1:position + 2] == "\n":
            current.append(" ")
            position += 2
        elif quote:
            current.append(char)
            if char == quote:
                quote = ""
            position += 1
        elif char in "\"'":
            quote = char
            current.append(char)
            position += 1
        elif char in ";\n":
            statements.append("".join(current))
            current = []
            position += 1
        else:
            current.append(char)
            position += 1
    statements.append("".join(current))
    return [statement.strip() for statement in statements if statement.strip()]


def leading_word(statement: str) -> str:
    match = _LEADING_WORD_RE.match(statement)
    return match.group(0).lower() if match else ""


def check_command(text: str) -> list[str]:
    statements = split_statements(text)
    if not statements:
        raise ValueError("The command is empty.")
    for statement in statements:
        word = leading_word(statement)
        if word in BLOCKED_COMMANDS:
            raise ValueError(BLOCKED_COMMANDS[word])
    return statements


def crashing_selections(statement: str) -> list[str]:
    word = leading_word(statement)
    if word not in CRASHING_COMMANDS:
        return []
    count = CRASHING_COMMANDS[word]
    parts = statement.split(None, 1)
    arguments = split_arguments(parts[1]) if len(parts) == 2 else []
    return arguments if count == 0 else arguments[:count]


def check_python(code: str) -> None:
    match = _EXIT_CALL_RE.search(code)
    if match:
        raise ValueError(BLOCKED_COMMANDS[match.group(1)] + " Use the client commands instead.")


def split_arguments(statement: str) -> list[str]:
    arguments: list[str] = []
    current: list[str] = []
    depth = 0
    quote = ""
    for char in statement:
        if quote:
            if char == quote:
                quote = ""
        elif char in "\"'":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            arguments.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    arguments.append("".join(current).strip())
    return arguments


def check_crashing(count_atoms: Any, statement: str) -> None:
    word = leading_word(statement)
    for selection in crashing_selections(statement):
        try:
            atoms = int(count_atoms(selection))
        except Exception:
            atoms = 0
        if atoms == 0:
            raise ValueError(
                f"PyMOL aborts when '{word}' receives an empty selection. '{selection}' matched 0 atoms. "
                "Read the names with 'inspect', or measure with 'align <mobile> <target> --rmsd-only'."
            )


def cut_output(text: str) -> str:
    if len(text) <= MAX_OUTPUT:
        return text
    head = MAX_OUTPUT - TAIL_OUTPUT
    return f"{text[:head]}\n… {len(text) - MAX_OUTPUT} characters omitted …\n{text[-TAIL_OUTPUT:]}"


def run_command(cmd: Any, command: str) -> dict[str, Any]:
    statements = check_command(command)
    outputs: list[str] = []
    for position, statement in enumerate(statements):
        check_crashing(cmd.count_atoms, statement)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
            cmd.do(statement, echo=0)
        output = buffer.getvalue().strip()
        if _ERROR_RE.search(output):
            message = f"Statement {position + 1} of {len(statements)} failed: {statement}\n{cut_output(output)}"
            if position + 1 < len(statements):
                message += f"\n{len(statements) - position - 1} later statement(s) were not run."
            raise ValueError(message)
        if output:
            outputs.append(output)
    joined = "\n".join(outputs)
    return {"statements": len(statements), "output": cut_output(joined) or "(no output)", "truncated": len(joined) > MAX_OUTPUT}


def run_python(cmd: Any, code: str) -> dict[str, Any]:
    check_python(code)
    try:
        compiled = compile(code, "<pymol_py>", "exec")
    except SyntaxError as exc:
        raise ValueError(f"SyntaxError: {exc.msg} (line {exc.lineno})") from None
    from pymol import stored, util

    buffer = io.StringIO()
    namespace: dict[str, Any] = {"cmd": cmd, "util": util, "stored": stored, "result": None}
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            exec(compiled, namespace, namespace)
        except SystemExit:
            raise ValueError("The code called exit() or sys.exit(). The session keeps running; use 'stop' to end it.") from None
    return {"stdout": buffer.getvalue().strip()[:MAX_OUTPUT], "result": namespace.get("result")}
