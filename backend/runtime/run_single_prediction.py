# run_single_prediction.py
import sys
import os
import json
import tempfile
import shutil
import traceback
import yaml
import glob
import zipfile
import shlex
import time
import tarfile
import re
import copy
import pickle
from pathlib import Path
from typing import Optional, List, Tuple, Dict, Any, Iterable, Callable
import subprocess

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CAPABILITIES_DIR = PROJECT_ROOT / "capabilities"


if CAPABILITIES_DIR.is_dir() and str(CAPABILITIES_DIR) not in sys.path:
    sys.path.insert(0, str(CAPABILITIES_DIR))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

sys.path.append(str(PROJECT_ROOT))
from backend.worker.docker_cmd import (
    _docker_warn,
    readable_docker_failure_diagnosis,
)
from backend.core.config import (
    MSA_SERVER_URL,
    MSA_SERVER_TIMEOUT_SECONDS,
    PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS,
)
from backend.services.common_utils import (
    coerce_bool,
    infer_use_msa_server_from_yaml_text,
)
from backend.runtime.linker_measurement import (
    BICYCLIC_LINKER_ATOM_MAP,
)
_PROTENIX_CCD_CIF = "components.cif"

_PROTENIX_CCD_PKL = "components.cif.rdkit_mol.pkl"

_PROTENIX_MERGED_CCD_FILES = (_PROTENIX_CCD_CIF, _PROTENIX_CCD_PKL)


_PROTENIX_SUMMARY_CONF_RE = re.compile(r"_summary_confidence_sample_(\d+)\.json$", re.IGNORECASE)


_BOLTZ_RESULT_CONF_RE = re.compile(r"^confidence_(.+)_model_(\d+)\.json$", re.IGNORECASE)


from backend.runtime.constraints_pipeline import _normalize_chain_id_list
from backend.runtime.peptide_design_backend import (
    _normalize_peptide_backend,
    _normalize_peptide_design_mode,
    run_peptide_design_backend,
)
from backend.runtime.rfd4_strategy import (
    _assert_bond_capable_scorer,
    run_rfd4_backend,
)
from backend.runtime import candidate_pool
from backend.runtime.backends import resolve_ccd_before_gpu, structure_backend
from backend.runtime.templates import build_templates, with_document_templates
from backend.runtime.backends.base import BackendRunContext
from backend.runtime.backends.request import PredictionRequest

from backend.runtime.affinity_support import (
    _run_boltz2score_affinity_postprocess,
    _extract_ligand_smiles_list,
    extract_affinity_config_from_yaml,
    find_ligand_resname_in_cif,
)
from backend.runtime.msa_pipeline import (
    _ensure_nonempty_a3m_file,
    _get_redis_client_optional,
    _inject_local_msa_paths_into_yaml,
    _require_complete_external_msa,
    cache_msa_files_from_temp_dir,
    get_sequence_hash,
    request_msa_from_server,
    sanitize_a3m_file,
    save_msa_result_to_file,
)

from backend.runtime.archiving import (
    assert_boltz_preprocessing_succeeded,
    create_af3_archive,
    create_archive_with_a3m,
    create_protenix_archive,
)
AF3_DEFAULT_MODEL_SEED_COUNT = 5
def build_af3_model_seeds(seed: Optional[int], count: int = AF3_DEFAULT_MODEL_SEED_COUNT) -> Optional[List[int]]:
    if seed is None:
        return None
    try:
        base_seed = int(seed)
    except (TypeError, ValueError):
        return None
    if count <= 1:
        return [base_seed]
    return [base_seed + offset for offset in range(count)]


def validate_af3_database_files(database_dir: str) -> None:
    required_files = [
        "uniref90_2022_05.fa",
        "uniprot_all_2021_04.fa",
        "mgy_clusters_2022_05.fa",
        "bfd-first_non_consensus_sequences.fasta",
    ]

    allowed_seq_pattern = re.compile(r"^[A-Za-z\-\.*?]+$")
    max_lines_scan = AF3_VALIDATE_MAX_LINES  # scan early part; set to 0 to scan full file

    for filename in required_files:
        path = Path(database_dir) / filename
        if not path.exists() or not path.is_file():
            raise RuntimeError(
                f"AlphaFold3 数据库缺少必需文件: {path}. 请重新下载/解压 AF3 数据库。"
            )
        try:
            with open(path, "rb") as f:
                head = f.read(4096)
                if b"\x00" in head:
                    raise RuntimeError(
                        f"检测到文件包含非法空字节，可能已损坏: {path}. 请重新下载/解压该文件。"
                    )
                first_line = head.splitlines()[0] if head else b""
                if not first_line.startswith(b">"):
                    raise RuntimeError(
                        f"文件不是有效的 FASTA 格式（首行未以 '>' 开头）: {path}. "
                        "请重新下载/解压 AF3 数据库。"
                    )

            with open(path, "r", encoding="utf-8", errors="replace") as f:
                header_seen = False
                for lineno, line in enumerate(f, start=1):
                    if max_lines_scan > 0 and lineno > max_lines_scan:
                        break
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if stripped.startswith(">"):  # header line
                        header_seen = True
                        continue
                    if not header_seen:
                        raise RuntimeError(
                            f"文件开头缺少 FASTA 标题: {path} (行 {lineno})。"
                        )
                    if not allowed_seq_pattern.match(stripped):
                        preview = stripped[:80]
                        raise RuntimeError(
                            f"检测到无效的 FASTA 序列字符 (行 {lineno}): '{preview}'. "
                            f"请重新下载/解压 {path.name}，当前文件可能已损坏。"
                        )
        except OSError as e:
            raise RuntimeError(f"无法读取 AF3 数据库文件 {path}: {e}") from e


from backend.runtime.ipsae_postprocess import (
    _find_ligand_chain_and_resname_in_structure,
    _run_af3_ipsae_postprocess,
    _run_boltz_ipsae_postprocess,
    _run_protenix_ipsae_postprocess,
)
from backend.runtime import bicyclic_linkers, rfd4_adapter
from backend.runtime.nesso_backend import run_nesso_backend
from backend.runtime import rfd4_adapter
from backend.runtime.af3_adapter import (
    AF3Preparation,
    build_af3_fasta,
    build_af3_json,
    collect_chain_msa_paths,
    load_unpaired_msa,
    parse_yaml_for_af3,
    safe_filename,
)
from backend.runtime.protenix_adapter import (
    ProtenixPreparation,
    apply_protein_msa_paths,
    parse_yaml_for_protenix,
)
from rdkit import Chem
from backend.runtime.custom_ccd_builder import (
    _append_custom_residues_ccd,
    _append_custom_residues_ccd_from_molecules,
    _boltz_custom_ccd_aliases,
    _build_custom_ccd_bundle,
    _build_custom_ccd_mol,
    _normalize_custom_ccd_molecules,
)
from backend.runtime.ccd_contract import validate_ccd_additions

