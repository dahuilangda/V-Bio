#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

STANDARD_AA = frozenset({
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE",
    "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL",
    "MSE", "HID", "HIE", "HIP", "CYX", "ASH", "GLH",
})
NUCLEIC_RESN = frozenset({"A", "C", "G", "U", "DA", "DC", "DG", "DT", "DI", "PSU"})
SOLVENT_AND_IONS = frozenset({
    "HOH", "WAT", "DOD", "NA", "CL", "K", "MG", "CA", "ZN", "FE", "MN", "CU", "CO",
    "SO4", "PO4", "GOL", "EDO", "PEG", "DMS", "ACE", "NME", "NH2", "ACT", "MES", "TRS",
})
METAL_IONS = frozenset({"MG", "ZN", "FE", "FE2", "CA", "MN", "CU", "CO", "NI", "NA", "K"})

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
            "0x3C5488",
            "0x00A087",
            "0xE64B35",
            "0x4DBBD5",
            "0xF39B7F",
            "0x8491B4",
            "0x91D1C2",
            "0xB09C85",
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
            "0x5B8DB8",
            "0xD96B52",
            "0x6BA38B",
            "0xE0B05C",
            "0x9B7BB5",
            "0x7FA6C9",
            "0xC98D7A",
            "0x92A89C",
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
            "0x2E6B9E",
            "0xE07A38",
            "0x3D8B68",
            "0x8C5383",
            "0xD9AE38",
            "0x5E9AC2",
            "0xC45B4D",
            "0x70A88C",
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
            "0x0072B2",
            "0xE69F00",
            "0x009E73",
            "0xD55E00",
            "0x56B4E9",
            "0xCC79A7",
            "0xF0E442",
            "0x7F8C8D",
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
            "0xC8D1D9",
            "0x1F6E6C",
            "0xC84B31",
            "0x6E8296",
            "0x94A3B3",
            "0xB3BEC9",
        ],
    },
}

PRESETS = ("complex", "pocket", "plddt", "peptide", "align", "surface", "silhouette")

INSTALL_COMMANDS = {
    "mamba": "mamba create -n pymol -c conda-forge -c schrodinger pymol-open-source -y",
    "conda": "conda create -n pymol -c conda-forge -c schrodinger pymol-open-source -y",
    "verify": "conda run -n pymol pymol -cq -d \"print('PyMOL OK')\"",
}


@dataclass
class ChainSummary:
    chain_id: str
    kind: str
    residue_count: int
    resn_sample: list[str] = field(default_factory=list)
    non_standard: list[str] = field(default_factory=list)


@dataclass
class StructureSummary:
    source: str
    structure_path: str
    format: str
    chains: list[ChainSummary]
    ligands: list[dict[str, str]]
    metals: list[str]
    bfactor_min: float | None
    bfactor_max: float | None
    plddt_scale: str
    workflow: str | None = None
    backend: str | None = None
    template_path: str | None = None


def _hex_to_rgb(code: str) -> tuple[float, float, float]:
    raw = code.removeprefix("0x").removeprefix("#")
    return tuple(round(int(raw[i:i + 2], 16) / 255.0, 4) for i in (0, 2, 4))


def _pml_quote(path: Path | str) -> str:
    text = str(path).replace("\\", "/")
    if any(ch in text for ch in (" ", "\t", ",", ";", "'", '"')):
        escaped = text.replace('"', '\\"')
        return f'"{escaped}"'
    return text


def _find_pymol_binary(explicit: str | None = None) -> str | None:
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        resolved = shutil.which(explicit)
        if resolved:
            return resolved
        return None
    direct = shutil.which("pymol")
    if direct:
        return direct
    home = Path.home()
    roots = [
        os.environ.get("CONDA_PREFIX", ""),
        os.environ.get("MAMBA_ROOT_PREFIX", ""),
        str(home / "miniforge3" / "envs" / "pymol"),
        str(home / "mambaforge" / "envs" / "pymol"),
        str(home / "miniconda3" / "envs" / "pymol"),
        str(home / "anaconda3" / "envs" / "pymol"),
        str(home / "micromamba" / "envs" / "pymol"),
    ]
    for root in roots:
        if not root:
            continue
        for rel in ("bin/pymol", "Scripts/pymol.exe"):
            candidate = Path(root) / rel
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    return None


