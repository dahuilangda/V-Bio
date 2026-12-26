#!/usr/bin/env python3
"""RFD4-Proteina adapter: input staging, spec construction, candidate extraction and bicyclic design geometry."""
from __future__ import annotations

import base64
import functools
import math
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np


def residue_parents() -> Dict[str, str]:
    from backend.runtime.peptide_design_backend import PEPTIDE_PRESET_BASE_RESIDUE

    return dict(PEPTIDE_PRESET_BASE_RESIDUE)

CLOSURE_TOL = 0.1
MIN_CLOSURE_RESIDUES = 4

AA3_TO_AA1 = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C",
    "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I",
    "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P",
    "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V",
}
AA1_TO_AA3 = {v: k for k, v in AA3_TO_AA1.items()}

B_C_N, A_CA_C_N = 1.329, math.radians(116.2)
B_N_CA, A_C_N_CA = 1.458, math.radians(121.7)
B_CA_C, A_N_CA_C = 1.525, math.radians(111.2)
B_CA_C_O, A_CA_C_O = 1.23, math.radians(120.8)
B_CA_CB, A_N_CA_CB = 1.53, math.radians(110.5)
T_C_N_CA_CB = math.radians(-122.6)


def stage_target(input_dir: Path, template_inputs: Optional[List[dict]]) -> Path:
    """Persist the RFD4 target structure (first uploaded template)."""
    for idx, template in enumerate(template_inputs or []):
        content_b64 = template.get("content_base64")
        if not content_b64:
            continue
        try:
            raw = base64.b64decode(content_b64)
        except Exception as exc:
            raise ValueError(f"靶标结构解码失败: {exc}") from exc
        target_path = input_dir / "target.cif"
        fmt = str(template.get("format") or "").lower()
        suffix = Path(str(template.get("file_name") or f"target_{idx}")).suffix.lower()
        if fmt == "pdb" or suffix == ".pdb":
            target_path.write_text(pdb_to_mmcif(raw), encoding="utf-8")
        else:
            target_path.write_bytes(raw)
        return target_path
    raise ValueError(
        "RFD4 生成任务需要靶标坐标：请上传靶标结构（template_files），"
        "或先提交预测任务再将产物结构作为输入。")


def pdb_to_mmcif(raw: bytes) -> str:
    import gemmi

    structure = gemmi.read_structure_string(raw.decode("utf-8", errors="replace"))
    if not len(structure) or not any(len(chain) for chain in structure[0]):
        raise ValueError("靶标结构为空：文件中没有原子记录。")
    structure.setup_entities()
    structure.remove_alternative_conformations()
    structure.remove_ligands_and_waters()
    structure.remove_empty_chains()
    if not len(structure[0]):
        raise ValueError("靶标结构没有聚合物原子：去除配体和水后为空。")
    _adopt_author_labels(structure)
    structure.entities.clear()
    structure.setup_entities()
    return structure.make_mmcif_document().as_string()


def _adopt_author_labels(structure) -> None:
    model = structure[0]
    free = iter(name for name in string.ascii_uppercase
                if name not in {chain.name for chain in model})
    for chain in model:
        if not chain.name:
            chain.name = next(free, "")
            if not chain.name:
                raise ValueError("靶标结构含有未命名链，且没有可分配的单字母链名。")
        for residue in chain:
            residue.subchain = chain.name
            residue.label_seq = residue.seqid.num


def target_chain_range(target_cif: Path, expected_length: int) -> Tuple[str, int, int]:
    """First polymer chain of the staged target as (chain name, first residue number, last residue number) in author numbering"""
    import gemmi

    structure = gemmi.read_structure(str(target_cif))
    structure.setup_entities()
    structure.remove_ligands_and_waters()
    chains = [chain for chain in structure[0] if len(chain) > 0]
    if not chains:
        raise ValueError(f"靶标结构没有聚合物链：{target_cif}")
    chain = chains[0]
    residues = [residue for residue in chain if residue.het_flag != "H"]
    if not residues:
        raise ValueError(f"靶标结构首链 {chain.name} 没有聚合物残基：{target_cif}")
    numbers = [residue.seqid.num for residue in residues]
    first, last = numbers[0], numbers[-1]
    if len(residues) != expected_length:
        raise ValueError(
            f"靶标结构首链 {chain.name} 有 {len(residues)} 个残基，与 yaml 靶标序列长度 "
            f"{expected_length} 不一致；请确认上传的靶标结构，或在 rfd4_spec 中显式指定 contig。")
    if numbers != list(range(first, last + 1)):
        raise ValueError(
            f"靶标链 {chain.name} 的残基编号不连续（{first}-{last} 共 {len(residues)} 个残基），"
            "无法生成默认 contig；请在 rfd4_spec 中显式指定。")
    return chain.name, first, last