from backend.runtime.msa_pipeline import MSA_CACHE_CONFIG

IPSAE_PAE_CUTOFF = 12.0
IPSAE_DIST_CUTOFF = 5.0


def _normalized_msa_server_url() -> str:
    return str(MSA_SERVER_URL or "").strip()


def _assert_msa_server_configured(backend: str) -> str:
    msa_server_url = _normalized_msa_server_url()
    if not msa_server_url:
        raise ValueError(
            f"Backend '{backend}' requires MSA_SERVER_URL in .env."
        )
    return msa_server_url

AF3_VALIDATE_MAX_LINES = os.environ.get("ALPHAFOLD3_VALIDATE_MAX_LINES")
AF3_VALIDATE_MAX_LINES = int(AF3_VALIDATE_MAX_LINES) if AF3_VALIDATE_MAX_LINES else 200000


def resolve_low_vram(predict_args: Optional[Dict[str, Any]]) -> bool:
    return coerce_bool((predict_args or {}).get("low_vram"))


from backend.worker.docker_cmd import (
    make_scoped_container_name,
)


from backend.runtime.docker_exec import remove_container, run_docker_streaming


def _structure_candidate_priority(name: str, base_priority: int, jobname: str) -> int:
    priority = base_priority
    suffix = Path(name).suffix.lower()
    if suffix == ".cif":
        priority -= 10
    elif suffix == ".pdb":
        priority -= 5

    lowered = name.lower()
    job_lower = jobname.lower()
    if job_lower and job_lower in lowered:
        priority -= 4
    if "ranked_0" in lowered:
        priority -= 2
    if "predicted" in lowered:
        priority -= 1
    if "model" in lowered:
        priority -= 1
    return priority


def locate_af3_structure_file(af3_output_dir: Path, jobname: str) -> Optional[Path]:
    base_dir = Path(af3_output_dir)
    if not base_dir.exists():
        return None

    candidates: List[Tuple[int, Path]] = []

    def register_candidate(path: Path, base_priority: int) -> None:
        if not path.is_file():
            return
        priority = _structure_candidate_priority(path.name, base_priority, jobname)
        candidates.append((priority, path))

    job_dir = base_dir / jobname
    search_roots: List[Tuple[int, Path]] = []
    if job_dir.exists():
        search_roots.append((0, job_dir))
    search_roots.append((10, base_dir))

    for base_priority, root in search_roots:
        if not root.exists():
            continue
        for path in root.rglob("*.cif"):
            register_candidate(path, base_priority)
        for path in root.rglob("*.pdb"):
            register_candidate(path, base_priority + 2)

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], len(str(item[1]))))
    return candidates[0][1]


def extract_af3_structure_from_archives(
    af3_output_dir: Path,
    scratch_dir: Path,
    jobname: str,
) -> Optional[Path]:
    archive_candidates: List[Tuple[int, Path, str, str]] = []

    job_dir = af3_output_dir / jobname
    archive_patterns = ["*.zip", "*.tar", "*.tar.gz", "*.tgz", "*.tar.xz", "*.tar.bz2"]

    for pattern in archive_patterns:
        for archive_path in af3_output_dir.rglob(pattern):
            base_priority = 60
            try:
                if job_dir.exists() and archive_path.is_relative_to(job_dir):  # type: ignore[attr-defined]
                    base_priority = 40
            except AttributeError:
                try:
                    archive_path.relative_to(job_dir)
                    base_priority = 40
                except ValueError:
                    base_priority = 60

            suffix = archive_path.suffix.lower()
            if archive_path.name.endswith((".tar.gz", ".tgz", ".tar.xz", ".tar.bz2")) or suffix == ".tar":
                archive_type = "tar"
            else:
                archive_type = "zip"

            if archive_type == "zip":
                try:
                    with zipfile.ZipFile(archive_path) as zf:
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            entry_suffix = Path(info.filename).suffix.lower()
                            if entry_suffix not in {".cif", ".pdb"}:
                                continue
                            priority = _structure_candidate_priority(info.filename, base_priority + 10, jobname)
                            archive_candidates.append((priority, archive_path, info.filename, archive_type))
                except (zipfile.BadZipFile, OSError):
                    continue
            else:
                try:
                    with tarfile.open(archive_path, "r:*") as tf:
                        for member in tf.getmembers():
                            if not member.isreg():
                                continue
                            entry_suffix = Path(member.name).suffix.lower()
                            if entry_suffix not in {".cif", ".pdb"}:
                                continue
                            priority = _structure_candidate_priority(member.name, base_priority + 10, jobname)
                            archive_candidates.append((priority, archive_path, member.name, archive_type))
                except (tarfile.TarError, OSError):
                    continue

    if not archive_candidates:
        return None

    archive_candidates.sort(key=lambda item: (item[0], len(item[2])))
    _, selected_archive, selected_member, selected_type = archive_candidates[0]

    scratch_dir.mkdir(parents=True, exist_ok=True)
    member_path = Path(selected_member)
    stem = safe_filename(member_path.stem) or "structure"
    dest_name = stem + member_path.suffix.lower()
    dest_path = scratch_dir / dest_name

    counter = 1
    while dest_path.exists():
        dest_path = scratch_dir / f"{stem}_{counter}{member_path.suffix.lower()}"
        counter += 1

    try:
        if selected_type == "zip":
            with zipfile.ZipFile(selected_archive) as zf:
                with zf.open(selected_member) as source, open(dest_path, "wb") as target:
                    shutil.copyfileobj(source, target)
        else:
            with tarfile.open(selected_archive, "r:*") as tf:
                member = tf.getmember(selected_member)
                extracted = tf.extractfile(member)
                if extracted is None:
                    return None
                with extracted, open(dest_path, "wb") as target:
                    shutil.copyfileobj(extracted, target)
    except (OSError, zipfile.BadZipFile, tarfile.TarError):
        return None

    print(
        f"从归档文件提取 AlphaFold3 结构: {selected_archive} -> {dest_path}",
        file=sys.stderr,
    )
    return dest_path