def _probe_pymol_version(pymol_bin: str) -> tuple[bool, str]:
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        proc = subprocess.run(
            [pymol_bin, "-cq", "-d", "import pymol; print('PYMOL_VER=' + pymol.cmd.get_version()[0])"],
            capture_output=True,
            text=True,
            timeout=25,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    match = re.search(r"PYMOL_VER=([^\s]+)", combined)
    if proc.returncode == 0 and match:
        return True, match.group(1)
    return proc.returncode == 0, combined[-300:]


def _tokenize_cif_line(line: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        while i < n and line[i].isspace():
            i += 1
        if i >= n or line[i] == "#":
            break
        if line[i] in ("'", '"'):
            quote = line[i]
            i += 1
            start = i
            while i < n and not (line[i] == quote and (i + 1 == n or line[i + 1].isspace())):
                i += 1
            tokens.append(line[start:i])
            i += 1
        else:
            start = i
            while i < n and not line[i].isspace():
                i += 1
            tokens.append(line[start:i])
    return tokens


def _parse_atom_records(path: Path) -> tuple[list[tuple[str, str, str, str, float | None]], str]:
    suffix = path.suffix.lower()
    records: list[tuple[str, str, str, str, float | None]] = []
    if suffix in (".cif", ".mmcif"):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        columns: list[str] = []
        in_atom_loop = False
        idx_group = idx_chain = idx_resn = idx_resi = idx_b = -1
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped == "loop_":
                columns = []
                in_atom_loop = False
                continue
            if stripped.startswith("_atom_site."):
                columns.append(stripped)
                in_atom_loop = True
                idx_group = columns.index("_atom_site.group_PDB") if "_atom_site.group_PDB" in columns else -1
                if "_atom_site.auth_asym_id" in columns:
                    idx_chain = columns.index("_atom_site.auth_asym_id")
                elif "_atom_site.label_asym_id" in columns:
                    idx_chain = columns.index("_atom_site.label_asym_id")
                if "_atom_site.auth_comp_id" in columns:
                    idx_resn = columns.index("_atom_site.auth_comp_id")
                elif "_atom_site.label_comp_id" in columns:
                    idx_resn = columns.index("_atom_site.label_comp_id")
                if "_atom_site.auth_seq_id" in columns:
                    idx_resi = columns.index("_atom_site.auth_seq_id")
                elif "_atom_site.label_seq_id" in columns:
                    idx_resi = columns.index("_atom_site.label_seq_id")
                idx_b = columns.index("_atom_site.B_iso_or_equiv") if "_atom_site.B_iso_or_equiv" in columns else -1
                continue
            if in_atom_loop:
                if stripped.startswith(("_", "data_", "save_")):
                    in_atom_loop = False
                    continue
                tokens = _tokenize_cif_line(stripped)
                if len(tokens) < len(columns):
                    continue
                group = tokens[idx_group] if idx_group >= 0 else "ATOM"
                if group not in ("ATOM", "HETATM"):
                    continue
                chain = tokens[idx_chain] if idx_chain >= 0 else "A"
                resn = tokens[idx_resn].upper() if idx_resn >= 0 else ""
                resi = tokens[idx_resi] if idx_resi >= 0 else "1"
                b_val: float | None = None
                if idx_b >= 0 and tokens[idx_b] not in (".", "?"):
                    try:
                        b_val = float(tokens[idx_b])
                    except ValueError:
                        b_val = None
                records.append((group, chain, resn, resi, b_val))
        return records, "cif"

    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not (line.startswith("ATOM  ") or line.startswith("HETATM")):
            continue
        group = line[:6].strip()
        resn = line[17:20].strip().upper()
        chain = line[21:22].strip() or "A"
        resi = line[22:26].strip() or "1"
        b_val = None
        if len(line) >= 66:
            try:
                b_val = float(line[60:66].strip())
            except ValueError:
                b_val = None
        records.append((group, chain, resn, resi, b_val))
    return records, "pdb"


def _score_structure_member(name: str, preferred_name: str = "") -> tuple[int, int, str]:
    lower = name.lower()
    base = Path(name).name.lower()
    if preferred_name and base == preferred_name.lower():
        return (0, len(name), name)
    rank = 50
    if "model_0" in base or "rank_1" in base or "sample_0" in base or "best" in base:
        rank = 10
    elif "model" in base or "pred" in base or "complex" in base or "dock" in base:
        rank = 20
    if "template" in lower or "input" in lower:
        rank += 40
    if lower.endswith(".cif") or lower.endswith(".mmcif"):
        rank -= 2
    return (rank, len(name), name)


def _extract_from_archive(
    archive_path: Path,
    extract_dir: Path,
    member_override: str | None = None,
) -> tuple[Path, dict[str, Any], Path | None]:
    extract_dir.mkdir(parents=True, exist_ok=True)
    metadata: dict[str, Any] = {}
    template_path: Path | None = None

    with zipfile.ZipFile(archive_path) as outer:
        names = outer.namelist()
        if "workspace.json" in names and "results.zip" in names:
            manifest = json.loads(outer.read("workspace.json"))
            metadata = {
                "workflow": manifest.get("workflow"),
                "backend": (manifest.get("task") or {}).get("backend"),
                "structure_name": (manifest.get("task") or {}).get("structure_name") or "",
            }
            for item in names:
                if item.startswith("evidence/template_") and Path(item).suffix.lower() in (".pdb", ".cif", ".mmcif"):
                    dest = extract_dir / Path(item).name
                    dest.write_bytes(outer.read(item))
                    if template_path is None:
                        template_path = dest
            inner_zip = extract_dir / "results.zip"
            inner_zip.write_bytes(outer.read("results.zip"))
            source_zip = inner_zip
        else:
            source_zip = archive_path

    preferred = str(metadata.get("structure_name") or "").strip()
    with zipfile.ZipFile(source_zip) as zf:
        candidates = [
            name
            for name in zf.namelist()
            if not name.endswith("/")
            and Path(name).suffix.lower() in (".cif", ".mmcif", ".pdb")
            and "__MACOSX" not in name
        ]
        if not candidates:
            raise ValueError(f"No .cif or .pdb structure found inside {archive_path.name}.")
        if member_override:
            matches = [n for n in candidates if n == member_override or Path(n).name == member_override]
            if not matches:
                raise ValueError(f"Structure member '{member_override}' not found in {archive_path.name}.")
            chosen = matches[0]
        else:
            chosen = sorted(candidates, key=lambda n: _score_structure_member(n, preferred))[0]
        target = extract_dir / Path(chosen).name
        target.write_bytes(zf.read(chosen))
    return target, metadata, template_path


def resolve_input_structure(
    source: Path,
    work_dir: Path,
    member_override: str | None = None,
) -> tuple[Path, dict[str, Any], Path | None]:
    if not source.is_file():
        raise ValueError(f"Input file does not exist: {source}")
    if source.suffix.lower() in (".vbio", ".zip") or zipfile.is_zipfile(source):
        return _extract_from_archive(source, work_dir, member_override=member_override)
    return source.resolve(), {}, None


def inspect_structure(
    source: Path,
    extract_dir: Path,
    member_override: str | None = None,
) -> StructureSummary:
    struct_path, meta, template_path = resolve_input_structure(source, extract_dir, member_override=member_override)
    records, fmt = _parse_atom_records(struct_path)

    chain_residues: dict[str, dict[tuple[str, str], str]] = {}
    ligands_seen: dict[tuple[str, str, str], dict[str, str]] = {}
    metals_seen: set[str] = set()
    bfactors: list[float] = []

    for group, chain, resn, resi, b_val in records:
        if b_val is not None:
            bfactors.append(b_val)
        if resn in METAL_IONS:
            metals_seen.add(resn)
            continue
        if resn in SOLVENT_AND_IONS:
            continue
        if group == "ATOM":
            chain_residues.setdefault(chain, {})[(resi, resn)] = group
        else:
            if resn in STANDARD_AA:
                chain_residues.setdefault(chain, {})[(resi, resn)] = "ATOM"
            else:
                chain_residues.setdefault(chain, {})[(resi, resn)] = "HETATM"

    chains: list[ChainSummary] = []
    for chain_id in sorted(chain_residues):
        entries = chain_residues[chain_id]
        atom_res = [(resi, resn) for (resi, resn), grp in entries.items() if grp == "ATOM"]
        het_res = [(resi, resn) for (resi, resn), grp in entries.items() if grp == "HETATM"]
        aa_count = sum(1 for _, rn in atom_res if rn in STANDARD_AA)
        na_count = sum(1 for _, rn in atom_res if rn in NUCLEIC_RESN)
        if aa_count > 0:
            non_std = sorted({rn for _, rn in (*atom_res, *het_res) if rn not in STANDARD_AA and rn not in SOLVENT_AND_IONS})
            kind = "peptide" if len(entries) <= 35 else "protein"
            chains.append(
                ChainSummary(
                    chain_id=chain_id,
                    kind=kind,
                    residue_count=len(entries),
                    resn_sample=sorted({rn for _, rn in list(entries)[:8]}),
                    non_standard=non_std,
                )
            )
            for resi, rn in het_res:
                if rn not in STANDARD_AA and len(atom_res) > 35:
                    ligands_seen[(chain_id, resi, rn)] = {"chain": chain_id, "resi": resi, "resn": rn}
        elif na_count > 0:
            chains.append(
                ChainSummary(
                    chain_id=chain_id,
                    kind="nucleic",
                    residue_count=len(entries),
                    resn_sample=sorted({rn for _, rn in list(entries)[:8]}),
                )
            )
        else:
            for resi, rn in het_res:
                ligands_seen[(chain_id, resi, rn)] = {"chain": chain_id, "resi": resi, "resn": rn}
            if het_res:
                chains.append(
                    ChainSummary(
                        chain_id=chain_id,
                        kind="ligand",
                        residue_count=len(het_res),
                        resn_sample=sorted({rn for _, rn in het_res}),
                    )
                )

    b_min = round(min(bfactors), 3) if bfactors else None
    b_max = round(max(bfactors), 3) if bfactors else None
    if b_max is None:
        scale = "none"
    elif 0.0 <= (b_min or 0.0) and b_max <= 1.05:
        scale = "0-1"
    elif 0.0 <= (b_min or 0.0) and b_max <= 100.5:
        scale = "0-100"
    else:
        scale = "bfactor"

    return StructureSummary(
        source=str(source),
        structure_path=str(struct_path),
        format=fmt,
        chains=chains,
        ligands=list(ligands_seen.values()),
        metals=sorted(metals_seen),
        bfactor_min=b_min,
        bfactor_max=b_max,
        plddt_scale=scale,
        workflow=meta.get("workflow"),
        backend=meta.get("backend"),
        template_path=str(template_path) if template_path else None,
    )


def _select_ligand_expr(summary: StructureSummary, explicit: str | None) -> str:
    if explicit:
        if re.fullmatch(r"[A-Za-z0-9_]{1,5}", explicit.strip()):
            return f"resn {explicit.strip()}"
        return explicit.strip()
    if summary.ligands:
        resns = sorted({item["resn"] for item in summary.ligands})
        return "organic or resn " + "+".join(resns)
    return "organic"


def _select_receptor_and_binder(
    summary: StructureSummary,
    receptor: str | None,
    binder: str | None,
) -> tuple[str | None, str | None]:
    poly = [c for c in summary.chains if c.kind in ("protein", "peptide", "nucleic")]
    if receptor and binder:
        return receptor, binder
    if len(poly) >= 2:
        by_len = sorted(poly, key=lambda c: c.residue_count)
        chosen_binder = binder or by_len[0].chain_id
        chosen_receptor = receptor or "+".join(c.chain_id for c in poly if c.chain_id != chosen_binder)
        return chosen_receptor, chosen_binder
    if len(poly) == 1:
        return receptor or poly[0].chain_id, binder
    return receptor, binder


def _palette_declarations(palette_name: str) -> list[str]:
    pal = PALETTES[palette_name]
    lines: list[str] = []
    for key in ("receptor_muted", "pocket_carbon", "ligand_carbon", "peptide_accent", "non_natural", "hbond"):
        r, g, b = _hex_to_rgb(pal[key])
        lines.append(f"set_color pub_{key}, [{r}, {g}, {b}]")
    for idx, hex_code in enumerate(pal["chains"], start=1):
        r, g, b = _hex_to_rgb(hex_code)
        lines.append(f"set_color pub_chain_{idx}, [{r}, {g}, {b}]")
    lines.extend([
        "set_color plddt_vhigh, [0.000, 0.325, 0.839]",
        "set_color plddt_conf, [0.396, 0.796, 0.953]",
        "set_color plddt_low, [1.000, 0.859, 0.075]",
        "set_color plddt_vlow, [1.000, 0.490, 0.271]",
        "set_color pub_ref_gray, [0.745, 0.780, 0.816]",
        "set_color pub_elem_n, [0.188, 0.357, 0.780]",
        "set_color pub_elem_o, [0.839, 0.271, 0.271]",
        "set_color pub_elem_s, [0.851, 0.702, 0.220]",
        "set_color pub_elem_f, [0.400, 0.761, 0.647]",
        "set_color pub_elem_cl, [0.180, 0.620, 0.357]",
        "set_color pub_elem_p, [0.902, 0.541, 0.180]",
    ])
    return lines


def _element_recolor_lines(selection: str, carbon_color: str) -> list[str]:
    return [
        f"color {carbon_color}, ({selection}) and elem C",
        f"color pub_elem_n, ({selection}) and elem N",
        f"color pub_elem_o, ({selection}) and elem O",
        f"color pub_elem_s, ({selection}) and elem S",
        f"color pub_elem_f, ({selection}) and elem F",
        f"color pub_elem_cl, ({selection}) and elem Cl",
        f"color pub_elem_p, ({selection}) and elem P",
    ]


def build_pml_script(
    summary: StructureSummary,
    *,
    preset: str,
    palette: str,
    out_prefix: Path,
    width: int,
    height: int,
    dpi: int,
    transparent: bool,
    surface_transparency: float | None,
    cavity: bool,
    ligand_expr: str | None,
    receptor_chain: str | None,
    binder_chain: str | None,
    pocket_cutoff: float,
    show_labels: bool,
    reference_path: Path | None,
    align_method: str,
    rotations: list[str],
    view_matrix: str | None,
) -> str:
    pal = PALETTES[palette]
    png_path = out_prefix.with_suffix(".png")
    pse_path = out_prefix.with_suffix(".pse")
    lig_sel = _select_ligand_expr(summary, ligand_expr)

    lines: list[str] = [
        "reinitialize",
        f"load {_pml_quote(summary.structure_path)}, model",
        "remove solvent",
        "remove hydro and (elem C extend 1)",
        "dss model",
        *_palette_declarations(palette),
        "bg_color white",
        f"set ray_opaque_background, {0 if transparent else 1}",
        "set orthoscopic, 1",
        "set depth_cue, 0",
        "set antialias, 2",
        "set cartoon_fancy_helices, 1",
        "set cartoon_smooth_loops, 1",
        "set cartoon_discrete_colors, 1",
        "set cartoon_sampling, 14",
        "set cartoon_loop_radius, 0.22",
        "set cartoon_oval_width, 0.22",
        "set cartoon_highlight_color, 0xE3E7ED",
        "set cartoon_side_chain_helper, 1",
        "set stick_radius, 0.16",
        "set stick_h_scale, 1.0",
        "set valence, 1",
        "set surface_quality, 2",
        "set transparency_mode, 2",
        "set label_font_id, 7",
        "set label_size, 15",
        "set label_color, 0x1F2933",
        "set label_outline_color, white",
        "set label_shadow_mode, 0",
    ]

    if preset == "silhouette":
        lines.extend([
            "set ray_trace_mode, 1",
            "set ray_trace_color, 0x2B2F36",
            "set ray_trace_gain, 0.12",
            "set ray_shadow, 0",
            "set ambient, 0.58",
            "set direct, 0.45",
            "set specular, 0.05",
            "set light_count, 4",
        ])
    elif preset == "surface":
        lines.extend([
            "set ray_trace_mode, 1",
            "set ray_trace_color, 0x45505C",
            "set ray_trace_gain, 0.08",
            "set ray_shadow, 1",
            "set ray_shadow_decay_factor, 0.10",
            "set ray_shadow_decay_range, 2.0",
            "set ambient, 0.44",
            "set direct, 0.55",
            "set specular, 0.15",
            "set shininess, 12",
            "set light_count, 6",
        ])
    else:
        lines.extend([
            "set ray_trace_mode, 1",
            "set ray_trace_color, 0x333B44",
            "set ray_trace_gain, 0.10",
            "set ray_shadow, 1",
            "set ray_shadow_decay_factor, 0.12",
            "set ray_shadow_decay_range, 2.0",
            "set ambient, 0.38",
            "set direct, 0.60",
            "set specular, 0.22",
            "set shininess, 15",
            "set light_count, 4",
        ])

    lines.append("hide everything, model")

    poly_chains = [c for c in summary.chains if c.kind in ("protein", "peptide", "nucleic")]
    chain_count = len(pal["chains"])

    if preset in ("complex", "silhouette"):
        lines.append("show cartoon, model and polymer")
        for idx, chain in enumerate(poly_chains):
            color_name = f"pub_chain_{(idx % chain_count) + 1}"
            lines.append(f"color {color_name}, model and chain {chain.chain_id} and polymer")
        if surface_transparency is not None:
            lines.extend([
                "show surface, model and polymer",
                f"set transparency, {surface_transparency:.2f}, model",
            ])
        lines.extend([
            f"select lig, model and ({lig_sel})",
            "show sticks, lig",
            "set stick_radius, 0.20, lig",
            *_element_recolor_lines("lig", "pub_ligand_carbon"),
            "select metals, model and inorganic",
            "show spheres, metals",
            "set sphere_scale, 0.45, metals",
            "orient model",
            "zoom model, 4",
        ])

    elif preset == "pocket":
        lines.extend([
            "show cartoon, model and polymer",
            "color pub_receptor_muted, model and polymer",
            "set cartoon_transparency, 0.62, model and polymer",
            f"select lig, model and ({lig_sel})",
            "show sticks, lig",
            "set stick_radius, 0.20, lig",
            *_element_recolor_lines("lig", "pub_ligand_carbon"),
            f"select pocket, byres (model and polymer within {pocket_cutoff:.2f} of lig)",
            "show sticks, pocket",
            "set stick_radius, 0.15, pocket",
            *_element_recolor_lines("pocket", "pub_pocket_carbon"),
            "distance hbonds, lig, pocket, mode=2, cutoff=3.5",
            "color pub_hbond, hbonds",
            "set dash_radius, 0.055, hbonds",
            "set dash_gap, 0.32, hbonds",
            "set dash_length, 0.22, hbonds",
            "set dash_round_ends, 1, hbonds",
            "hide labels, hbonds",
            "select metals, model and inorganic within 6.0 of lig",
            "show spheres, metals",
            "set sphere_scale, 0.45, metals",
        ])
        if cavity:
            lines.extend([
                "create pocket_surf, model and polymer",
                "hide everything, pocket_surf",
                "show surface, pocket_surf",
                "set surface_cavity_mode, 2, pocket_surf",
                "color pub_receptor_muted, pocket_surf",
                f"set transparency, {(surface_transparency if surface_transparency is not None else 0.72):.2f}, pocket_surf",
            ])
        if show_labels:
            lines.extend([
                'label pocket and name CA, "%s%s" % (resn.capitalize(), resi)',
                "set label_position, [0, 0, 1.8]",
            ])
        lines.extend([
            "orient lig",
            "zoom lig or pocket, 3",
        ])

    elif preset == "plddt":
        t90, t70, t50 = (0.90, 0.70, 0.50) if summary.plddt_scale == "0-1" else (90.0, 70.0, 50.0)
        lines.extend([
            "show cartoon, model and polymer",
            "color plddt_vlow, model",
            f"color plddt_low, model and b > {t50}",
            f"color plddt_conf, model and b > {t70}",
            f"color plddt_vhigh, model and b > {t90}",
            f"select lig, model and ({lig_sel})",
            "show sticks, lig",
            "set stick_radius, 0.20, lig",
            "orient model",
            "zoom model, 4",
        ])

    elif preset == "peptide":
        rec, bnd = _select_receptor_and_binder(summary, receptor_chain, binder_chain)
        lines.append("show cartoon, model and polymer")
        if rec:
            lines.extend([
                f"select receptor, model and chain {rec} and polymer",
                "color pub_receptor_muted, receptor",
                "show surface, receptor",
                f"set transparency, {(surface_transparency if surface_transparency is not None else 0.65):.2f}, receptor",
            ])
        if bnd:
            lines.extend([
                f"select peptide, model and chain {bnd}",
                "color pub_peptide_accent, peptide",
                "set cartoon_tube_radius, 0.32, peptide",
                "show sticks, peptide and not (name C+O+N and not resn PRO)",
                "set stick_radius, 0.14, peptide",
                *_element_recolor_lines("peptide", "pub_peptide_accent"),
            ])
            non_std = sorted({rn for c in summary.chains if c.chain_id in bnd.split("+") for rn in c.non_standard})
            if non_std:
                resn_expr = "+".join(non_std)
                lines.extend([
                    f"select non_natural, peptide and resn {resn_expr}",
                    "show sticks, non_natural",
                    "set stick_radius, 0.20, non_natural",
                    *_element_recolor_lines("non_natural", "pub_non_natural"),
                ])
            if rec:
                lines.extend([
                    f"select rec_iface, byres (receptor within {pocket_cutoff:.2f} of peptide)",
                    "show sticks, rec_iface",
                    "set stick_radius, 0.14, rec_iface",
                    *_element_recolor_lines("rec_iface", "pub_pocket_carbon"),
                    "distance iface_hbonds, peptide, rec_iface, mode=2, cutoff=3.5",
                    "color pub_hbond, iface_hbonds",
                    "set dash_radius, 0.055, iface_hbonds",
                    "set dash_gap, 0.32, iface_hbonds",
                    "hide labels, iface_hbonds",
                ])
                if show_labels:
                    lines.append('label (rec_iface or peptide) and name CA, "%s%s" % (resn.capitalize(), resi)')
            lines.extend([
                "orient peptide",
                "zoom peptide, 6",
            ])
        else:
            lines.extend([
                "color pub_peptide_accent, model and polymer",
                "orient model",
                "zoom model, 4",
            ])

    elif preset == "align":
        ref = reference_path or (Path(summary.template_path) if summary.template_path else None)
        if ref is None or not ref.is_file():
            raise ValueError("Preset 'align' requires --reference <file> (or a .vbio archive containing a template).")
        lines.extend([
            f"load {_pml_quote(ref)}, reference",
            "remove reference and solvent",
            "remove reference and hydro and (elem C extend 1)",
            "dss reference",
            "hide everything, reference",
            "show cartoon, reference and polymer",
            "color pub_ref_gray, reference",
            "set cartoon_transparency, 0.35, reference",
            "show cartoon, model and polymer",
            "color pub_chain_1, model and polymer",
            f"select lig, model and ({lig_sel})",
            "show sticks, lig",
            "set stick_radius, 0.20, lig",
            *_element_recolor_lines("lig", "pub_ligand_carbon"),
            f"python\nfrom pymol import cmd\nres = cmd.{align_method}('model and polymer', 'reference and polymer')\nprint('ALIGN_RESULT=' + repr(res))\npython end",
            "orient model or reference",
            "zoom model or reference, 4",
        ])

    elif preset == "surface":
        lines.append("show surface, model and polymer")
        for idx, chain in enumerate(poly_chains):
            color_name = f"pub_chain_{(idx % chain_count) + 1}"
            lines.append(f"color {color_name}, model and chain {chain.chain_id} and polymer")
        if surface_transparency is not None:
            lines.append(f"set transparency, {surface_transparency:.2f}, model")
        lines.extend([
            f"select lig, model and ({lig_sel})",
            "show sticks, lig",
            "set stick_radius, 0.20, lig",
            *_element_recolor_lines("lig", "pub_ligand_carbon"),
            "orient model",
            "zoom model, 4",
        ])

    for rot in rotations:
        axis, sep, angle = rot.partition(",")
        if axis.strip().lower() not in ("x", "y", "z") or not sep:
            raise ValueError(f"Invalid --rotate value '{rot}'; expected axis,degrees such as x,90.")
        lines.append(f"turn {axis.strip().lower()}, {float(angle):.2f}")

    if view_matrix:
        lines.append(f"set_view ({view_matrix})")

    lines.extend([
        "deselect",
        f"save {_pml_quote(pse_path)}",
        f"ray {width}, {height}",
        f"png {_pml_quote(png_path)}, width={width}, height={height}, dpi={dpi}, ray=1",
        "quit",
    ])
    return "\n".join(lines) + "\n"


def cmd_doctor(args: argparse.Namespace) -> int:
    pymol_bin = _find_pymol_binary(args.pymol_bin)
    conda_bin = shutil.which("conda")
    mamba_bin = shutil.which("mamba") or shutil.which("micromamba")
    ok, version = _probe_pymol_version(pymol_bin) if pymol_bin else (False, "")
    report = {
        "pymol_found": bool(pymol_bin),
        "pymol_bin": pymol_bin,
        "headless_ok": ok,
        "version": version if ok else None,
        "probe_detail": None if ok else (version or "pymol binary not found"),
        "mamba_bin": mamba_bin,
        "conda_bin": conda_bin,
        "install_commands": INSTALL_COMMANDS,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def cmd_inspect(args: argparse.Namespace) -> int:
    extract_dir = Path(args.extract_dir).expanduser().resolve() if args.extract_dir else (Path.cwd() / ".pymol-work" / args.input.stem)
    summary = inspect_structure(args.input.expanduser().resolve(), extract_dir, member_override=args.member)
    payload = {
        "source": summary.source,
        "structure_path": summary.structure_path,
        "format": summary.format,
        "workflow": summary.workflow,
        "backend": summary.backend,
        "template_path": summary.template_path,
        "chains": [
            {
                "chain_id": c.chain_id,
                "kind": c.kind,
                "residue_count": c.residue_count,
                "resn_sample": c.resn_sample,
                "non_standard": c.non_standard,
            }
            for c in summary.chains
        ],
        "ligands": summary.ligands,
        "metals": summary.metals,
        "bfactor_range": [summary.bfactor_min, summary.bfactor_max],
        "plddt_scale": summary.plddt_scale,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    out_prefix = args.out.expanduser().resolve()
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    extract_dir = out_prefix.parent / f"{out_prefix.name}_inputs"
    summary = inspect_structure(args.input.expanduser().resolve(), extract_dir, member_override=args.member)

    base_w, base_h, base_dpi = LAYOUTS[args.layout]
    width = args.width or base_w
    height = args.height or base_h
    dpi = args.dpi or base_dpi

    pml_text = build_pml_script(
        summary,
        preset=args.preset,
        palette=args.palette,
        out_prefix=out_prefix,
        width=width,
        height=height,
        dpi=dpi,
        transparent=args.transparent,
        surface_transparency=args.surface,
        cavity=args.cavity,
        ligand_expr=args.ligand,
        receptor_chain=args.receptor,
        binder_chain=args.binder,
        pocket_cutoff=args.pocket_cutoff,
        show_labels=args.labels,
        reference_path=args.reference.expanduser().resolve() if args.reference else None,
        align_method=args.align_method,
        rotations=args.rotate or [],
        view_matrix=args.view,
    )
    pml_path = out_prefix.with_suffix(".pml")
    pml_path.write_text(pml_text, encoding="utf-8")

    result: dict[str, Any] = {
        "preset": args.preset,
        "palette": args.palette,
        "structure": summary.structure_path,
        "pml": str(pml_path),
        "pse": str(out_prefix.with_suffix(".pse")),
        "png": str(out_prefix.with_suffix(".png")),
        "dimensions": [width, height],
        "dpi": dpi,
        "rendered": False,
    }
    if args.script_only:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    pymol_bin = _find_pymol_binary(args.pymol_bin)
    if not pymol_bin:
        raise ValueError(
            "PyMOL executable not found. Install with:\n"
            f"  {INSTALL_COMMANDS['mamba']}\n"
            f"or:\n  {INSTALL_COMMANDS['conda']}\n"
            f"The script has been saved to {pml_path}."
        )
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    proc = subprocess.run(
        [pymol_bin, "-cq", str(pml_path)],
        capture_output=True,
        text=True,
        timeout=args.timeout,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[-600:]
        raise ValueError(f"PyMOL exited with code {proc.returncode}: {detail}")
    match = re.search(r"ALIGN_RESULT=(.+)", proc.stdout)
    if match:
        result["align_result"] = match.group(1).strip()
    result["rendered"] = out_prefix.with_suffix(".png").is_file()
    result["pymol_bin"] = pymol_bin
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def cmd_gallery(_args: argparse.Namespace) -> int:
    print(
        json.dumps(
            {
                "presets": list(PRESETS),
                "palettes": {k: v["chains"][:5] for k, v in PALETTES.items()},
                "layouts": {k: {"width": w, "height": h, "dpi": d} for k, (w, h, d) in LAYOUTS.items()},
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and render publication-quality PyMOL figures.")
    sub = parser.add_subparsers(dest="command", required=True)

    doc = sub.add_parser("doctor", help="Check PyMOL installation and print conda/mamba install commands.")
    doc.add_argument("--pymol-bin", help="Explicit path to a pymol executable.")

    ins = sub.add_parser("inspect", help="Inspect chains, ligands, non-natural residues, and pLDDT scale.")
    ins.add_argument("input", type=Path, help="PDB, mmCIF, V-Bio result .zip, or .vbio workspace.")
    ins.add_argument("--member", help="Specific archive member when inspecting a .zip or .vbio.")
    ins.add_argument("--extract-dir", help="Directory where archived structures are extracted.")

    ren = sub.add_parser("render", help="Generate a .pml script and render publication PNG + .pse via PyMOL.")
    ren.add_argument("input", type=Path, help="PDB, mmCIF, V-Bio result .zip, or .vbio workspace.")
    ren.add_argument("--out", type=Path, required=True, help="Output prefix (writes <out>.pml, <out>.pse, <out>.png).")
    ren.add_argument("--preset", choices=PRESETS, default="complex")
    ren.add_argument("--palette", choices=tuple(PALETTES), default="nature")
    ren.add_argument("--layout", choices=tuple(LAYOUTS), default="hd")
    ren.add_argument("--width", type=int)
    ren.add_argument("--height", type=int)
    ren.add_argument("--dpi", type=int)
    ren.add_argument("--transparent", action="store_true", help="Transparent background for vector figure assembly.")
    ren.add_argument("--surface", type=float, help="Show semi-transparent surface at this transparency (0.0-1.0).")
    ren.add_argument("--cavity", action="store_true", help="Add pocket cavity surface in pocket preset.")
    ren.add_argument("--ligand", help="Ligand resn or PyMOL selection expression.")
    ren.add_argument("--receptor", help="Receptor chain ID(s), e.g. A or A+B.")
    ren.add_argument("--binder", help="Peptide/binder chain ID, e.g. B.")
    ren.add_argument("--pocket-cutoff", type=float, default=4.5)
    ren.add_argument("--labels", action="store_true", help="Show outlined CA residue labels in pocket/peptide presets.")
    ren.add_argument("--reference", type=Path, help="Reference structure for align preset.")
    ren.add_argument("--align-method", choices=("align", "super", "cealign"), default="align")
    ren.add_argument("--rotate", action="append", help="Rotate camera after orient, e.g. --rotate y,90 (repeatable).")
    ren.add_argument("--view", help="Comma-separated 18-value PyMOL set_view matrix.")
    ren.add_argument("--member", help="Specific archive member when input is .zip or .vbio.")
    ren.add_argument("--pymol-bin", help="Explicit path to a pymol executable.")
    ren.add_argument("--timeout", type=int, default=300)
    ren.add_argument("--script-only", action="store_true", help="Write .pml script without running PyMOL.")

    sub.add_parser("gallery", help="List presets, journal palettes, and standard print layouts.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return cmd_doctor(args)
        if args.command == "inspect":
            return cmd_inspect(args)
        if args.command == "render":
            return cmd_render(args)
        return cmd_gallery(args)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"pymol_fig: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