def default_spec(target_length: int, contig_override: str = "",
                 target_cif: Optional[Path] = None) -> str:
    """Linear binder spec: target backbone rigid, target identity pinned, binder length from RFD4_CONTIG or the 12-22 default."""
    import yaml

    chain, first, last = "A", 1, target_length
    if target_cif is not None:
        chain, first, last = target_chain_range(target_cif, target_length)
    spec = {
        "binder": {
            "input": "/workspace/input/target.cif",
            "contig": str(contig_override or "").strip()
                      or f"12-22, /0, {chain}{first}-{last}",
            "conditions": {
                "C_CRDGRP": {"1": [{"select": f"sel('{chain}/*/*/[N,CA,C,O]')"}]},
                "C_SEQ": {"true": [{"select": f"sel('{chain}')"}]},
            },
        }
    }
    return yaml.safe_dump(spec, sort_keys=False)


def build_spec(stem: str, seed_len: int, has_ncaa: bool, pep_len: int,
               target_chains: Sequence[Tuple[str, int]],
               centroids: Dict[str, Tuple[float, float, float]],
               pinned: Sequence[int] = ()) -> str:
    """Bicyclic RFD4 spec."""
    seed_end = 1 + seed_len
    fixed = [f"sel('B/*/1')", f"sel('B/*/[2-{seed_end}]')",
             f"sel('B/*/{seed_end + 1}')"]
    if has_ncaa:
        fixed.append(f"sel('B/*/{seed_end + 2}')")
    fixed += [f"sel('B/*/{position}')" for position in sorted(set(pinned))]
    fixed.append(f"sel('B/*/{pep_len}')")
    cseq_lines = "\n".join(f'        - {{select: "{s}"}}' for s in fixed)
    contig = f"B1-{pep_len}, /0, C1, /0, " + ", /0, ".join(
        f"{c}1-{n}" for c, n in target_chains)
    cent_lines = "\n".join(
        f'      "{v[0]:.3f},{v[1]:.3f},{v[2]:.3f}":\n'
        f'        - {{select: "sel(\'{name}\')"}}'
        for name, v in sorted(centroids.items()))
    target_crd = "\n".join(
        f'        - {{select: "sel(\'{c}/*/*/[N,CA,C,O]\')"}}' for c, _n in target_chains)
    target_cseq = "\n".join(
        f'        - {{select: "sel(\'{c}\')"}}' for c, _n in target_chains)
    return f"""# {stem}
{stem}:
  input: /workspace/input/target.cif
  contig: "{contig}"
  conditions:
    C_SEQ:
      true:
        - {{select: "sel('C')"}}
{cseq_lines}
{target_cseq}
    C_CRD:
      true:
        - {{select: "sel('C')"}}
        - {{select: "sel('B/CYS/*/SG')"}}
    C_CENTROID:
{cent_lines}
    C_CRDGRP:
      1:
{target_crd}
"""


def candidates_from_summary(summary: Dict[str, Any]) -> List[Dict[str, str]]:
    """summary.json -> candidate binders (shortest polymer chain per output, same convention as verify_designs.py)."""
    candidates: List[Dict[str, str]] = []
    for entry in summary.get("outputs") or []:
        if not isinstance(entry, dict):
            continue
        chains = entry.get("chains") or {}
        polymers = [
            (name, str(info.get("sequence") or ""))
            for name, info in chains.items()
            if isinstance(info, dict) and "[" not in str(info.get("sequence") or "")
            and str(info.get("sequence") or "").strip()
        ]
        if not polymers:
            continue
        _name, sequence = min(polymers, key=lambda item: len(item[1]))
        label = Path(str(entry.get("file") or "")).stem or f"binder_{len(candidates) + 1}"
        candidates.append({"label": label, "sequence": sequence})
    return candidates


def binder_from_cif_text(
    cif_text: str,
    residues: Optional[Mapping[str, Tuple[str, str]]] = None,
) -> Tuple[str, List[Dict[str, Any]], List[int]]:
    """Extract the shortest polymer chain of a generated structure: one-letter
    sequence, NCAA modifications, Cys positions."""
    import gemmi
    st = gemmi.read_structure_string(cif_text)
    st.setup_entities()
    st.remove_alternative_conformations()
    polymers = [c for c in st[0] if sum(1 for r in c if r.het_flag != "H") >= 3]
    if not polymers:
        raise ValueError("no polymer chain in generated structure")
    lengths = [sum(1 for r in c if r.het_flag != "H") for c in polymers]
    shortest = min(lengths)
    if lengths.count(shortest) > 1:
        raise ValueError("ambiguous binder: multiple shortest polymer chains")
    chain = polymers[lengths.index(shortest)]
    letters: List[str] = []
    mods: List[Dict[str, Any]] = []
    cys: List[int] = []
    unknown: List[str] = []
    seeded = {str(engine).strip().upper(): (str(code).strip().upper(), str(parent).strip().upper()[:1] or "A")
              for engine, (code, parent) in (residues or {}).items()}
    for res in chain:
        if res.het_flag == "H":
            continue
        name = res.name.strip().upper()
        pos = len(letters) + 1
        parents = residue_parents()
        if name in seeded:
            code, parent = seeded[name]
            mods.append({"position": pos, "ccd": code, "baseResidue": parent})
            letters.append(parent)
        elif name not in AA3_TO_AA1 and name in parents:
            mods.append({"position": pos, "ccd": name, "baseResidue": parents[name]})
            letters.append(parents[name])
        elif name in AA3_TO_AA1:
            letters.append(AA3_TO_AA1[name])
            if name == "CYS":
                cys.append(pos)
        else:
            unknown.append(name)
    if unknown:
        raise ValueError(f"unrecognized residues in binder chain: {sorted(set(unknown))}")
    return "".join(letters), mods, cys


