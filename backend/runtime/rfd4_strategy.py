from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import yaml

from backend.core.engine_capabilities import design_mode_error
from backend.core.config import (
    RFD4_CONTIG,
    RFD4_DATA_DIR,
    RFD4_DOCKER_IMAGE,
    RFD4_DOCKER_NETWORK,
    RFD4_HF_ENDPOINT,
    RFD4_NUM_DESIGNS,
)
from backend.runtime import bicyclic_linkers, rfd4_adapter
from backend.runtime.rfd4_adapter import MIN_CLOSURE_RESIDUES
from backend.runtime.backends.model_cache import HubCache
from backend.runtime.backends.support import (
    determine_docker_gpu_arg,
    resolve_backend_results_root,
    resolve_backend_work_root,
    safe_runtime_token,
)
from backend.worker.docker_cmd import ensure_image


def integer_keys(mapping: Optional[Mapping[Any, str]]) -> Dict[int, str]:
    if not mapping:
        return {}
    try:
        return {int(key): str(value).strip().upper() for key, value in mapping.items()}
    except (TypeError, ValueError) as exc:
        raise ValueError(f"fixed residue positions must be integers: {sorted(mapping)}") from exc


def seeded_spec(
    staged_target: Path, input_dir: Path, target_length: int,
    fixed_residues: Dict[int, str], definitions: Mapping[str, Dict[str, Any]], length: Optional[int],
    pocket: Optional[Sequence[float]] = None,
) -> str:
    target_chain, first, last = rfd4_adapter.target_chain_range(staged_target, target_length)
    centres = rfd4_adapter.chain_centroids(staged_target)
    origin, axis = rfd4_adapter.seed_frame(rfd4_adapter.target_atoms(staged_target), pocket)
    seeds = rfd4_adapter.build_seed_skeleton(
        fixed_residues, definitions, origin, axis, rfd4_adapter.seed_chain_names(centres, 1)[0])
    seed_cif = input_dir / "rfd4_seeds.cif"
    centres = rfd4_adapter.write_seed_structure(seed_cif, "rfd4_seeds", seeds, staged_target, definitions)
    return rfd4_adapter.fixed_spec(
        length or max(fixed_residues), sorted(seeds), [seeds[position][:2] for position in sorted(seeds)],
        target_chain, (first, last), centres, template="/workspace/input/rfd4_seeds.cif")