def run_af3_affinity_pipeline(
    temp_dir: str,
    yaml_data: Dict[str, Any],
    prep: AF3Preparation,
    af3_output_dir: str,
    results_root: Optional[Path] = None,
) -> List[Tuple[Path, str]]:
    affinity_config = extract_affinity_config_from_yaml(yaml_data)
    if not affinity_config:
        return []

    binder_chain = affinity_config.get("binder")
    if not binder_chain:
        print("亲和力配置未提供有效的 binder，跳过亲和力预测。", file=sys.stderr)
        return []

    binder_chain = str(binder_chain).strip()
    if not binder_chain:
        print("亲和力配置 binder 为空，跳过亲和力预测。", file=sys.stderr)
        return []

    ligand_entries = [
        entry for entry in yaml_data.get("sequences", [])
        if isinstance(entry, dict) and "ligand" in entry
    ]
    if not ligand_entries:
        print("未检测到配体条目，跳过亲和力预测。", file=sys.stderr)
        return []

    binder_chain = prep.chain_id_label_map.get(binder_chain, safe_filename(binder_chain))

    af3_output_path = Path(af3_output_dir)
    model_path = locate_af3_structure_file(af3_output_path, prep.jobname)

    if not model_path or not model_path.exists():
        extracted_root = (results_root / "extracted_structures") if results_root else (Path(temp_dir) / "af3_extracted_structures")
        extracted_path = extract_af3_structure_from_archives(
            af3_output_path,
            extracted_root,
            prep.jobname,
        )
        model_path = extracted_path

    if not model_path or not model_path.exists():
        print(
            "[WARN] 未找到 AlphaFold3 预测的结构文件，无法进行亲和力预测。",
            file=sys.stderr,
        )
        return []

    print(
        f"使用 AlphaFold3 结构进行亲和力评估: {model_path}",
        file=sys.stderr,
    )

    ligand_resname = find_ligand_resname_in_cif(model_path, binder_chain)
    if not ligand_resname:
        print(
            f"[WARN] 未能在结构中找到链 {binder_chain} 的配体残基，跳过亲和力预测。",
            file=sys.stderr,
        )
        return []

    affinity_base = (results_root / "affinity") if results_root else (Path(temp_dir) / "af3_affinity")
    try:
        return _run_boltz2score_affinity_postprocess(
            affinity_base=affinity_base,
            model_path=model_path,
            requested_ligand_chain=binder_chain,
            ligand_resname=ligand_resname,
            source="alphafold3",
            archive_prefix="af3",
            ligand_smiles_list=_extract_ligand_smiles_list(yaml_data),
        )
    except Exception as err:
        print(f"[WARN] 运行 Boltz2Score 亲和力后处理失败: {err}", file=sys.stderr)
        return []


def _read_protenix_error_report(protenix_output_dir: Path, max_chars: int = 6000) -> str:
    base_dir = Path(protenix_output_dir)
    if not base_dir.exists():
        return ""
    error_files = sorted(base_dir.rglob("ERR/*.txt"), key=lambda item: (len(str(item)), str(item)))
    if not error_files:
        error_files = sorted(base_dir.rglob("*.err"), key=lambda item: (len(str(item)), str(item)))
    chunks: List[str] = []
    for path in error_files[:3]:
        try:
            content = path.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            continue
        if not content:
            continue
        try:
            rel = path.relative_to(base_dir)
        except ValueError:
            rel = path
        chunks.append(f"{rel}:\n{content[-max_chars:]}")
    return "\n\n".join(chunks)[:max_chars]


def _raise_if_protenix_reported_error_without_structure(protenix_output_dir: Path, input_name: str) -> None:
    if locate_protenix_structure_file(protenix_output_dir, input_name) is not None:
        return
    report = _read_protenix_error_report(protenix_output_dir)
    if not report:
        return
    raise RuntimeError(f"Protenix finished without a renderable structure. Error report:\n{report}")


def locate_protenix_structure_file(protenix_output_dir: Path, input_name: str) -> Optional[Path]:
    base_dir = Path(protenix_output_dir)
    if not base_dir.exists():
        return None

    candidates: List[Tuple[int, Path]] = []

    def register_candidate(path: Path, base_priority: int) -> None:
        if not path.is_file():
            return
        try:
            rel_name = str(path.relative_to(base_dir))
        except ValueError:
            rel_name = path.name
        priority = _structure_candidate_priority(rel_name, base_priority, input_name)
        lowered = rel_name.lower()
        if f"{os.sep}msa{os.sep}" in lowered or lowered.startswith("msa/"):
            priority += 20
        candidates.append((priority, path))

    for path in base_dir.rglob("*.cif"):
        register_candidate(path, 0)
    for path in base_dir.rglob("*.pdb"):
        register_candidate(path, 2)

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], len(str(item[1]))))
    return candidates[0][1]


def run_protenix_affinity_pipeline(
    temp_dir: str,
    yaml_data: Dict[str, Any],
    prep: ProtenixPreparation,
    protenix_output_dir: str,
    results_root: Optional[Path] = None,
) -> List[Tuple[Path, str]]:
    affinity_config = extract_affinity_config_from_yaml(yaml_data)
    if not affinity_config:
        return []

    binder_chain_raw = affinity_config.get("binder")
    if not binder_chain_raw:
        print("亲和力配置未提供有效的 binder，跳过亲和力预测。", file=sys.stderr)
        return []

    binder_chain_raw = str(binder_chain_raw).strip()
    if not binder_chain_raw:
        print("亲和力配置 binder 为空，跳过亲和力预测。", file=sys.stderr)
        return []

    ligand_entries = [
        entry for entry in yaml_data.get("sequences", [])
        if isinstance(entry, dict) and "ligand" in entry
    ]
    if not ligand_entries:
        print("未检测到配体条目，跳过亲和力预测。", file=sys.stderr)
        return []

    binder_chain = (
        prep.chain_alias_map.get(binder_chain_raw)
        or prep.chain_alias_map.get(binder_chain_raw.upper())
        or prep.chain_alias_map.get(binder_chain_raw.lower())
        or binder_chain_raw
    )

    model_path = locate_protenix_structure_file(Path(protenix_output_dir), prep.input_name)
    if not model_path or not model_path.exists():
        print("[WARN] 未找到 Protenix 预测的结构文件，无法进行亲和力预测。", file=sys.stderr)
        return []

    print(f"使用 Protenix 结构进行亲和力评估: {model_path}", file=sys.stderr)

    ligand_resname = find_ligand_resname_in_cif(model_path, binder_chain)
    if not ligand_resname:
        inferred = _find_ligand_chain_and_resname_in_structure(model_path)
        if inferred:
            inferred_chain, inferred_resname = inferred
            print(
                f"未在链 {binder_chain} 找到配体，自动回退到链 {inferred_chain} ({inferred_resname})。",
                file=sys.stderr,
            )
            binder_chain = inferred_chain
            ligand_resname = inferred_resname

    if not ligand_resname:
        print(
            f"[WARN] 未能在结构中找到链 {binder_chain} 的配体残基，跳过亲和力预测。",
            file=sys.stderr,
        )
        return []

    affinity_base = (results_root / "affinity") if results_root else (Path(temp_dir) / "protenix_affinity")
    try:
        return _run_boltz2score_affinity_postprocess(
            affinity_base=affinity_base,
            model_path=model_path,
            requested_ligand_chain=binder_chain,
            ligand_resname=ligand_resname,
            source="protenix",
            archive_prefix="protenix",
            ligand_smiles_list=_extract_ligand_smiles_list(yaml_data),
        )
    except Exception as err:
        print(f"[WARN] 运行 Boltz2Score 亲和力后处理失败: {err}", file=sys.stderr)
        return []