def _centroid(points: np.ndarray) -> np.ndarray:
    return points.mean(axis=0)


def _nerf(a, b, c, bond: float, angle: float, torsion: float) -> np.ndarray:
    """NeRF: fourth atom from three preceding atoms plus bond/angle/torsion."""
    a, b, c = map(np.asarray, (a, b, c))
    bc = c - b
    bc = bc / np.linalg.norm(bc)
    n = np.cross(b - a, bc)
    nn = np.linalg.norm(n)
    if nn < 1e-8:
        m = np.cross(bc, np.array([1.0, 0.0, 0.0]))
        if np.linalg.norm(m) < 1e-8:
            m = np.cross(bc, np.array([0.0, 1.0, 0.0]))
        n = m / np.linalg.norm(m)
    else:
        n = n / nn
    m = np.cross(n, bc)
    d = np.array([-bond * math.cos(angle),
                  bond * math.cos(torsion) * math.sin(angle),
                  bond * math.sin(torsion) * math.sin(angle)])
    return c + d[0] * bc + d[1] * m + d[2] * n


def _closure_segment(start_n, start_ca, start_c, target_n, n, obstacles):
    """Grow n residues between an anchor carbonyl C and the next anchor amide N."""
    from scipy.optimize import minimize

    def chain_from(t):
        out = []
        prev_n, prev_ca, prev_c = start_n, start_ca, start_c
        for i in range(n):
            phi, psi = t[2 * i], t[2 * i + 1]
            cur_n = _nerf(prev_n, prev_ca, prev_c, B_C_N, A_CA_C_N, psi)
            cur_ca = _nerf(prev_ca, prev_c, cur_n, B_N_CA, A_C_N_CA, math.pi)
            cur_c = _nerf(prev_c, cur_n, cur_ca, B_CA_C, A_N_CA_C, phi)
            cur_o = _nerf(cur_n, cur_ca, cur_c, B_CA_C_O, A_CA_C_O, psi + math.pi)
            cur_cb = _nerf(cur_c, cur_n, cur_ca, B_CA_CB, A_N_CA_CB, T_C_N_CA_CB)
            out.append({"N": cur_n, "CA": cur_ca, "C": cur_c,
                        "O": cur_o, "CB": cur_cb})
            prev_n, prev_ca, prev_c = cur_n, cur_ca, cur_c
        return out

    obst = np.asarray(obstacles)

    def closure_cost(t):
        last = chain_from(t)[-1]
        d = np.linalg.norm(last["C"] - target_n)
        v1, v2 = last["CA"] - last["C"], target_n - last["C"]
        ang = math.acos(np.clip(np.dot(v1, v2) /
                                (np.linalg.norm(v1) * np.linalg.norm(v2)), -1, 1))
        return 400.0 * (d - B_C_N) ** 2 + 20.0 * (ang - A_CA_C_N) ** 2

    def full_cost(t, reg=0.02):
        s = closure_cost(t)
        seg = chain_from(t)
        pts = np.array([p for r in seg for p in r.values()])
        idx = np.repeat(np.arange(n), 5)
        dd = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=-1)
        clash = (np.abs(idx[:, None] - idx[None, :]) >= 2) & (dd < 2.5)
        if clash.any():
            s += 15.0 * float(((2.5 - dd[clash]) ** 2).sum())
        do = np.linalg.norm(pts[:, None, :] - obst[None, :, :], axis=-1)
        hit = do < 2.9
        if hit.any():
            s += 15.0 * float(((2.9 - do[hit]) ** 2).sum())
        t = np.asarray(t)
        target = np.tile([math.radians(-120), math.radians(130)], n)
        return s + reg * float(((t - target) ** 2).sum())

    seeds = [np.tile([math.radians(-60), math.radians(-45)], n),
             np.tile([math.radians(-75), math.radians(145)], n),
             np.tile([math.radians(-120), math.radians(130)], n)]
    bounds = [(-math.pi, math.pi)] * (2 * n)
    best = None
    for t0 in seeds:
        r = minimize(closure_cost, t0, method="L-BFGS-B", bounds=bounds,
                     options={"maxiter": 200})
        r = minimize(full_cost, r.x, method="L-BFGS-B", bounds=bounds,
                     options={"maxiter": 250})
        if best is None or r.fun < best.fun:
            best = r
    seg = chain_from(best.x)
    return seg, float(np.linalg.norm(seg[-1]["C"] - target_n))


