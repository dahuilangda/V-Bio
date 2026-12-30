from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .common import SOLVENT_RESN, STANDARD_AA, new_object_name, require_atoms

COLORS = {
    "hydrogen_bond": "456F84", "hydrophobic_interaction": "98836C", "salt_bridge": "976176",
    "pi_stack": "69618C", "pi_cation_interaction": "826285", "halogen_bond": "577865",
    "water_bridge": "68969C", "metal_complex": "6E767E",
}
MODES = ("auto", "peptide", "small-molecule")
Residue = tuple[str, str, str]


def plip_executable() -> str | None:
    configured = os.environ.get("PLIP_BIN")
    if configured:
        return shutil.which(os.path.expanduser(configured))
    folder = Path.home() / ".local" / "share" / "vbio" / "plip"
    return shutil.which("plip") or shutil.which(str(folder / "bin" / "plip"))


def _pdb(model: Any, ligand: set[int], peptide: bool) -> tuple[str, dict[tuple[str, int], Residue], set[str]]:
    chains: dict[str, str] = {}
    numbers: dict[tuple[str, str, str, str], int] = {}
    original: dict[tuple[str, int], Residue] = {}
    aliases: dict[str, str] = {}
    count: Counter[str] = Counter()
    modifications, records, members = [], [], set()
    conformers: dict[tuple[str, str, str], str] = {}
    used = {a.resn for a in model.atom}
    codes = (f"X{i:02X}" for i in range(256) if f"X{i:02X}" not in used)
    if len(model.atom) > 99999:
        raise ValueError("PLIP requires fewer than 100,000 atoms. Narrow the selections.")
    for serial, atom in enumerate(model.atom, 1):
        if atom.alt and conformers.setdefault((atom.segi, atom.chain, atom.resi), atom.alt) != atom.alt:
            raise ValueError("Choose one alternate conformation per residue before running PLIP.")
        binder = atom.index in ligand
        if binder:
            chain = "Z"
        else:
            if atom.chain not in chains:
                if len(chains) >= 25:
                    raise ValueError("PLIP supports up to 25 receptor chains in this view.")
                chains[atom.chain] = chr(65 + len(chains))
            chain = chains[atom.chain]
        resn = atom.resn
        if not re.fullmatch("[A-Za-z0-9]{1,3}", resn):
            if resn not in aliases:
                code = next(codes, None)
                if code is None:
                    raise ValueError("Too many distinct long residue codes for PLIP.")
                aliases[resn] = code
            resn = aliases[resn]
        key = chain, atom.segi, atom.chain, atom.resi
        het = binder and not peptide or resn in SOLVENT_RESN
        if key not in numbers:
            count[chain] += 1
            if count[chain] > 9999:
                raise ValueError("PLIP supports up to 9,999 residues per chain.")
            numbers[key] = count[chain]
            original[chain, count[chain]] = (atom.chain, atom.resn, atom.resi)
            if not het and (resn not in STANDARD_AA or atom.hetatm):
                modifications.append(f"MODRES TEMP {resn:>3} {chain} {count[chain]:4}  UNK")
            if binder:
                members.add(f"{resn}:Z:{count[chain]}")
        if len(atom.name) > 4 or any(not math.isfinite(x) or len(f"{x:.3f}") > 8 for x in atom.coord):
            raise ValueError("An atom name or coordinate exceeds the PDB field width required by PLIP.")
        name = (" " + atom.name if len(atom.symbol) == 1 and len(atom.name) < 4 else atom.name)
        xyz = "".join(f"{x:8.3f}" for x in atom.coord)
        record = "HETATM" if het else "ATOM"
        records.append(f"{record:<6}{serial:5} {name:<4} {resn:>3} {chain}{numbers[key]:4}    {xyz}  1.00  0.00          {atom.symbol:>2}  ")
    for bond in model.bond:
        i, j = bond.index
        if model.atom[i].index in ligand or model.atom[j].index in ligand:
            records.append(f"CONECT{i + 1:5}" + f"{j + 1:5}" * (bond.order if bond.order in (2, 3) else 1))
    return "\n".join([*modifications, *records, "END", ""]), original, members


def _run(executable: str, pdb: str, peptide: bool, nohydro: bool) -> ET.Element:
    with tempfile.TemporaryDirectory(prefix="pymol-plip-") as directory:
        root = Path(directory)
        (root / "complex.pdb").write_text(pdb, encoding="ascii")
        args = [executable, "-f", "complex.pdb", "-x", "-o", ".", "--name", "report", "--maxthreads", "1", "-q"]
        if peptide:
            args += ["--keepmod", "--peptides", "Z"]
        if nohydro:
            args.append("--nohydro")
        try:
            proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            raise ValueError("PLIP timed out after 180 seconds. Narrow the selections.") from None
        if proc.returncode or not (root / "report.xml").is_file():
            reason = (proc.stderr or proc.stdout).strip()[-500:]
            raise ValueError(f"PLIP did not produce a report. {reason}")
        try:
            return ET.parse(root / "report.xml").getroot()
        except ET.ParseError:
            raise ValueError("PLIP produced invalid XML.") from None