def _resolve_backend_results_root(backend: str, task_id: Optional[str], temp_dir: str) -> Path:
    from backend.runtime.backends.support import resolve_backend_results_root
    return resolve_backend_results_root(backend, task_id, temp_dir)


def _resolve_backend_work_root(results_root: Path) -> Path:
    from backend.runtime.backends.support import resolve_backend_work_root
    return resolve_backend_work_root(results_root)


def _extract_sequence_chain_types_from_yaml(yaml_data: Dict[str, Any]) -> Dict[str, str]:
    chain_types: Dict[str, str] = {}
    if not isinstance(yaml_data, dict):
        return chain_types
    for entity in yaml_data.get("sequences", []) or []:
        if not isinstance(entity, dict):
            continue
        entity_type = ""
        entity_payload: Dict[str, Any] = {}
        for key in ("protein", "ligand", "rna", "dna"):
            payload = entity.get(key)
            if isinstance(payload, dict):
                entity_type = key
                entity_payload = payload
                break
        if not entity_type:
            continue
        ids = entity_payload.get("id")
        if isinstance(ids, list):
            chain_ids = [str(item or "").strip() for item in ids]
        else:
            chain_ids = [str(ids or "").strip()]
        for chain_id in chain_ids:
            if not chain_id:
                continue
            existing_type = chain_types.get(chain_id)
            if existing_type and existing_type != entity_type:
                raise ValueError(
                    f"Duplicate chain id '{chain_id}' used by multiple sequence types: {existing_type}, {entity_type}."
                )
            if existing_type == entity_type:
                raise ValueError(
                    f"Duplicate chain id '{chain_id}' appears multiple times in sequences."
                )
            chain_types[chain_id] = entity_type
    return chain_types


def _normalize_protenix_output_permissions(
    temp_dir: str,
    image: str,
    paths: List[str],
) -> None:
    existing_paths = [path for path in paths if path and os.path.exists(path)]
    if not existing_paths:
        return

    host_uid = os.getuid()
    host_gid = os.getgid()
    target_paths = " ".join(shlex.quote(path) for path in existing_paths)
    fix_script = (
        f"chown -R {host_uid}:{host_gid} {target_paths} >/dev/null 2>&1 || true; "
        f"chmod -R u+rwX {target_paths} >/dev/null 2>&1 || true"
    )
    volume_dirs = sorted({
        str((Path(path).resolve().parent if Path(path).is_file() else Path(path).resolve()))
        for path in existing_paths
    })
    cmd = [
        "docker",
        "run",
        "--rm",
        "--user",
        "root",
    ]
    for volume_dir in volume_dirs:
        cmd.extend(["--volume", f"{volume_dir}:{volume_dir}"])
    cmd.extend([
        image,
        "sh",
        "-lc",
        fix_script,
    ])
    try:
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as perm_err:
        print(f"[WARN] 无法自动修复 Protenix 输出目录权限: {perm_err}", file=sys.stderr)


BICYCLIC_LINKER_ATOM_MAP: Dict[str, List[str]] = bicyclic_linkers.atom_map()


def _detect_bicyclic_linker_codes(yaml_content: str) -> List[str]:
    data = yaml.safe_load(yaml_content) or {}
    found: List[str] = []
    for block in data.get("sequences", []) or []:
        ligand = block.get("ligand") if isinstance(block, dict) else None
        if isinstance(ligand, dict):
            code = str(ligand.get("ccd") or "").strip().upper()
            if code in BICYCLIC_LINKER_ATOM_MAP and code not in found:
                found.append(code)
    return found


def _linker_ccd_mmcif_bundle(codes: Iterable[str]) -> str:
    linker_dir = Path(__file__).resolve().parent / "linker_ccd"
    parts: List[str] = []
    for code in codes:
        path = linker_dir / f"{code}.cif"
        if not path.is_file():
            raise FileNotFoundError(f"Bicyclic linker CCD mmcif is missing: {path}")
        parts.append(path.read_text())
    return "\n".join(parts)