def load_anchor_skeleton(runtime_dir: Path, linker_ccd: str) -> Tuple[Dict[int, Dict[str, np.ndarray]], List[Tuple[str, np.ndarray]]]:
    """Load the bicyclic anchor skeleton asset for a linker: the verified fold's three anchor Cys plus the linker's heavy atoms."""
    import gemmi
    path = runtime_dir / "rfd4_assets" / f"bicyc_anchor_{linker_ccd}.cif"
    if not path.is_file():
        raise ValueError(f"双环锚定骨架资产缺失：{path}")
    blk = gemmi.cif.read(str(path)).sole_block()
    anchors: Dict[int, Dict[str, np.ndarray]] = {}
    linker: List[Tuple[str, np.ndarray]] = []
    for row in blk.find("_atom_site.",
                        ["label_atom_id", "label_comp_id", "label_asym_id",
                         "label_seq_id", "Cartn_x", "Cartn_y", "Cartn_z"]):
        pos = np.array([float(row[4]), float(row[5]), float(row[6])])
        if row[2] == "C":
            linker.append((row[0], pos))
        else:
            anchors.setdefault(int(row[3]), {})[row[0]] = pos
    required = {"N", "CA", "C", "O", "CB", "SG"}
    for idx, atoms in anchors.items():
        missing = required - set(atoms)
        if missing:
            raise ValueError(f"锚定骨架 Cys{idx} 缺少原子: {sorted(missing)}")
    if set(anchors) != {1, 2, 3} or len(linker) < 3:
        raise ValueError(f"锚定骨架资产不完整: anchors={sorted(anchors)}, linker={len(linker)}")
    return anchors, linker


SEED_CHAINS = tuple("DEFGHIJKLMNOPQRSTUVWXYZ")
SEED_PREFIX = "X"
SEED_SPACING = 3.8
SEED_SPACING_STEPS = 3
SEED_CLEARANCE = 7.0
SEED_AXIS_RADIUS = 8.0
BACKBONE_ATOMS = ("N", "CA", "C", "O")


@dataclass(frozen=True)
class SeedResidue:
    code: str
    alias: str
    parent: str
    atoms: Dict[str, np.ndarray]
    elements: Dict[str, str]


def seed_chain_names(taken: Iterable[str], count: int) -> List[str]:
    reserved = {"A", "B", "C"} | {str(name).strip().upper() for name in taken}
    free = [name for name in SEED_CHAINS if name not in reserved]
    if len(free) < count:
        raise ValueError("no chain name left for the fixed residues of an RFD4 peptide.")
    return free[:count]


@functools.lru_cache(maxsize=1)
def dictionary_codes() -> frozenset:
    from backend.core.config import PROTENIX_COMMON_CACHE_DIR
    import gemmi

    dictionary = gemmi.cif.read(str(Path(PROTENIX_COMMON_CACHE_DIR) / "components.cif"))
    return frozenset(block.find_value("_chem_comp.id") for block in dictionary)


def seed_code(code: str, known: frozenset, taken: set) -> str:
    if code not in known:
        return code
    alias = code
    while alias in known or alias in taken:
        alias = SEED_PREFIX + alias
    return alias


def seed_aliases(codes: Iterable[str], known: frozenset) -> Dict[str, str]:
    taken = {str(code).strip().upper() for code in codes}
    aliases: Dict[str, str] = {}
    for code in sorted(taken):
        aliases[code] = seed_code(code, known, taken)
        taken.add(aliases[code])
    return aliases


def residue_parent(molecule: Mapping[str, Any]) -> str:
    base = str(molecule.get("base_residue") or molecule.get("baseResidue") or "").strip().upper()[:1]
    return base if base in AA3_TO_AA1.values() else "A"


def seed_molecules(molecules: Mapping[str, Mapping[str, Any]]) -> List[Dict[str, Any]]:
    aliases = seed_aliases(molecules, dictionary_codes())
    return [{"ccd": aliases[code], "smiles": str(molecules[code].get("smiles") or ""), "kind": "residue",
             "base_residue": residue_parent(molecules[code]), "backbone": molecules[code].get("backbone")}
            for code in sorted(aliases)]