def _parse(report: ET.Element, original: dict[tuple[str, int], Residue], expected: set[str]) -> list[dict[str, Any]]:
    sites = [site for site in report.findall("bindingsite") if site.findtext("identifiers/chain") == "Z"]
    found = {member.text for site in sites for member in site.findall("identifiers/members/member")}
    if found != expected:
        raise ValueError(f"PLIP recognized {len(found & expected)} of {len(expected)} ligand residues. Check the selection and --mode.")

    def residue(entry: ET.Element, suffix: str) -> dict[str, str]:
        key = entry.findtext("reschain" + suffix), int(entry.findtext("resnr" + suffix, "0"))
        if key not in original or (key[0] == "Z") != bool(suffix):
            raise ValueError(f"Unmapped PLIP residue {key}. Check the report before interpreting contacts.")
        chain, resn, resi = original[key]
        return {"chain": chain, "resn": resn, "resi": resi}

    rows = []
    for site in sites:
        for entry in site.findall("interactions/*/*"):
            if entry.tag not in COLORS:
                raise ValueError(f"Unsupported PLIP interaction type '{entry.tag}'.")
            coordinates = [[float(point.findtext(axis, "nan")) for axis in "xyz"]
                           for name in ("protcoo", "watercoo", "ligcoo") if (point := entry.find(name)) is not None]
            if len(coordinates) < 2 or not all(math.isfinite(x) for point in coordinates for x in point):
                raise ValueError(f"Invalid coordinates for PLIP {entry.tag}.")
            row = {"type": entry.tag, "receptor": residue(entry, ""), "ligand": residue(entry, "_lig"), "points": coordinates}
            for tag, key in (("dist", "distance"), ("dist_d-a", "distance"), ("centdist", "centroid_distance"),
                             ("dist_a-w", "acceptor_water_distance"), ("dist_d-w", "donor_water_distance"),
                             ("don_angle", "donor_angle"), ("angle", "angle")):
                if entry.findtext(tag):
                    row[key] = float(entry.findtext(tag))
            if entry.findtext("protisdon"):
                row["donor"] = "receptor" if entry.findtext("protisdon") == "True" else "ligand"
            rows.append(row)
    return rows


def _draw(cmd: Any, name: str, rows: list[dict[str, Any]]) -> None:
    from pymol import cgo

    shapes = []
    for row in rows:
        color = cmd.get_color_tuple("0x" + COLORS[row["type"]])
        for a, b in zip(row["points"], row["points"][1:]):
            steps = max(1, round(math.dist(a, b) / 0.48))
            delta = [(y - x) / steps for x, y in zip(a, b)]
            for i in range(steps):
                ends = [x + (i + t) * d for t in (0.2, 0.8) for x, d in zip(a, delta)]
                shapes.extend([cgo.CYLINDER, *ends, 0.045, *color, *color])
    cmd.load_cgo(shapes, name, state=cmd.get_state(), zoom=0)


def plip(cmd: Any, receptor: str, ligand: str, mode: str = "auto", show_name: str | None = None,
         types: list[str] | None = None, nohydro: bool = False) -> dict[str, Any]:
    executable = plip_executable()
    if not executable:
        raise ValueError("PLIP is unavailable. Install it separately and set PLIP_BIN before starting PyMOL.")
    if mode not in MODES or set(types or []) - COLORS.keys():
        raise ValueError("Invalid PLIP mode or interaction type. Run 'plip --help'.")
    if show_name:
        show_name = new_object_name(cmd, show_name)
    receptor = f"({receptor}) and q > 0"
    ligand = f"({ligand}) and q > 0 and not solvent"
    require_atoms(cmd, receptor)
    require_atoms(cmd, ligand)
    scope = f"({receptor}) or ({ligand})"
    if len(cmd.get_object_list(scope)) != 1 or cmd.count_atoms(f"({receptor}) and ({ligand})"):
        raise ValueError("Use two non-overlapping selections in the same structure.")
    peptide = mode == "peptide" or (mode == "auto" and cmd.count_atoms(f"({ligand}) and polymer.protein and name CA") >= 2)
    indexes = {index for _, index in cmd.index(ligand)}
    state = cmd.get_state()
    model = cmd.get_model(scope, state=state)
    if not indexes or not indexes.issubset({a.index for a in model.atom}) or len(model.atom) <= len(indexes):
        raise ValueError("Both PLIP selections must be present in the current state.")
    pdb, original, expected = _pdb(model, indexes, peptide)
    report = _run(executable, pdb, peptide, nohydro)
    rows = _parse(report, original, expected)
    if types:
        rows = [row for row in rows if row["type"] in types]
    if show_name and rows:
        _draw(cmd, show_name, rows)
    return {"version": report.findtext("plipversion"), "state": state, "mode": "peptide" if peptide else "small-molecule",
            "ligand_residues": len(expected), "added_hydrogens": not nohydro, "counts": dict(Counter(row["type"] for row in rows)),
            "interactions": rows, "object": show_name if rows else None}