def run_rfd4_backend(
    temp_dir: str,
    yaml_content: str,
    output_archive_path: str,
    template_inputs: Optional[List[dict]] = None,
    rfd4_spec: Optional[str] = None,
    seed: Optional[int] = None,
    task_id: Optional[str] = None,
    num_designs: Optional[int] = None,
    fixed_residues: Optional[Dict[int, str]] = None,
    fixed_length: Optional[int] = None,
    residue_definitions: Optional[Mapping[str, Dict[str, Any]]] = None,
    seed_pocket: Optional[Sequence[float]] = None,
) -> None:
    fixed_residues = integer_keys(fixed_residues)
    rfd4_image = str(RFD4_DOCKER_IMAGE or "").strip()
    ensure_image(rfd4_image)
    print("Using RFD4-Proteina backend", file=sys.stderr)

    results_root = resolve_backend_results_root("rfd4", task_id, temp_dir)
    work_root = resolve_backend_work_root(results_root)
    input_dir = work_root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    (results_root / "output").mkdir(parents=True, exist_ok=True)

    staged_target = rfd4_adapter.stage_target(input_dir, template_inputs)

    spec_payload = yaml.safe_load(yaml_content) or {}
    target_entry = next(
        (s["protein"] for s in spec_payload.get("sequences", [])
         if isinstance(s, dict) and "protein" in s),
        None,
    )
    if target_entry is None:
        raise ValueError("RFD4 生成任务需要在 yaml 中提供靶点蛋白链。")
    target_length = len(str(target_entry.get("sequence", "")))
    if rfd4_spec:
        spec_text = str(rfd4_spec)
    elif fixed_residues:
        spec_text = seeded_spec(
            staged_target, input_dir, target_length, fixed_residues, residue_definitions or {}, fixed_length,
            seed_pocket)
    else:
        spec_text = rfd4_adapter.default_spec(target_length, RFD4_CONTIG, staged_target)
    spec_path = input_dir / "rfd4_spec.yaml"
    spec_path.write_text(spec_text, encoding="utf-8")

    seed_value = int(seed) if seed is not None else 101
    from backend.worker.docker_cmd import image_and_python, task_labels

    image, _ = image_and_python(rfd4_image)
    gpu_arg = determine_docker_gpu_arg(os.environ.get("CUDA_VISIBLE_DEVICES"))
    run_token = safe_runtime_token(task_id or Path(temp_dir).name)
    engine_out_dir = Path(temp_dir) / "rfd4_output"
    cache = HubCache(
        f"{RFD4_DATA_DIR}/hf_cache", "/workspace/hf_cache",
        endpoint=str(RFD4_HF_ENDPOINT or "").strip())
    network = str(RFD4_DOCKER_NETWORK or "").strip()
    command = [
        "docker", "run", "--rm", *task_labels(run_token, "rfd4", "generate"),
        "--runtime", "nvidia", "--gpus", gpu_arg,
        *cache.volume(), *cache.environment(),
        *(["--network", network] if network else []),
        "-v", f"{temp_dir}:{temp_dir}",
        "-v", f"{input_dir}:/workspace/input:ro",
        "-w", "/workspace",
        "--entrypoint", "python3",
        image, "/app/rfd4_generate.py",
        "--spec", "/workspace/input/rfd4_spec.yaml",
        "--out-dir", str(engine_out_dir),
        "--num-designs", str(int(num_designs) if num_designs else RFD4_NUM_DESIGNS),
        "--seed", str(seed_value),
        "--timeout-min", "120",
    ]
    print(f"RFD4 docker: {shlex.join(command)}", file=sys.stderr)
    proc = subprocess.run(command, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"rfd4-generate exited {proc.returncode}")

    if not any(engine_out_dir.rglob("*.cif")):
        raise RuntimeError(f"RFD4 生成未产出结构: {engine_out_dir} 不存在或为空")
    archive_root = work_root / "archive"
    shutil.copytree(engine_out_dir, archive_root, dirs_exist_ok=True)
    staging_path = f"{output_archive_path}.staging"
    with zipfile.ZipFile(staging_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(archive_root.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(archive_root))
    os.replace(staging_path, output_archive_path)
    print(f"RFD4 generation archive written: {output_archive_path}", file=sys.stderr)


def generation_jobs(
    *,
    temp_dir: str,
    design_mode: str,
    options: Dict[str, Any],
    target_sequence: str,
    pocket_author_contacts,
    template_inputs: Optional[List[Dict[str, Any]]],
    spec: Optional[str],
    generation: int,
    num_designs: int,
    molecules: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    root = Path(temp_dir) / "rfd4_generation" / f"gen_{generation:03d}"
    root.mkdir(parents=True, exist_ok=True)
    if design_mode != "bicyclic":
        plan = linear_plan(options, molecules)
        if not plan["fixed"]:
            return [_job(root / "linear", spec, template_inputs, num_designs)]
        pocket = None
        if pocket_author_contacts and template_inputs:
            try:
                staged = rfd4_adapter.stage_target(root, template_inputs)
                pocket = rfd4_adapter.pocket_centroid(staged, pocket_author_contacts).tolist()
            except ValueError as exc:
                print(f"[rfd4] 固定残基未按口袋放置：{exc}", file=sys.stderr)
        return [_job(root / "linear", spec, template_inputs, num_designs,
                     plan["fixed"], plan["length"], plan["definitions"], pocket)]

    plan = bicyclic_plan(options, molecules)
    seed_letters, ncaa_list, linker_ccd = plan["seed"], plan["ncaa"], plan["linker"]
    len_lo, len_hi = plan["lengths"]
    if not template_inputs:
        raise ValueError(
            "双环 rfd4 设计需要带坐标靶标结构（template_files）；仅有序列时请先"
            "提交预测任务，再以产物结构作为输入。")
    if not pocket_author_contacts:
        raise ValueError(
            "双环 rfd4 设计需要口袋定位：peptidePocketResidues（作者编号，如 "
            "\"A:41,D:92,...\"）或 peptidePocketCenter。")
    if not target_sequence:
        raise ValueError("rfd4 设计需要 yaml 中的靶标蛋白序列。")

    residues = rfd4_adapter.build_seed_residues(plan["definitions"])
    anchors, sez_atoms = rfd4_adapter.load_anchor_skeleton(Path(__file__).resolve().parent, linker_ccd)
    staged_target = rfd4_adapter.stage_target(root, template_inputs)
    pocket_center = rfd4_adapter.pocket_centroid(staged_target, pocket_author_contacts)

    ncaa_options = ncaa_list or [None]
    lengths = list(range(len_lo, len_hi + 1))
    per_job = max(1, -(-num_designs // (len(ncaa_options) * len(lengths))))
    jobs: List[Dict[str, Any]] = []
    for ncaa in ncaa_options:
        for length in lengths:
            stem = f"bicyc_{ncaa or 'none'}_L{length}"
            job_dir = root / stem
            job_dir.mkdir(parents=True, exist_ok=True)
            skeleton, sez, _letters, _bonds = rfd4_adapter.build_bicyclic_skeleton(
                seed_letters, {position: residues[code] for position, code in plan["fixed"].items()},
                residues[ncaa] if ncaa else None, length, anchors, sez_atoms)
            shift = pocket_center - np.array(
                [point for _chain, atoms in skeleton for point in atoms.values()]).mean(axis=0)
            combined_cif = job_dir / f"{stem}_combined.cif"
            placed = [residues[code] for code in [*plan["fixed"].values(), *([ncaa] if ncaa else [])]]
            target_chains = rfd4_adapter.write_combined_cif(
                combined_cif, stem,
                [(chain, {name: point + shift for name, point in atoms.items()})
                 for chain, atoms in skeleton],
                [(name, point + shift) for name, point in sez],
                linker_ccd, staged_target,
                definitions=[rfd4_adapter.residue_definition(plan["definitions"])],
                elements=rfd4_adapter.residue_elements(placed))
            spec_text = rfd4_adapter.build_spec(
                stem, len(seed_letters), bool(ncaa), len(skeleton), target_chains,
                rfd4_adapter.chain_centroids(combined_cif),
                pinned=[position for position in plan["fixed"] if position > len(seed_letters) + 2])
            jobs.append(_job(
                job_dir, spec_text,
                [rfd4_adapter.combined_template_input(combined_cif)], per_job,
                definitions=plan["definitions"]))
    if not jobs:
        raise ValueError("双环 rfd4 设计的长度窗口为空。")
    return jobs


def _job(
    job_dir: Path, spec: Optional[str], template_inputs, num_designs: int,
    fixed: Optional[Dict[int, str]] = None, fixed_length: Optional[int] = None,
    definitions: Optional[Mapping[str, Dict[str, Any]]] = None,
    seed_pocket: Optional[Sequence[float]] = None,
) -> Dict[str, Any]:
    job_dir.mkdir(parents=True, exist_ok=True)
    return {
        "dir": job_dir,
        "archive": job_dir / "generation.zip",
        "spec": spec,
        "template_inputs": template_inputs,
        "num_designs": num_designs,
        "fixed_residues": fixed,
        "fixed_length": fixed_length,
        "residue_definitions": definitions,
        "residues": rfd4_adapter.seed_names(definitions) if definitions else None,
        "seed_pocket": seed_pocket,
    }


def residue_definitions(
    codes: Iterable[str], molecules: Optional[List[Dict[str, Any]]],
) -> Dict[str, Dict[str, Any]]:
    from backend.runtime.peptide_design_backend import (
        PEPTIDE_PRESET_BASE_RESIDUE,
        PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES,
    )

    wanted = {str(code).strip().upper() for code in codes}
    submitted = {str(item.get("ccd") or "").strip().upper(): dict(item)
                 for item in molecules or [] if isinstance(item, dict)}
    definitions: Dict[str, Dict[str, Any]] = {}
    for code in sorted(wanted):
        if code in submitted:
            definitions[code] = submitted[code]
        elif code in PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES:
            preset = PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES[code]
            definitions[code] = {
                "ccd": code,
                "smiles": str(preset.get("smiles") or ""),
                "base_residue": PEPTIDE_PRESET_BASE_RESIDUE.get(code, "A"),
                "label": str(preset.get("label") or code),
                "kind": "residue",
            }
    missing = sorted(wanted - set(definitions))
    if missing:
        raise ValueError(
            f"RFD4 places a fixed residue from its SMILES definition: {missing} is not a platform preset "
            "and has no entry in custom_ccd_molecules. Define it there or choose a preset.")
    ligands = sorted(code for code, molecule in definitions.items()
                     if str(molecule.get("kind") or "residue").strip().lower() != "residue")
    if ligands:
        raise ValueError(f"RFD4 fixes residues, not ligands: {ligands}.")
    return definitions


def linear_plan(options: Dict[str, Any], molecules: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    fixed = fixed_residues(options)
    if not fixed:
        return {"fixed": {}, "length": None, "definitions": {}}
    definitions = residue_definitions(fixed.values(), molecules)
    return {"fixed": fixed, "length": requested_length(options, fixed), "definitions": definitions}


def bicyclic_plan(options: Dict[str, Any], molecules: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    seed = re.sub(r"[^A-Z]", "", str(
        options.get("peptideSequenceMask") or options.get("peptide_sequence_mask") or "").upper())
    if not seed:
        raise ValueError(
            "双环 rfd4 设计需要种子序列：peptide_design_options.peptideSequenceMask"
            "（一字母，如 AARFKVWW）。")
    bad_letters = sorted(
        set(seed) - set(rfd4_adapter.AA1_TO_AA3) | ({"C"} & set(seed)))
    if bad_letters:
        raise ValueError(
            f"种子序列含不支持字母 {bad_letters}：只允许标准氨基酸一字母且不含 C"
            "（三个 Cys 锚点由平台自动放置）。")

    ncaa_raw = options.get("peptideNcaaCcds") or options.get("peptide_ncaa_ccds") or []
    if isinstance(ncaa_raw, str):
        ncaa = [x.strip().upper() for x in ncaa_raw.split(",") if x.strip()]
    else:
        ncaa = [str(x).strip().upper() for x in ncaa_raw if str(x).strip()]

    linker = bicyclic_linkers.linker_for(options, "rfd4", "peptideBicyclicLinkerCcd", "peptide_bicyclic_linker_ccd")
    if not bicyclic_linkers.supported_by(linker, "rfd4"):
        raise ValueError(
            f"RFD4 双环设计不支持连接子 {linker}：没有对应的锚定骨架，"
            f"可用 {sorted(code for code in bicyclic_linkers.LINKERS if bicyclic_linkers.supported_by(code, 'rfd4'))}。")

    len_lo = int(options.get("peptideLengthMin") or options.get("peptide_length_min") or 0)
    len_hi = int(options.get("peptideLengthMax") or options.get("peptide_length_max") or 0)
    if len_lo <= 0 or len_hi < len_lo:
        raise ValueError("双环 rfd4 设计需要 peptideLengthMin/Max（Min>0 且 Max≥Min）。")
    min_len = len(seed) + 3 + MIN_CLOSURE_RESIDUES
    if len_lo < min_len:
        raise ValueError(
            f"双环总长窗口过短：种子 {seed}（{len(seed)}）要求总长 ≥"
            f" {min_len}（闭环环 ~8.4Å 跨距至少 {MIN_CLOSURE_RESIDUES} 残基），"
            f"得到 Min={len_lo}。")

    fixed = fixed_residues(options)
    definitions = residue_definitions([*fixed.values(), *ncaa], molecules)
    for length in range(len_lo, len_hi + 1):
        for code in ncaa or [None]:
            rfd4_adapter.bicyclic_placements(seed, fixed, code, length)
    return {"seed": seed, "ncaa": ncaa, "linker": linker, "lengths": (len_lo, len_hi),
            "fixed": fixed, "definitions": definitions}


def request_error(
    design_mode: str, options: Mapping[str, Any], molecules: Optional[List[Dict[str, Any]]],
) -> Optional[str]:
    try:
        (bicyclic_plan if design_mode == "bicyclic" else linear_plan)(options, molecules)
    except ValueError as exc:
        return str(exc)
    return None


BINDER_LENGTH_RANGE = (12, 22)


def requested_length(options: Dict[str, Any], fixed: Mapping[int, str]) -> int:
    try:
        low = int(options.get("peptideLengthMin") or 0)
        high = int(options.get("peptideLengthMax") or 0)
    except (TypeError, ValueError):
        low = high = 0
    length = low or high or BINDER_LENGTH_RANGE[0]
    if not BINDER_LENGTH_RANGE[0] <= length <= BINDER_LENGTH_RANGE[1]:
        raise ValueError(
            f"RFD4 designs peptides of {BINDER_LENGTH_RANGE[0]}-{BINDER_LENGTH_RANGE[1]} residues; set "
            f"peptideLengthMin within that range for a peptide with fixed residues (got {length}).")
    if length < max(fixed):
        raise ValueError(
            f"peptideLengthMin={length} ends before the last fixed residue at position {max(fixed)}.")
    return length


def fixed_residues(options: Dict[str, Any]) -> Dict[int, str]:
    raw = options.get("peptideFixedModifications") or []
    fixed: Dict[int, str] = {}
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        position, ccd = item.get("position"), str(item.get("ccd") or "").strip().upper()
        if isinstance(position, int) and position >= 1 and ccd:
            fixed[position] = ccd
    return fixed


def read_generation_archive(
    archive: Path, bicyclic: bool, residues: Optional[Mapping[str, Tuple[str, str]]] = None,
) -> List[Dict[str, Any]]:
    with zipfile.ZipFile(archive) as generated:
        structures = sorted(n for n in generated.namelist() if n.endswith("_generated.cif"))
        candidates = []
        for name in structures:
            sequence, modifications, cys_positions = rfd4_adapter.binder_from_cif_text(
                generated.read(name).decode("utf-8"), residues)
            if bicyclic and len(cys_positions) != 3:
                print(f"[rfd4] 跳过 {name}：双环肽需要恰好 3 个 Cys 锚点，得到 {cys_positions}",
                      file=sys.stderr)
                continue
            candidates.append({
                "sequence": sequence,
                "modifications": modifications,
                "cys_positions": cys_positions,
            })
    if not structures:
        raise RuntimeError(f"RFD4 生成归档不含结构：{archive}")
    return candidates


def assert_bond_capable_scorer(design_mode: str, score_backend: str) -> None:
    unsupported = design_mode_error(score_backend, design_mode)
    if unsupported:
        raise ValueError(unsupported)