def build_seed_residues(molecules: Mapping[str, Mapping[str, Any]]) -> Dict[str, SeedResidue]:
    import gemmi
    from backend.runtime.custom_ccd_builder import build_custom_ccd_bundle

    bundle, _built = build_custom_ccd_bundle(seed_molecules(molecules))
    columns = ["comp_id", "atom_id", "type_symbol", "charge", "pdbx_model_Cartn_x_ideal",
               "pdbx_model_Cartn_y_ideal", "pdbx_model_Cartn_z_ideal", "pdbx_leaving_atom_flag"]
    blocks = {block.find_value("_chem_comp.id"): block for block in gemmi.cif.read_string(bundle)}
    seeds: Dict[str, SeedResidue] = {}
    for code, alias in seed_aliases(molecules, dictionary_codes()).items():
        rows = [row for row in blocks[alias].find("_chem_comp_atom.", columns) if row[7] != "Y"]
        atoms = {row[1]: np.array([float(row[4]), float(row[5]), float(row[6])]) for row in rows}
        seeds[code] = SeedResidue(code, alias, residue_parent(molecules[code]), atoms,
                                  {row[1]: row[2].upper() for row in rows})
    return seeds


def residue_definition(molecules: Mapping[str, Mapping[str, Any]]) -> str:
    from backend.runtime.custom_ccd_builder import build_custom_ccd_bundle

    return component_categories(build_custom_ccd_bundle(seed_molecules(molecules))[0])


def component_categories(bundle: str) -> str:
    pair_tags: List[str] = []
    pair_rows: List[List[str]] = []
    loops: Dict[str, Tuple[List[str], List[str]]] = {}
    loop: Optional[Tuple[List[str], List[str]]] = None
    for line in bundle.splitlines():
        if line.startswith("data_"):
            pair_rows.append([])
            loop = None
        elif line == "loop_":
            loop = ([], [])
        elif line == "#":
            continue
        elif line.startswith("_") and loop is not None:
            loop = loops.setdefault(line.split(".")[0], loop)
            if line not in loop[0]:
                loop[0].append(line)
        elif line.startswith("_"):
            tag, value = line.split(None, 1)
            row = pair_rows[-1]
            if len(row) < len(pair_tags):
                if tag != pair_tags[len(row)]:
                    raise ValueError(f"component definitions disagree on the tag order: {tag} follows {row[-1]!r}")
            else:
                pair_tags.append(tag)
            row.append(value)
        elif loop is not None:
            loop[1].append(line)
    lines = ["loop_", *pair_tags, *(value for row in pair_rows for value in row), "#"]
    for tags, rows in loops.values():
        lines += ["loop_", *tags, *rows, "#"]
    return "\n".join(lines) + "\n"


def residue_elements(seeds: Iterable[SeedResidue]) -> Dict[Tuple[str, str], str]:
    elements: Dict[Tuple[str, str], str] = {}
    for seed in seeds:
        elements.update({(seed.alias, name): symbol for name, symbol in seed.elements.items()
                         if name not in BACKBONE_ATOMS})
        elements.update({(seed.alias, name): symbol for name, symbol in zip(BACKBONE_ATOMS, "NCCO")})
    return elements


def seed_names(molecules: Mapping[str, Mapping[str, Any]]) -> Dict[str, Tuple[str, str]]:
    aliases = seed_aliases(molecules, dictionary_codes())
    return {alias: (code, residue_parent(molecules[code])) for code, alias in aliases.items()}


def translated(seed: SeedResidue, centre: Sequence[float]) -> Dict[str, np.ndarray]:
    shift = np.asarray(centre, dtype=float) - _centroid(np.array(list(seed.atoms.values())))
    return {name: point + shift for name, point in seed.atoms.items()}


def superposed(seed: SeedResidue, backbone: Mapping[str, np.ndarray]) -> Dict[str, np.ndarray]:
    names = [name for name in ("N", "CA", "C") if name in seed.atoms]
    mobile = np.array([seed.atoms[name] for name in names])
    target = np.array([backbone[name] for name in names])
    mobile_centre, target_centre = _centroid(mobile), _centroid(target)
    rotation = np.eye(3)
    if len(names) == 3:
        u, _values, vt = np.linalg.svd((mobile - mobile_centre).T @ (target - target_centre))
        handedness = np.sign(np.linalg.det(vt.T @ u.T))
        rotation = vt.T @ np.diag([1.0, 1.0, handedness]) @ u.T
    placed = {name: (point - mobile_centre) @ rotation.T + target_centre
              for name, point in seed.atoms.items()}
    return {**{name: backbone[name] for name in BACKBONE_ATOMS if name in backbone},
            **{name: point for name, point in placed.items() if name not in BACKBONE_ATOMS}}


def target_atoms(target_cif: Path) -> np.ndarray:
    import gemmi
    blk = gemmi.cif.read(str(target_cif)).sole_block()
    return np.array([[float(row[0]), float(row[1]), float(row[2])] for row in blk.find(
        "_atom_site.", ["Cartn_x", "Cartn_y", "Cartn_z"])])


def _unit(vector: np.ndarray) -> np.ndarray:
    return vector / np.linalg.norm(vector)