def _extract_user_ccd_one_letter_overrides(user_ccd_text: Optional[str]) -> Dict[str, str]:
    overrides: Dict[str, str] = {}
    current_id = ""
    current_parent = ""
    current_one = ""

    def _clean_token(value: str) -> str:
        return str(value or "").strip().strip(chr(39) + chr(34)).upper()

    def _flush() -> None:
        nonlocal current_id, current_parent, current_one
        if current_id:
            one = _clean_token(current_one)
            parent = _clean_token(current_parent)
            resolved = one if len(one) == 1 and one != "?" else parent
            if len(resolved) == 1 and resolved in "ARNDCQEGHILKMFPSTWYV":
                overrides[current_id] = resolved
        current_id = ""
        current_parent = ""
        current_one = ""

    for raw_line in str(user_ccd_text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("data_"):
            _flush()
            current_id = _clean_token(line[5:])
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        key, value = parts[0], parts[1]
        if key == "_chem_comp.id":
            current_id = _clean_token(value)
        elif key == "_chem_comp.one_letter_code":
            current_one = value
        elif key == "_chem_comp.mon_nstd_parent_comp_id":
            current_parent = value
    _flush()
    return overrides


def _validate_amidated_terminal_constraints(yaml_text: str, custom_molecules: List[Dict[str, Any]]) -> None:
    amidated_codes = {
        str(m.get("ccd") or "").upper()
        for m in custom_molecules or []
        if isinstance(m, dict) and m.get("cTerminalAmidated")
    }
    if not amidated_codes:
        return
    data = yaml.safe_load(yaml_text) or {}
    for entry in data.get("sequences") or []:
        if not isinstance(entry, dict):
            continue
        protein = entry.get("protein")
        if not isinstance(protein, dict):
            continue
        sequence = re.sub(r"\s+", "", str(protein.get("sequence") or ""))
        seq_len = len(sequence)
        cyclic = bool(protein.get("cyclic") or False)
        for mod in protein.get("modifications") or []:
            if not isinstance(mod, dict):
                continue
            ccd = str(mod.get("ccd") or "").upper()
            if ccd not in amidated_codes:
                continue
            if cyclic:
                raise ValueError(
                    f"酰胺化残基 {ccd} 不能用于环肽（环肽没有 C 端）。请取消该残基的「C 端酰胺化」，或改用线性链。"
                )
            position = int(mod.get("position") or 0)
            if seq_len > 0 and position != seq_len:
                raise ValueError(
                    f"酰胺化残基 {ccd} 只能放在蛋白链的 C 端最后一位（第 {seq_len} 位），"
                    f"当前位于第 {position} 位。请将该修饰移至 C 端。"
                )


def _clear_peptide_subtask_registry(parent_task_id: str) -> None:
    candidate_pool.forget_subtasks(parent_task_id)


def _binder_msa_assignment(binder_sequence: str) -> str:
    sequence = str(binder_sequence or "").strip().upper()
    if not sequence:
        raise RuntimeError("binder MSA 预取收到空序列")
    sequence_hash = get_sequence_hash(sequence)
    normalized = "".join(
        aa if aa in "ACDEFGHIKLMNPQRSTVWY" else "A"
        for aa in sequence)
    binder_tier = "env" if len(normalized) >= 50 else "uniref"
    cache_dir = MSA_CACHE_CONFIG["cache_dir"]
    os.makedirs(cache_dir, exist_ok=True)
    cache_name = (f"msa_{sequence_hash}.a3m" if binder_tier == "env"
                  else f"msa_{sequence_hash}_{binder_tier}.a3m")
    cached_msa_path = os.path.join(cache_dir, cache_name)
    if MSA_CACHE_CONFIG["enable_cache"] and os.path.exists(cached_msa_path):
        sanitize_a3m_file(cached_msa_path, context="binder 缓存原文件")
        if _ensure_nonempty_a3m_file(cached_msa_path, sequence, context="binder 缓存校验", header="binder"):
            return cached_msa_path
    msa_timeout = MSA_SERVER_TIMEOUT_SECONDS if MSA_SERVER_TIMEOUT_SECONDS > 0 else 600
    binder_timeout = min(int(msa_timeout), 1800)
    msa_result = request_msa_from_server(sequence, timeout=binder_timeout, msa_mode=binder_tier)
    if not msa_result or not save_msa_result_to_file(msa_result, cached_msa_path):
        raise RuntimeError(
            f"binder MSA 搜索失败（{sequence[:12]}…, tier={binder_tier}）— "
            "基础设施故障不降级;请检查 MSA 服务健康状态")
    if not _ensure_nonempty_a3m_file(cached_msa_path, sequence, context="binder 下载写入", header="binder"):
        raise RuntimeError(
            f"binder MSA 写入校验失败（{sequence[:12]}…）— 硬失败,不降级")
    print(f"binder MSA 就绪: {os.path.basename(cached_msa_path)} (tier={binder_tier})", file=sys.stderr)
    return cached_msa_path


ENGAGE_MIN_CONTACTS = 8


POCKET_CONTACT_MAX_A = 5.0


def _merge_custom_ccd_with_existing_cache(
    source_common_dir: Path,
    overlay_root: Path,
    custom_molecules: List[Dict[str, str]],
    extra_cif_text: str = "",
    extra_mols: Optional[Dict[str, Chem.Mol]] = None,
) -> Optional[Path]:
    extra_mols = extra_mols or {}
    if not custom_molecules and not extra_cif_text.strip() and not extra_mols:
        return None
    if not source_common_dir.is_dir():
        raise RuntimeError(f"Protenix common cache directory is missing: {source_common_dir}")

    source_components = source_common_dir / _PROTENIX_CCD_CIF
    source_rdkit = source_common_dir / _PROTENIX_CCD_PKL
    if not source_components.is_file():
        raise FileNotFoundError(f"Missing Protenix CCD components file: {source_components}")
    if not source_rdkit.is_file():
        raise FileNotFoundError(f"Missing Protenix CCD RDKit cache file: {source_rdkit}")

    overlay_common = overlay_root / "common"
    overlay_common.mkdir(parents=True, exist_ok=True)

    custom_cif_text, custom_mols = _build_custom_ccd_bundle(custom_molecules) if custom_molecules else ("", {})
    additions = [text for text in (custom_cif_text.strip(), extra_cif_text.strip()) if text]
    # Contract-check appended blocks before the overlay is written: a header-only loop or
    # undefined bond atom must fail here with the CCD named, never during GPU featurization.
    validate_ccd_additions(*additions)
    merged_cif_text = source_components.read_text(encoding="utf-8", errors="replace").rstrip()
    if additions:
        merged_cif_text = merged_cif_text + "\n" + "\n".join(additions) + "\n"
    (overlay_common / _PROTENIX_CCD_CIF).write_text(merged_cif_text, encoding="utf-8")

    merged_rdkit_mols: Dict[str, Chem.Mol] = {}
    try:
        with source_rdkit.open("rb") as handle:
            loaded = pickle.load(handle)
        if isinstance(loaded, dict):
            merged_rdkit_mols.update(loaded)
    except Exception as exc:
        raise RuntimeError(f"Failed to load Protenix CCD RDKit cache: {source_rdkit}") from exc

    merged_rdkit_mols.update(custom_mols)
    merged_rdkit_mols.update(extra_mols)
    Chem.SetDefaultPickleProperties(Chem.PropertyPickleOptions.AllProps)
    with (overlay_common / _PROTENIX_CCD_PKL).open("wb") as handle:
        pickle.dump(merged_rdkit_mols, handle)

    for source_item in source_common_dir.iterdir():
        if source_item.name in _PROTENIX_MERGED_CCD_FILES:
            continue
        target_item = overlay_common / source_item.name
        if target_item.is_symlink():
            target_item.unlink()
        try:
            if source_item.is_dir():
                if target_item.exists() and not target_item.is_dir():
                    target_item.unlink()
                try:
                    # hf_hub is a multi-GB static tree whose snapshot entries are symlinks
                    # into blobs/. A default copytree dereferences those symlinks and
                    # duplicates every blob into each task's overlay, so hardlink the
                    # files and keep the symlinks as symlinks instead.
                    shutil.copytree(
                        source_item,
                        target_item,
                        symlinks=True,
                        copy_function=os.link,
                        dirs_exist_ok=True,
                    )
                except OSError as link_err:
                    # A partial first pass leaves hardlinks behind, and copyfile's
                    # samefile guard then fails a plain re-copy on every linked
                    # entry; start the fallback from a clean target instead.
                    print(
                        f"[WARN] Protenix common cache hardlink failed for "
                        f"{source_item.name} ({link_err}); falling back to full copy",
                        file=sys.stderr,
                    )
                    shutil.rmtree(target_item, ignore_errors=True)
                    shutil.copytree(
                        source_item, target_item, symlinks=True, dirs_exist_ok=True
                    )
            elif source_item.is_file():
                if target_item.exists():
                    if not target_item.is_file():
                        raise RuntimeError(f"Overlay cache target is not a file: {target_item}")
                    target_item.unlink()
                try:
                    os.link(source_item, target_item)
                except OSError:
                    shutil.copy2(source_item, target_item)
            else:
                continue
        except Exception as exc:
            raise RuntimeError(
                f"Failed to materialize Protenix common cache entry in overlay: "
                f"{source_item} -> {target_item}"
            ) from exc

    return overlay_root

def _prepare_task_boltz_custom_mols_dir(
    temp_dir: str,
    molecules: List[Dict[str, str]],
    source_mols_dir: Path,
    container_base_mols_dir: str,
) -> Optional[Path]:
    custom_molecules = _normalize_custom_ccd_molecules(molecules)
    if not custom_molecules:
        return None
    if not source_mols_dir.is_dir():
        raise RuntimeError(f"Boltz2 molecule cache directory is missing: {source_mols_dir}")

    task_mols = Path(temp_dir) / "boltz_custom_mols"
    task_mols.mkdir(parents=True, exist_ok=True)
    for source in source_mols_dir.glob("*.pkl"):
        link_path = task_mols / source.name
        if link_path.exists() or link_path.is_symlink():
            continue
        link_path.symlink_to(f"{container_base_mols_dir.rstrip('/')}/{source.name}")

    Chem.SetDefaultPickleProperties(Chem.PropertyPickleOptions.AllProps)
    for item in custom_molecules:
        amidated = bool(item.get("cTerminalAmidated") or False)
        custom_mol = _build_custom_ccd_mol(item["smiles"], kind=item.get("kind") or "residue", backbone=item.get("backbone"), amidated=amidated)
        aliases = _boltz_custom_ccd_aliases(item["ccd"])
        for alias in aliases:
            mol_path = task_mols / f"{alias}.pkl"
            if mol_path.exists() or mol_path.is_symlink():
                mol_path.unlink()
            with mol_path.open("wb") as handle:
                pickle.dump(custom_mol, handle)
        alias_note = f" aliases={','.join(aliases)}" if len(aliases) > 1 else ""
        print(
            f"Registered custom residue CCD {item['ccd']} from drawn SMILES{alias_note}"
            + (f" at base residue {item['base_residue']}" if item.get("base_residue") else ""),
            file=sys.stderr,
        )
    return task_mols


def _normalize_peptide_gpu_ids(raw_gpu_ids: Any) -> List[int]:
    if isinstance(raw_gpu_ids, int):
        return [raw_gpu_ids]
    if not isinstance(raw_gpu_ids, (list, tuple)):
        return []
    normalized: List[int] = []
    seen = set()
    for item in raw_gpu_ids:
        try:
            parsed = int(item)
        except (TypeError, ValueError):
            continue
        if parsed in seen:
            continue
        seen.add(parsed)
        normalized.append(parsed)
    return normalized


def _read_bool_option(options: Dict[str, Any], key: str, default: bool = False) -> bool:
    from backend.services.common_utils import coerce_bool
    return coerce_bool(options.get(key), default)


def _embed_custom_ccd_into_yaml(yaml_content: str, molecules: list) -> str:
    import yaml as _yaml_mod
    data = _yaml_mod.safe_load(yaml_content) or {}
    data["custom_ccd_molecules"] = molecules
    return _yaml_mod.safe_dump(data, sort_keys=False, allow_unicode=True)


def main():
    """
    Main function to run a single prediction based on arguments provided in a JSON file.
    The JSON file should contain the necessary parameters for the prediction, including:
    - output_archive_path: Path where the output archive will be saved.
    - yaml_content: YAML content as a string that will be written to a temporary file.
    - Other parameters that will be passed to the predict function as command-line arguments.
    """
    if len(sys.argv) != 2:
        print("Usage: python -m backend.runtime.run_single_prediction <args_file_path>")
        sys.exit(1)

    args_file_path = sys.argv[1]

    try:
        with open(args_file_path, 'r') as f:
            predict_args = json.load(f)

        if bool(predict_args.pop("__peptide_candidate_worker__", False)):
            worker_temp_dir = str(predict_args.pop("temp_dir"))
            worker_yaml_content = str(predict_args.pop("yaml_content"))
            worker_output_archive_path = str(predict_args.pop("output_archive_path"))
            worker_predict_args = predict_args.pop("predict_args", {})
            worker_model_name = predict_args.pop("model_name", None)
            worker_backend = str(predict_args.pop("backend", "boltz") or "boltz").strip().lower()
            if worker_backend != "rfd4":
                worker_backend = _normalize_peptide_backend(worker_backend)
            worker_acquire_gpu = bool(predict_args.pop("__peptide_worker_acquire_gpu__", True))
            worker_low_vram = resolve_low_vram(worker_predict_args)
            worker_task_id = str(predict_args.pop("__peptide_worker_task_id__", "")).strip() or "peptide-candidate-worker"
            if not isinstance(worker_predict_args, dict):
                worker_predict_args = {}
            os.makedirs(worker_temp_dir, exist_ok=True)
            worker_gpu_id = -1
            worker_release_gpu = None
            worker_seed = worker_predict_args.pop("seed", None)
            worker_custom_ccd_molecules = worker_predict_args.pop("custom_ccd_molecules", [])
            worker_ipsae_ligand_chain = str(
                worker_predict_args.pop("ipsaeLigandChainId", None)
                or worker_predict_args.pop("ipsae_ligand_chain_id", None)
                or ""
            ).strip() or None
            if worker_seed is not None:
                worker_predict_args["seed"] = worker_seed
            worker_ccd_resolution = resolve_ccd_before_gpu(
                worker_backend, worker_yaml_content, worker_custom_ccd_molecules)
            try:
                if worker_acquire_gpu:
                    from gpu_manager import (
                        acquire_gpu_for_peptide_worker as worker_acquire_gpu_fn,
                        release_gpu as worker_release_gpu_fn,
                    )
                    worker_release_gpu = worker_release_gpu_fn
                    def _raise_if_cancelled() -> None:
                        try:
                            client = _get_redis_client_optional()
                            if client is None:
                                return
                            own = os.environ.get("VBIO_PEPTIDE_WORKER_TASK_ID", "")
                            parent = os.environ.get("VBIO_PARENT_TASK_ID", "")
                            for marker_task_id in (own, parent):
                                if marker_task_id and client.exists(f"task_cancelled:{marker_task_id}"):
                                    raise RuntimeError(
                                        f"任务已取消 (task_cancelled:{marker_task_id[:8]}), 中止 GPU 等待"
                                    )
                        except RuntimeError:
                            raise
                        except Exception:
                            return  # 取消检查 best-effort:redis 故障不打断等卡

                    worker_gpu_id = worker_acquire_gpu_fn(
                        task_id=worker_task_id,
                        timeout=PEPTIDE_GPU_ACQUIRE_TIMEOUT_SECONDS,
                        cancel_check=_raise_if_cancelled,
                    )
                    os.environ["CUDA_VISIBLE_DEVICES"] = str(worker_gpu_id)

                worker_options = {
                    **worker_predict_args,
                    "predict_args": worker_predict_args,
                    "low_vram": worker_low_vram,
                    "custom_ccd_molecules": (
                        worker_custom_ccd_molecules
                        if isinstance(worker_custom_ccd_molecules, list) else []),
                    "ccd_resolution": worker_ccd_resolution,
                    "ipsae_ligand_chain_id": worker_ipsae_ligand_chain,
                    "model_name": worker_model_name,
                    "pocket_sequence_contacts": predict_args.pop(
                        "mol1_pocket_sequence_contacts", None),
                }
                if worker_backend == "rfd4":
                    run_rfd4_backend(
                        temp_dir=worker_temp_dir,
                        yaml_content=worker_yaml_content,
                        output_archive_path=worker_output_archive_path,
                        template_inputs=worker_predict_args.get("template_inputs"),
                        rfd4_spec=worker_predict_args.get("rfd4_spec"),
                        seed=worker_seed,
                        task_id=worker_task_id,
                        num_designs=worker_predict_args.get("rfd4_num_designs"),
                    )
                else:
                    structure_backend(worker_backend).execute(
                    PredictionRequest.from_yaml(worker_yaml_content),
                    BackendRunContext(
                        temp_dir=worker_temp_dir,
                        yaml_content=worker_yaml_content,
                        output_archive_path=worker_output_archive_path,
                        seed=worker_seed or 101,
                        task_id=worker_task_id,
                        options=worker_options,
                    ),
                )
            finally:
                if worker_gpu_id != -1 and callable(worker_release_gpu):
                    worker_release_gpu(gpu_id=worker_gpu_id, task_id=worker_task_id)
            if not os.path.exists(worker_output_archive_path):
                raise FileNotFoundError(
                    f"Peptide candidate worker did not produce archive: {worker_output_archive_path}"
                )
            return

        output_archive_path = predict_args.pop("output_archive_path")
        runtime_task_id = str(predict_args.pop("task_id", "")).strip() or None
        yaml_content = predict_args.pop("yaml_content")
        backend = str(predict_args.pop("backend", "boltz")).strip().lower()
        if backend in {"nesso1", "nesso-1"}:
            backend = "nesso"
        if (str(predict_args.get("workflow") or "").strip().lower()
                in {"peptide_design", "peptide", "peptide_designer", "designer"}
                and backend == "protenix"
                and str((predict_args.get("peptide_design_options") or {}).get(
                    "peptideChirality",
                    (predict_args.get("peptide_design_options") or {}).get(
                        "peptide_chirality", "l"))).strip().lower() == "d"):
            raise ValueError(
                "D-peptide design runs the mirror/refine workflow and requires "
                "the protenix2dock backend; use protenix only for L designs.")
        if backend == "protenix2dock":
            backend = "protenix"
        elif backend == "boltz2dock":
            backend = "boltz"
        if backend not in ("boltz", "alphafold3", "protenix", "nesso", "mol1",
                           "rfd4", "esmfold2"):
            raise ValueError(f"Unsupported backend '{backend}'.")
        low_vram = resolve_low_vram(predict_args)
        workflow = str(predict_args.pop("workflow", "prediction")).strip().lower()
        if workflow in {"peptide", "peptide_designer", "designer"}:
            workflow = "peptide_design"
        elif workflow in {"virtual screening", "virtual-screening", "screening", "vs"}:
            workflow = "virtual_screening"
        if workflow not in {"prediction", "peptide_design", "virtual_screening"}:
            raise ValueError(f"Unsupported workflow '{workflow}'.")
        if backend == "nesso" and workflow != "virtual_screening":
            raise ValueError(
                "Nesso is an independent virtual-screening backend; use workflow=virtual_screening."
            )
        if workflow == "virtual_screening" and backend != "nesso":
            raise ValueError("The virtual_screening workflow requires backend=nesso.")
        peptide_design_options = predict_args.pop("peptide_design_options", {})
        if not isinstance(peptide_design_options, dict):
            peptide_design_options = {}
        peptide_design_target_chain = str(predict_args.pop("peptide_design_target_chain", "")).strip() or None
        peptide_progress_path = str(predict_args.pop("peptide_progress_path", "")).strip() or None
        peptide_gpu_ids = _normalize_peptide_gpu_ids(predict_args.pop("peptide_gpu_ids", []))
        peptide_subtask_queue = str(predict_args.pop("peptide_subtask_queue", "")).strip() or None
        predict_args.pop("peptide_parallel_gpus", None)
        predict_args.pop("peptideParallelGpus", None)

        model_name = predict_args.pop("model_name", None)
        seed = predict_args.pop("seed", None)
        template_inputs = predict_args.pop("template_inputs", None)
        custom_ccd_molecules = predict_args.pop("custom_ccd_molecules", [])
        custom_ccd_molecules = custom_ccd_molecules if isinstance(custom_ccd_molecules, list) else []
        ccd_resolution = predict_args.pop("ccd_resolution", None)
        strict_ligand_confidence_contract = _read_bool_option(
            predict_args,
            "strict_ligand_confidence_contract",
            False,
        )
        predict_args.pop("strict_ligand_confidence_contract", None)

        use_msa_raw = predict_args.get("use_msa_server", True)
        if isinstance(use_msa_raw, bool):
            use_msa_server = use_msa_raw
        elif isinstance(use_msa_raw, (int, float)):
            use_msa_server = bool(use_msa_raw)
        else:
            use_msa_server = str(use_msa_raw).strip().lower() in {"1", "true", "yes", "y"}
        if backend in {"boltz", "alphafold3", "protenix", "mol1"}:
            use_msa_server = infer_use_msa_server_from_yaml_text(yaml_content)
            predict_args["use_msa_server"] = use_msa_server
            if use_msa_server:
                _assert_msa_server_configured(backend)

        runtime_temp_parent = str(Path(output_archive_path).resolve().parent)
        os.makedirs(runtime_temp_parent, exist_ok=True)

        with tempfile.TemporaryDirectory(dir=runtime_temp_parent) as temp_dir:
            processed_yaml = yaml_content
            templates = None
            if template_inputs or (yaml.safe_load(yaml_content) or {}).get("templates"):
                template_backend = "boltz" if workflow == "peptide_design" else backend
                template_work_root = _resolve_backend_work_root(
                    _resolve_backend_results_root(template_backend, runtime_task_id, temp_dir)
                )
                processed_yaml, templates = build_templates(
                    yaml_content, template_inputs, str(template_work_root))
            if workflow == "peptide_design":
                if templates:
                    processed_yaml = with_document_templates(processed_yaml, templates.document)
                peptide_design_mode = _normalize_peptide_design_mode(
                    peptide_design_options.get("peptideDesignMode") or peptide_design_options.get("peptide_design_mode")
                )
                peptide_parent_task_id = str(runtime_task_id or os.environ.get("VBIO_TASK_ID") or "").strip()
                proposer_backend_sel = str(
                    peptide_design_options.get("peptideProposerBackend")
                    or peptide_design_options.get("peptide_proposer_backend") or "esm3").strip().lower()
                if proposer_backend_sel == "rfd4":
                    chirality_raw = str(
                        peptide_design_options.get("peptideChirality")
                        or peptide_design_options.get("peptide_chirality") or "l").strip().lower()
                    from backend.core.engine_capabilities import engine_supports_chirality
                    if not engine_supports_chirality("rfd4", chirality_raw):
                        raise ValueError(
                            f"RFD4-Proteina 不支持 {chirality_raw.upper()} 肽设计；"
                            "D 肽请使用 ESM3 + RL 策略。")
                    from backend.runtime.design_strategy import rfd4_score_backend
                    score_backend_sel = rfd4_score_backend(backend, peptide_design_options)
                else:
                    score_backend_sel = backend
                try:
                    _assert_bond_capable_scorer(peptide_design_mode, score_backend_sel)
                    run_peptide_design_backend(
                        temp_dir=temp_dir,
                        yaml_content=processed_yaml,
                        output_archive_path=output_archive_path,
                        backend=score_backend_sel,
                        predict_args=predict_args,
                        model_name=model_name,
                        seed=seed,
                        options=peptide_design_options,
                        target_chain_id=peptide_design_target_chain,
                        progress_path=peptide_progress_path,
                        gpu_ids=peptide_gpu_ids,
                        subtask_queue=peptide_subtask_queue,
                        custom_ccd_molecules=custom_ccd_molecules if isinstance(custom_ccd_molecules, list) else [],
                        template_inputs=template_inputs if isinstance(template_inputs, list) else None,
                    )
                finally:
                    if peptide_parent_task_id:
                        _clear_peptide_subtask_registry(peptide_parent_task_id)
            elif backend in ("alphafold3", "protenix"):
                structure_backend(backend).execute(
                    PredictionRequest.from_yaml(processed_yaml),
                    BackendRunContext(
                        temp_dir=temp_dir,
                        yaml_content=processed_yaml,
                        output_archive_path=output_archive_path,
                        seed=seed or 101,
                        task_id=runtime_task_id,
                        options={
                            "low_vram": low_vram,
                            "custom_ccd_molecules": custom_ccd_molecules,
                            "ccd_resolution": ccd_resolution,
                            "templates": templates,
                            "msa_mode": str(predict_args.get("msa_mode") or "auto"),
                        },
                    ),
                )
            elif backend == "nesso":
                if template_inputs:
                    raise ValueError("Nesso does not support template files.")
                if custom_ccd_molecules:
                    raise ValueError("Nesso does not support custom CCD residue uploads.")
                run_nesso_backend(
                    temp_dir=temp_dir,
                    yaml_content=processed_yaml,
                    output_archive_path=output_archive_path,
                    seed=seed,
                    task_id=runtime_task_id,
                    low_vram=low_vram,
                )
            elif backend == "mol1":
                if custom_ccd_molecules:
                    processed_yaml = _embed_custom_ccd_into_yaml(processed_yaml, custom_ccd_molecules)
                structure_backend("mol1").execute(
                    PredictionRequest.from_yaml(processed_yaml),
                    BackendRunContext(
                        temp_dir=temp_dir,
                        yaml_content=processed_yaml,
                        output_archive_path=output_archive_path,
                        seed=seed or 101,
                        task_id=runtime_task_id,
                        options={
                            "use_msa_server": use_msa_server,
                            "custom_ccd_molecules": custom_ccd_molecules,
                            "ccd_resolution": ccd_resolution,
                            "templates": templates,
                        },
                    ),
                )
            elif backend == "esmfold2":
                if custom_ccd_molecules:
                    processed_yaml = _embed_custom_ccd_into_yaml(processed_yaml, custom_ccd_molecules)
                structure_backend("esmfold2").execute(
                    PredictionRequest.from_yaml(processed_yaml),
                    BackendRunContext(
                        temp_dir=temp_dir,
                        yaml_content=processed_yaml,
                        output_archive_path=output_archive_path,
                        seed=seed or 101,
                        task_id=runtime_task_id,
                        options={
                            "custom_ccd_molecules": custom_ccd_molecules,
                            "ccd_resolution": ccd_resolution,
                        },
                    ),
                )
            else:
                if seed is not None:
                    predict_args["seed"] = seed
                structure_backend("boltz").execute(
                    PredictionRequest.from_yaml(processed_yaml),
                    BackendRunContext(
                        temp_dir=temp_dir,
                        yaml_content=processed_yaml,
                        output_archive_path=output_archive_path,
                        seed=seed or 101,
                        task_id=runtime_task_id,
                        options={
                            "predict_args": predict_args,
                            "model_name": model_name,
                            "strict_ligand_confidence_contract": strict_ligand_confidence_contract,
                            "low_vram": low_vram,
                            "custom_ccd_molecules": custom_ccd_molecules,
                            "ccd_resolution": ccd_resolution,
                            "templates": templates,
                        },
                    ),
                )

            if not os.path.exists(output_archive_path):
                raise FileNotFoundError(
                    f"CRITICAL ERROR: Archive not found at {output_archive_path} immediately after creation."
                )

    except Exception as e:
        print(f"Error during prediction subprocess: {e}\n{traceback.format_exc()}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()


def __getattr__(name: str):
    if name == 'generate_msa_for_sequences':
        from backend.runtime.msa_pipeline import generate_msa_for_sequences as _v
        globals()[name] = _v
        return _v
    if name == '_dpeptide_linker_bond_report':
        from backend.runtime.linker_measurement import _dpeptide_linker_bond_report as _v
        globals()[name] = _v
        return _v
    from backend.runtime import peptide_design_backend as _pdb
    if name in _pdb.__dict__:
        value = getattr(_pdb, name)
        globals()[name] = value
        return value
    raise AttributeError(name)