def seed_frame(points: np.ndarray, pocket: Optional[Sequence[float]] = None) -> Tuple[np.ndarray, np.ndarray]:
    centre = _centroid(points)
    if pocket is None:
        outward = np.array([1.0, 0.0, 0.0])
        relative = points - centre
        along = relative @ outward
        across = np.linalg.norm(relative - np.outer(along, outward), axis=1)
        near = along[across < SEED_AXIS_RADIUS]
        reached = float(near.max()) if len(near) else float(along.max())
        origin = centre + outward * (reached + SEED_CLEARANCE)
    else:
        pocket_centre = np.asarray(pocket, dtype=float)
        outward = _unit(pocket_centre - centre)
        origin = pocket_centre + SEED_CLEARANCE * outward
    reference = np.array([0.0, 0.0, 1.0]) if abs(outward[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    return origin, _unit(np.cross(outward, reference))


def build_seed_skeleton(
    modifications: Mapping[int, str],
    molecules: Mapping[str, Mapping[str, Any]],
    origin: Sequence[float],
    axis: Sequence[float],
    chain: str,
) -> Dict[int, Tuple[str, int, SeedResidue]]:
    wanted = {str(code).strip().upper() for code in modifications.values()}
    missing = sorted(wanted - set(molecules))
    if missing:
        raise ValueError(f"RFD4 cannot place the fixed residues {missing}: the request carries no definition for them.")
    residues = build_seed_residues({code: molecules[code] for code in wanted})
    ordered = sorted(modifications.items())
    steps = [SEED_SPACING * min(later[0] - earlier[0], SEED_SPACING_STEPS)
             for earlier, later in zip(ordered, ordered[1:])]
    offsets = np.cumsum([0.0, *steps]) - sum(steps) / 2
    direction = _unit(np.asarray(axis, dtype=float))
    seeds: Dict[int, Tuple[str, int, SeedResidue]] = {}
    for index, ((position, code), offset) in enumerate(zip(ordered, offsets)):
        seed = residues[str(code).strip().upper()]
        seeds[position] = (chain, index + 1, SeedResidue(
            seed.code, seed.alias, seed.parent,
            translated(seed, np.asarray(origin, dtype=float) + offset * direction), seed.elements))
    return seeds


def write_seed_structure(
    path: Path,
    stem: str,
    seeds: Mapping[int, Tuple[str, int, SeedResidue]],
    target_cif: Path,
    molecules: Mapping[str, Mapping[str, Any]],
) -> Dict[str, Tuple[float, float, float]]:
    combined = [(chain, index, seed.alias, seed.atoms) for chain, index, seed in seeds.values()]
    write_combined_cif(path, stem, [], [], "ZBR", target_cif, seed_residues=combined,
                       definitions=[residue_definition(molecules)],
                       elements=residue_elements(seed for _chain, _index, seed in seeds.values()))
    return chain_centroids(path)


def fixed_spec(
    length: int,
    positions: Sequence[int],
    seeds: Sequence[Tuple[str, int]],
    target_chain: str,
    target_range: Tuple[int, int],
    centres: Mapping[str, Tuple[float, float, float]],
    *,
    template: str,
) -> str:
    import yaml

    ordered = sorted(zip(positions, seeds))
    pieces: List[str] = []
    previous = 0
    for position, (chain, index) in ordered:
        before = position - previous - 1
        if before > 0:
            pieces.append(str(before))
        pieces.append(f"{chain}{index}")
        previous = position
    if length - previous > 0:
        pieces.append(str(length - previous))
    pieces += ["/0", f"{target_chain}{target_range[0]}-{target_range[1]}"]

    def select(target: str) -> dict:
        return {"select": "sel('" + target + "')"}

    spec = {
        "binder": {
            "input": template,
            "contig": ", ".join(pieces),
            "conditions": {
                "C_CRDGRP": {"1": [select(target_chain + "/*/*/[N,CA,C,O]")]},
                "C_SEQ": {"true": [select(target_chain)]
                                    + [select(name) for name in dict.fromkeys(link[0] for _p, link in ordered)]},
                "C_CENTROID": {
                    "%.3f,%.3f,%.3f" % centre: [select(name)] for name, centre in sorted(centres.items())},
            },
        }
    }
    return yaml.safe_dump(spec, sort_keys=False)


def bicyclic_placements(
    seed: str,
    fixed: Mapping[int, str],
    ncaa: Optional[str],
    length: int,
) -> Dict[int, str]:
    if length - len(seed) - 3 < MIN_CLOSURE_RESIDUES:
        raise ValueError(
            f"length too short: seed {len(seed)} + 3 Cys + closure ring of at "
            f"least {MIN_CLOSURE_RESIDUES} requires total >= "
            f"{len(seed) + 3 + MIN_CLOSURE_RESIDUES}, got {length}")
    placed = dict(fixed)
    if ncaa:
        if len(seed) + 3 in placed:
            raise ValueError(
                f"the residue {ncaa} and the fixed residue {placed[len(seed) + 3]} "
                f"both take position {len(seed) + 3} of the bicyclic peptide.")
        placed[len(seed) + 3] = ncaa
    for position, code in sorted(placed.items()):
        if not 1 <= position <= length:
            raise ValueError(f"fixed residue position {position} lies outside a bicyclic peptide of {length} residues.")
        if position in (1, len(seed) + 2, length):
            raise ValueError(
                f"position {position} of the bicyclic peptide is a Cys anchor and cannot hold the fixed residue "
                f"{code}; move it to another position of a ring.")
    return placed


def build_bicyclic_skeleton(
    seed: str,
    fixed: Mapping[int, SeedResidue],
    ncaa: Optional[SeedResidue],
    length: int,
    anchors: Dict[int, Dict[str, np.ndarray]],
    linker_atoms: List[Tuple[str, np.ndarray]],
) -> Tuple[List[Tuple[str, Dict[str, np.ndarray]]], List[Tuple[str, np.ndarray]], str, Tuple[float, float]]:
    """Build the skeleton: anchor1 -[seed]- anchor2 -[NCAA + fillers]- anchor3."""
    residues_by_code = {residue.code: residue for residue in [*fixed.values(), *([ncaa] if ncaa else [])]}
    placements = bicyclic_placements(
        seed, {position: residue.code for position, residue in fixed.items()},
        ncaa.code if ncaa else None, length)
    closure_n = length - len(seed) - 3

    cys1, cys2, cys3 = anchors[1], anchors[2], anchors[3]
    obstacles = [cys1["SG"], cys2["SG"], cys3["SG"]] + [p for _, p in linker_atoms]

    span1 = float(np.linalg.norm(cys1["C"] - cys2["N"]))
    span2 = float(np.linalg.norm(cys2["C"] - cys3["N"]))
    if span1 > (len(seed) + 1) * 3.5 or span2 > (closure_n + 1) * 3.5:
        raise ValueError(
            f"bicyclic spans unreachable: seed-ring {span1:.1f} A over {len(seed)}"
            f" residues / closure-ring {span2:.1f} A over {closure_n} residues"
            f" (reach ~3.5 A per residue)")

    seed_ring, bond1 = _closure_segment(
        cys1["N"], cys1["CA"], cys1["C"], cys2["N"], len(seed), obstacles)
    closure_ring, bond2 = _closure_segment(
        cys2["N"], cys2["CA"], cys2["C"], cys3["N"], closure_n, obstacles)
    if abs(bond1 - B_C_N) > CLOSURE_TOL or abs(bond2 - B_C_N) > CLOSURE_TOL:
        raise ValueError(
            f"closure failed: seed-ring bond {bond1:.2f} A / closure-ring bond "
            f"{bond2:.2f} A (ideal {B_C_N:.2f} A); seed/length not feasible "
            f"on this skeleton")

    residues: List[Tuple[str, Dict[str, np.ndarray]]] = [("CYS", cys1)]
    residues += [(AA1_TO_AA3[ch], r) for ch, r in zip(seed, seed_ring)]
    residues.append(("CYS", cys2))
    residues += [("ALA", r) for r in closure_ring]
    residues.append(("CYS", cys3))

    letters = ["C"] + list(seed) + ["C"] + ["X"] * closure_n + ["C"]
    for position, code in sorted(placements.items()):
        residue = residues_by_code[code]
        residues[position - 1] = (residue.alias, superposed(residue, residues[position - 1][1]))
        letters[position - 1] = residue.parent
    return residues, linker_atoms, "".join(letters), (bond1, bond2)


def pocket_centroid(target_cif: Path,
                    author_contacts: Sequence[Tuple[str, int]]) -> np.ndarray:
    """CA centroid of the pocket residues; every author number must resolve."""
    import gemmi
    st = gemmi.read_structure(str(target_cif))
    st.setup_entities()
    wanted = {(c.strip(), int(n)) for c, n in author_contacts}
    pts: List[np.ndarray] = []
    seen = set()
    for ch in st[0]:
        for res in ch:
            seen.add((ch.name, res.seqid.num))
            if (ch.name, res.seqid.num) in wanted:
                ca = res.find_atom("CA", "*")
                if ca is not None:
                    pts.append(np.array([ca.pos.x, ca.pos.y, ca.pos.z]))
    missing = wanted - seen
    if missing:
        raise ValueError(f"pocket residues not found in target (author numbering): "
                         f"{sorted(missing)}")
    if not pts:
        raise ValueError("pocket residues have no CA atoms; no centroid")
    return _centroid(np.array(pts))


def write_combined_cif(path: Path, stem: str, residues, linker_heavy,
                       linker_ccd: str, target_cif: Path,
                       seed_residues: Sequence[Tuple[str, int, str, Dict[str, np.ndarray]]] = (),
                       definitions: Sequence[str] = (),
                       elements: Optional[Mapping[Tuple[str, str], str]] = None,
                       ) -> List[Tuple[str, int]]:
    """Write the combined cif (B peptide + C linker + target chains)."""
    import gemmi
    elements = elements or {}
    blk = gemmi.cif.read(str(target_cif)).sole_block()
    rows = blk.find("_atom_site.",
                    ["group_PDB", "type_symbol", "label_atom_id", "label_comp_id",
                     "label_asym_id", "label_seq_id", "Cartn_x", "Cartn_y", "Cartn_z"])

    tags = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_comp_id",
            "label_asym_id", "label_entity_id", "label_seq_id",
            "pdbx_PDB_ins_code", "pdbx_PDB_model_num", "Cartn_x", "Cartn_y",
            "Cartn_z", "occupancy", "B_iso_or_equiv", "auth_seq_id",
            "auth_asym_id", "auth_comp_id", "auth_atom_id"]
    lines = [f"data_{stem}", "#"]
    if definitions:
        lines.append("".join(dict.fromkeys(definitions)).rstrip("\n"))
    lines.append("loop_")
    lines += [f"_atom_site.{t}" for t in tags]
    atom_id = 0

    def emit(group, sym, atom, comp, asym, entity, seq, x, y, z):
        nonlocal atom_id
        atom_id += 1
        lines.append(f"{group} {atom_id} {sym} {atom} {comp} {asym} {entity} {seq} ? 1 "
                     f"{x:.3f} {y:.3f} {z:.3f} 1.00 20.00 {seq} {asym} {comp} {atom}")

    def write(comp, atoms, asym, entity, seq):
        for name, p in atoms.items():
            emit("ATOM", elements.get((comp, name), name[0]), name, comp, asym, entity, seq, p[0], p[1], p[2])

    for seq_id, (comp, atoms) in enumerate(residues, start=1):
        write(comp, atoms, "B", "1", seq_id)
    for chain_name, seq_id, comp, atoms in seed_residues:
        write(comp, atoms, chain_name, "1", seq_id)
    for name, p in linker_heavy:
        sym = "S" if name.startswith("S") else "C"
        emit("HETATM", sym, name, linker_ccd, "C", "2", 1, p[0], p[1], p[2])

    polymer_rows = [r for r in rows
                    if r[0] == "ATOM" and str(r[5]).strip().lstrip("-").isdigit()]
    peptide_chains = ({"B"} if residues else set()) | ({"C"} if linker_heavy else set())
    occupied = peptide_chains | {seed[0] for seed in seed_residues} | {r[4] for r in polymer_rows}
    rename_pool = iter(c for c in "ADEFGHIJKLMNOPQRSTUVWXYZ" if c not in occupied)
    chain_map: Dict[str, str] = {}
    entity_map: Dict[str, str] = {}
    residue_ids: Dict[str, set] = {}
    for row in polymer_rows:
        src_chain = row[4]
        if src_chain not in chain_map:
            dst = src_chain
            if dst in peptide_chains:
                try:
                    dst = next(rename_pool)
                except StopIteration:
                    raise ValueError(
                        f"target chain {src_chain} collides with peptide/linker names "
                        f"and no letter is left for renaming") from None
            chain_map[src_chain] = dst
            entity_map[src_chain] = str(3 + len(entity_map))
            residue_ids[dst] = set()
        residue_ids[chain_map[src_chain]].add(str(row[5]))
    for row in polymer_rows:
        emit(row[0], row[1], row[2], row[3], chain_map[row[4]],
             entity_map[row[4]], row[5],
             float(row[6]), float(row[7]), float(row[8]))
    path.write_text("\n".join(lines) + "\n")
    return [(chain_map[src_chain], len(residue_ids[chain_map[src_chain]]))
            for src_chain in chain_map]


def chain_centroids(combined_cif: Path) -> Dict[str, Tuple[float, float, float]]:
    """Per-chain all-atom centroids of the combined cif (for C_CENTROID)."""
    import gemmi
    blk = gemmi.cif.read(str(combined_cif)).sole_block()
    pts: Dict[str, List[np.ndarray]] = {}
    for row in blk.find("_atom_site.",
                        ["label_asym_id", "Cartn_x", "Cartn_y", "Cartn_z"]):
        pts.setdefault(row[0], []).append(
            np.array([float(row[1]), float(row[2]), float(row[3])]))
    return {name: tuple(round(float(v), 3) for v in _centroid(np.array(p)))
            for name, p in sorted(pts.items())}


def combined_template_input(combined_cif: Path) -> Dict[str, str]:
    """Package the combined cif as a template_inputs entry (staged as the RFD4
    input target.cif)."""
    return {
        "file_name": combined_cif.name,
        "format": "cif",
        "content_base64": base64.b64encode(combined_cif.read_bytes()).decode("ascii"),
    }
