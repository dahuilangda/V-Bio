import redis
import os
import sys
import json
import math
import subprocess
import shutil
import logging
import threading
import time
import zipfile
import shlex
from pathlib import Path
from typing import Any, Optional

from werkzeug.utils import secure_filename

from celery.exceptions import Ignore
from backend.core import config
from backend.core.celery_app import celery_app
from backend.services.common_utils import coerce_bool
from backend.runtime import candidate_pool
from backend.runtime.backends import resolve_ccd_before_gpu
from backend.runtime.backends.support import resolve_backend_results_root
from backend.runtime.docker_exec import remove_container
from backend.runtime.storage import task_storage
from backend.worker.docker_cmd import (
    collect_gpu_device_group_ids,
    docker_args_has_flag,
    task_container_name,
    task_labels,
    sanitize_docker_extra_args,
)
from backend.worker.task_support import (
    MAX_STATUS_DETAILS_CHARS,
    MAX_STDIO_TAIL_CHARS,
    SUBPROCESS_TIMEOUT,
    TRANSIENT_ERRORS,
    SubprocessHardTimeout,
    TaskProgressTracker,
    acquire_gpu_with_non_peptide_wait_registration,
    build_failure_meta,
    discard_task_workspace,
    format_subprocess_failure,
    kill_process_group,
    notify_task_terminal,
    quarantine_result_archive,
    raise_if_task_cancelled,
    stream_process_output,
    task_schedule_info,
    truncate_text,
    terminate_task_containers_by_task_id,
    upload_result_to_central_api,
)
from gpu_manager import release_gpu, get_redis_client

BASE_DIR = Path(__file__).resolve().parents[2]
CAPABILITIES_DIR = BASE_DIR / "capabilities"


def _ensure_repo_root_on_path() -> Path | None:
    """Ensure the repo root (containing capabilities/) is on sys.path."""
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    if CAPABILITIES_DIR.is_dir() and str(CAPABILITIES_DIR) not in sys.path:
        sys.path.insert(0, str(CAPABILITIES_DIR))
    return BASE_DIR

_ensure_repo_root_on_path()


logger = logging.getLogger(__name__)

# Subprocess timeout defaults; peptide workflows can disable hard timeouts to
# survive queue contention.
PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT = int(
    getattr(config, "PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT_SECONDS", 0) or 0
)
PEPTIDE_PARENT_SUBPROCESS_TIMEOUT = int(
    getattr(config, "PEPTIDE_PARENT_SUBPROCESS_TIMEOUT_SECONDS", 0) or 0
)
PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS = int(
    getattr(config, "PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS", 30 * 60) or (30 * 60)
)
PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS = int(
    getattr(config, "PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS", 30 * 60) or (30 * 60)
)
PROGRESS_UPDATE_INTERVAL = 20


def _revoke_registered_peptide_subtasks(parent_task_id: str, *, terminate: bool = True) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {
        "found": [],
        "revoked": [],
        "failed": [],
    }
    task_token = str(parent_task_id or "").strip()
    if not task_token:
        return result

    try:
        redis_client = get_redis_client()
    except Exception as exc:
        result["failed"].append(f"redis_unavailable:{exc}")
        return result

    key = candidate_pool.subtask_registry_key(task_token)
    try:
        raw_members = candidate_pool.registered_subtasks(redis_client, task_token)
    except Exception as exc:
        result["failed"].append(f"registry_read_failed:{exc}")
        return result

    subtask_ids = [str(item or "").strip() for item in raw_members if str(item or "").strip()]
    result["found"] = subtask_ids
    for subtask_id in subtask_ids:
        try:
            celery_app.control.revoke(
                subtask_id,
                terminate=terminate,
                signal="SIGTERM" if terminate else None,
                send_event=True,
            )
            result["revoked"].append(subtask_id)
        except Exception as exc:
            result["failed"].append(f"{subtask_id}:{exc}")

    try:
        redis_client.delete(key)
    except Exception as exc:
        logger.warning("Failed to clear revoked-subtask registry key %s: %s", key, exc)

    return result


GPU_RUNTIME_EWMA_KEY_PREFIX = "vbio:gpu_ewma:"
GPU_RUNTIME_EWMA_TTL_SECONDS = 7 * 24 * 3600
GPU_RUNTIME_EWMA_ALPHA = 0.3


def _gpu_ewma_key(capability: str) -> str:
    return f"{GPU_RUNTIME_EWMA_KEY_PREFIX}{str(capability or '').strip()}"


def _update_gpu_runtime_ewma(capability: str, runtime_seconds: float) -> None:
    """按引擎记录单次成功任务的 GPU 占用时长 EWMA(排队 ETA 的服务时长估计;
    仅成功路径记录,失败率高的引擎 ETA 会系统性偏低)。"""
    capability = str(capability or "").strip()
    if not capability or runtime_seconds <= 0:
        return
    try:
        client = get_redis_client()
        raw = client.get(_gpu_ewma_key(capability))
        old = float(raw) if raw else None
        value = runtime_seconds if old is None else (
            (1 - GPU_RUNTIME_EWMA_ALPHA) * old + GPU_RUNTIME_EWMA_ALPHA * runtime_seconds)
        client.setex(_gpu_ewma_key(capability), GPU_RUNTIME_EWMA_TTL_SECONDS, f"{value:.1f}")
    except Exception as exc:
        logger.debug("EWMA 更新失败 (capability=%s): %s", capability, exc)


def _read_gpu_runtime_ewma(capability: str) -> float | None:
    try:
        raw = get_redis_client().get(_gpu_ewma_key(capability))
        return float(raw) if raw else None
    except Exception:
        return None


def _describe_gpu_wait(capability: str) -> str:
    """排队可见性:等卡阶段的池占用、等待任务数与粗略 ETA(写入任务进度文本)。"""
    try:
        from gpu_manager import get_gpu_status
        status = get_gpu_status()
        total = int(status.get("valid_count") or 0)
        busy = int(status.get("in_use_count") or 0)
        waiting = (int(status.get("priority_waiting_live") or 0)
                   + int(status.get("msa_waiting_live") or 0)
                   + int(status.get("waiting_non_peptide_count") or 0))
        parts = [f"{busy}/{total} GPUs busy", f"{waiting} waiting"]
        ewma = _read_gpu_runtime_ewma(capability)
        if ewma and total > 0:
            eta_minutes = max(1, round(ewma * max(1, busy + waiting) / total / 60))
            parts.append(f"ETA ~{eta_minutes} min (粗估)")
        return " (" + ", ".join(parts) + ")"
    except Exception:
        return ""


BOLTZ2SCORE_DEFAULT_RECYCLING_STEPS = 20
BOLTZ2SCORE_DEFAULT_SAMPLING_STEPS = 1
BOLTZ2SCORE_DEFAULT_DIFFUSION_SAMPLES = 1
BOLTZ2SCORE_DEFAULT_MAX_PARALLEL_SAMPLES = 1
BOLTZ2SCORE_DEFAULT_STRUCTURE_REFINE = False
BOLTZ2SCORE_DEFAULT_SEED = 42
BOLTZ2SCORE_REFINE_RECYCLING_STEPS = 3
BOLTZ2SCORE_REFINE_SAMPLING_STEPS = 200
BOLTZ2SCORE_REFINE_DIFFUSION_SAMPLES = 5


def _build_gpu_docker_python_command(
    *,
    task_id: str,
    gpu_id: int,
    task_temp_dir: str,
    runtime_label: str,
    python_entry: list[str],
) -> tuple[list[str], str]:
    image = str(getattr(config, "BOLTZ2_DOCKER_IMAGE", "") or "").strip()
    if not image:
        raise RuntimeError("BOLTZ2_DOCKER_IMAGE 未配置，无法启动 Docker 任务。")

    raw_extra_args = shlex.split(str(getattr(config, "BOLTZ2_DOCKER_EXTRA_ARGS", "") or ""))
    extra_args = sanitize_docker_extra_args(raw_extra_args, log=logger.warning)
    runtime_overridden = any(token == "--runtime" for token in extra_args)
    shm_size = str(getattr(config, "BOLTZ2_DOCKER_SHM_SIZE", "16g") or "").strip()

    container_name = task_container_name(task_id, runtime_label)
    command = ["docker", "run", "--rm", *task_labels(task_id, runtime_label)]
    if not runtime_overridden:
        command.extend(["--runtime", "nvidia"])
    if shm_size and not docker_args_has_flag(extra_args, "--shm-size") and not docker_args_has_flag(extra_args, "--ipc"):
        command.extend(["--shm-size", shm_size])
    command.extend(["--gpus", f"device={int(gpu_id)}"])
    command.extend(["--volume", f"{task_temp_dir}:{task_temp_dir}"])
    command.extend(["--volume", f"{BASE_DIR}:/workspace/vbio:ro"])
    command.extend(["--workdir", "/workspace/vbio"])
    command.extend(["--env", "PYTHONPATH=/workspace/vbio"])
    command.extend(["--env", f"VBIO_TASK_ID={task_id}"])
    msa_server_url = str(getattr(config, "MSA_SERVER_URL", "") or "").strip()
    if msa_server_url:
        command.extend(["--env", f"MSA_SERVER_URL={msa_server_url}"])

    host_cache_dir = str(getattr(config, "BOLTZ2_HOST_CACHE_DIR", "") or "").strip()
    container_cache_dir = str(getattr(config, "BOLTZ2_CONTAINER_CACHE_DIR", "/root/.boltz") or "/root/.boltz").strip() or "/root/.boltz"
    if host_cache_dir:
        os.makedirs(host_cache_dir, exist_ok=True)
        command.extend(["--volume", f"{host_cache_dir}:{container_cache_dir}"])
        command.extend(["--env", f"BOLTZ_CACHE={container_cache_dir}"])

    # MSA cache lives on the big /data partition so container writable layers
    # stop accumulating ~MB-sized .a3m files.
    msa_cache_host = str(getattr(config, "VBIO_MSA_CACHE_DIR", "") or "").strip()
    if msa_cache_host:
        try:
            os.makedirs(msa_cache_host, exist_ok=True)
            command.extend(["--volume", f"{msa_cache_host}:{msa_cache_host}"])
            command.extend(["--env", f"VBIO_MSA_CACHE_DIR={msa_cache_host}"])
        except OSError:
            logger.warning("Task %s: could not prepare MSA cache dir %s; using container default.", task_id, msa_cache_host)

    command.extend(["--user", f"{os.getuid()}:{os.getgid()}"])
    for gid in collect_gpu_device_group_ids():
        command.extend(["--group-add", str(gid)])

    command.extend(extra_args)
    command.append(image)
    command.extend(python_entry)
    return command, container_name


def _should_skip_large_result_file(file_name: str) -> bool:
    """Skip heavy PAE/PDE matrices the UI never reads.

    The Boltz writer emits pae_*/pde_*.npz per diffusion sample (~4 MB each,
    ~2/3 of the archive); every consumer reads PAE/PDE summaries from the
    confidence JSON instead. pldt_*.npz stay (a few KB each). ``*_data_``
    prefixes are kept for archives from older writers.
    """
    lower = file_name.lower()
    if not lower.endswith(".npz"):
        return False
    return (
        lower.startswith("pae_")
        or lower.startswith("pde_")
        or lower.startswith("plddt_data_")
    )


def _positive_int_or_default(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 1 else default


def _read_json_record(path: str) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            parsed = json.load(f)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _read_int_metric(value: Any) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, parsed)


def _read_float_metric(value: Any) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _gpu_pool_device_count() -> int:
    """Authoritative GPU-pool size (valid devices registered at pool init).

    The pool is what schedules candidate subtasks; a missing/empty pool is
    a hard error, not a guess.
    """
    from gpu_manager import get_gpu_status as get_gpu_status_fn

    return int((get_gpu_status_fn() or {}).get("valid_count") or 0)


def _collect_peptide_design_setup_meta(predict_args: dict) -> dict:
    options = predict_args.get('peptide_design_options')
    if not isinstance(options, dict):
        return {}

    setup = {}
    mode = str(options.get('peptideDesignMode') or options.get('peptide_design_mode') or '').strip().lower()
    if mode:
        setup['design_mode'] = mode

    binder_length = _read_int_metric(options.get('peptideBinderLength', options.get('peptide_binder_length')))
    if binder_length is not None:
        setup['binder_length'] = binder_length

    iterations = _read_int_metric(options.get('peptideIterations', options.get('peptide_iterations')))
    if iterations is not None:
        setup['iterations'] = iterations
        setup['total_generations'] = iterations

    population_size = _read_int_metric(options.get('peptidePopulationSize', options.get('peptide_population_size')))
    if population_size is not None:
        setup['population_size'] = population_size

    elite_size = _read_int_metric(options.get('peptideEliteSize', options.get('peptide_elite_size')))
    if elite_size is not None:
        setup['elite_size'] = elite_size

    mutation_rate = _read_float_metric(options.get('peptideMutationRate', options.get('peptide_mutation_rate')))
    if mutation_rate is not None:
        setup['mutation_rate'] = mutation_rate

    return setup


def _normalize_gpu_ids_for_meta(gpu_value: Any) -> list[int]:
    if isinstance(gpu_value, int):
        return [gpu_value]
    if isinstance(gpu_value, (list, tuple)):
        normalized: list[int] = []
        for item in gpu_value:
            try:
                parsed = int(item)
            except (TypeError, ValueError):
                continue
            normalized.append(parsed)
        return normalized
    return []


def _build_peptide_runtime_meta(predict_args: dict, gpu_info: Any) -> dict:
    gpu_ids = _normalize_gpu_ids_for_meta(gpu_info)
    primary_gpu = gpu_ids[0] if gpu_ids else -1
    if len(gpu_ids) > 1:
        status_text = f"Running peptide design on GPUs {', '.join(str(item) for item in gpu_ids)}"
    elif primary_gpu >= 0:
        status_text = f"Running prediction on GPU {primary_gpu}"
    else:
        status_text = "Running peptide design"

    runtime_meta = {
        'status': status_text
    }
    if gpu_ids:
        runtime_meta['gpu_ids'] = gpu_ids
        runtime_meta['gpu_id'] = primary_gpu

    setup_payload = _collect_peptide_design_setup_meta(predict_args)
    progress_path = str(predict_args.get('peptide_progress_path') or '').strip()
    progress_payload = _read_json_record(progress_path)
    peptide_progress_raw = progress_payload.get('peptide_design') if isinstance(progress_payload, dict) else {}
    peptide_progress = peptide_progress_raw if isinstance(peptide_progress_raw, dict) else {}

    status_override = str(
        peptide_progress.get('current_status')
        or peptide_progress.get('status_message')
        or ''
    ).strip()
    if status_override:
        runtime_meta['status'] = status_override

    merged_peptide = {
        **setup_payload,
        **peptide_progress
    }
    if merged_peptide:
        runtime_meta['peptide_design'] = merged_peptide

    progress_meta = {}
    for key in (
        'current_generation',
        'generation',
        'total_generations',
        'completed_tasks',
        'pending_tasks',
        'total_tasks',
        'best_score',
        'progress_percent',
        'current_status',
        'status_message',
        'generation_total_tasks',
        'generation_completed_tasks',
        'generation_running_tasks',
        'generation_queued_tasks',
        'elapsed_seconds',
        'estimated_remaining_seconds',
        'estimated_completion_time',
        'candidates_evaluated',
        'adaptive_mutation_rate',
        'stagnant_generations',
        'current_best_sequences',
        'best_sequences',
        'candidates',
        'candidate_count',
    ):
        if key in peptide_progress:
            progress_meta[key] = peptide_progress[key]

    if progress_meta:
        runtime_meta['progress'] = progress_meta

    options = predict_args.get('peptide_design_options')
    if isinstance(options, dict) and options:
        runtime_meta['request'] = {
            'options': options
        }

    return runtime_meta


def _normalize_prediction_workflow(raw_workflow: Any) -> str:
    workflow = str(raw_workflow or '').strip().lower()
    if workflow in {'peptide', 'peptide_designer', 'designer'}:
        return 'peptide_design'
    if workflow == 'peptide_design':
        return workflow
    return 'prediction'


def _resolve_rfd4_parent_subprocess_timeout(predict_args: dict) -> int:
    """RFD4 strategy parent: stems (NCAA x length) x per-run generation budget,
    plus the verify-dispatch tail. Unrelated to the ESM3 wave formula."""
    options = predict_args.get('peptide_design_options')
    if not isinstance(options, dict):
        options = {}

    def _int(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    seed_len = len(str(options.get('peptideSequenceMask')
                       or options.get('peptide_sequence_mask') or '').strip())
    len_lo = max(1, _int(options.get('peptideLengthMin') or options.get('peptide_length_min')))
    len_hi = max(len_lo, _int(options.get('peptideLengthMax') or options.get('peptide_length_max')))
    ncaa_raw = options.get('peptideNcaaCcds') or options.get('peptide_ncaa_ccds') or []
    ncaa_count = len(ncaa_raw.split(',')) if isinstance(ncaa_raw, str) and ncaa_raw.strip() else len(ncaa_raw) if isinstance(ncaa_raw, list) else 0
    stems = max(1, (ncaa_count or 1)) * max(1, len_hi - len_lo + 1)
    per_run_budget = 2 * 3600  # run_rfd4_backend --timeout-min 120
    estimated = stems * per_run_budget + 1800
    resolved = max(SUBPROCESS_TIMEOUT, estimated)
    logger.info(
        "Resolved rfd4 parent subprocess timeout: %ss (stems=%s per_run=%ss)",
        resolved, stems, per_run_budget)
    return resolved


def _resolve_peptide_parent_subprocess_timeout(predict_args: dict) -> int:
    options = predict_args.get('peptide_design_options')
    if not isinstance(options, dict):
        options = {}

    iterations = _read_int_metric(options.get('peptideIterations', options.get('peptide_iterations')))
    population_size = _read_int_metric(options.get('peptidePopulationSize', options.get('peptide_population_size')))
    safe_iterations = max(1, iterations if isinstance(iterations, int) else 12)
    safe_population = max(1, population_size if isinstance(population_size, int) else 16)
    total_candidates = safe_iterations * safe_population

    # 候选子任务全量入队，由 GPU 池调度：波次只取决于池的设备数这一个权威值。
    pool_devices = _gpu_pool_device_count()
    if pool_devices <= 0:
        raise RuntimeError(
            "GPU pool has no valid devices; cannot schedule peptide design candidate subtasks."
        )
    wave_count = safe_iterations * max(1, -(-safe_population // pool_devices))
    per_wave_timeout = max(
        60,
        PEPTIDE_PARENT_TIMEOUT_PER_WAVE_SECONDS,
        PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT,
    )
    estimated_timeout = (
        wave_count * per_wave_timeout
        + max(0, PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS)
    )
    if PEPTIDE_PARENT_SUBPROCESS_TIMEOUT <= 0:
        logger.info(
            "Resolved peptide parent subprocess timeout: disabled "
            "(estimated=%ss iterations=%s population=%s total_candidates=%s pool_devices=%s per_wave=%ss buffer=%ss)",
            estimated_timeout,
            safe_iterations,
            safe_population,
            total_candidates,
            pool_devices,
            per_wave_timeout,
            PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS,
        )
        return 0

    effective_timeout = max(SUBPROCESS_TIMEOUT, min(estimated_timeout, PEPTIDE_PARENT_SUBPROCESS_TIMEOUT))

    logger.info(
        "Resolved peptide parent subprocess timeout: effective=%ss estimated=%ss cap=%ss "
        "(iterations=%s population=%s total_candidates=%s pool_devices=%s per_wave=%ss buffer=%ss)",
        effective_timeout,
        estimated_timeout,
        PEPTIDE_PARENT_SUBPROCESS_TIMEOUT,
        safe_iterations,
        safe_population,
        total_candidates,
        pool_devices,
        per_wave_timeout,
        PEPTIDE_PARENT_TIMEOUT_BUFFER_SECONDS,
    )

    if estimated_timeout > PEPTIDE_PARENT_SUBPROCESS_TIMEOUT:
        logger.warning(
            "Peptide parent timeout estimate (%ss) exceeds configured cap (%ss). "
            "Using capped timeout. iterations=%s population=%s pool_devices=%s total_candidates=%s",
            estimated_timeout,
            PEPTIDE_PARENT_SUBPROCESS_TIMEOUT,
            safe_iterations,
            safe_population,
            pool_devices,
            total_candidates,
        )

    return effective_timeout


def _communicate_with_optional_timeout(process: subprocess.Popen, timeout_seconds: int) -> tuple[str, str]:
    if int(timeout_seconds or 0) <= 0:
        return process.communicate()
    return process.communicate(timeout=timeout_seconds)


def _persist_affinity_uploads(task_id: str, *, target: tuple[str, str], ligand: tuple[Optional[str], Optional[str]]) -> None:
    uploads_dir = resolve_backend_results_root("boltz2score", task_id, task_id) / "runtime" / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    for default_name, (filename, content) in (("target.pdb", target), ("ligand.sdf", ligand)):
        if not filename or not content:
            continue
        safe_name = secure_filename(filename) or default_name
        with open(uploads_dir / safe_name, "w", encoding="utf-8") as f:
            f.write(content)


def _write_smiles_to_sdf(smiles: str, out_path: str) -> None:
    """Build a 3D ligand from SMILES and write SDF for Boltz2Score separate mode."""
    from rdkit import Chem
    from rdkit.Chem import AllChem

    smiles = (smiles or "").strip()
    if not smiles:
        raise ValueError("ligand_smiles is empty.")

    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError("Invalid ligand_smiles; RDKit failed to parse.")

    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.randomSeed = 0xB07A
    status = AllChem.EmbedMolecule(mol, params)
    if status != 0:
        status = AllChem.EmbedMolecule(mol, randomSeed=0xB07A, useRandomCoords=True)
    if status != 0:
        raise ValueError("Failed to generate 3D conformer from ligand_smiles.")

    try:
        AllChem.MMFFOptimizeMolecule(mol, maxIters=500)
    except Exception:
        try:
            AllChem.UFFOptimizeMolecule(mol, maxIters=500)
        except Exception:
            pass

    mol.SetProp("_Name", "LIG")
    writer = Chem.SDWriter(out_path)
    try:
        writer.write(mol)
    finally:
        writer.close()


def _trim_sdf_to_first_valid_molecule(path: str) -> bool:
    """Keep only the first valid molecule in an SDF file.

    Returns True when the file was rewritten (multiple valid molecules were
    present), else False.
    """
    normalized_path = str(path or "").strip()
    if not normalized_path or not normalized_path.lower().endswith(".sdf"):
        return False

    from rdkit import Chem

    supplier = Chem.SDMolSupplier(normalized_path, removeHs=False)
    first_valid = None
    valid_count = 0
    for mol in supplier:
        if mol is None:
            continue
        valid_count += 1
        if first_valid is None:
            first_valid = Chem.Mol(mol)
        if valid_count >= 2:
            break

    if first_valid is None or valid_count < 2:
        return False

    writer = Chem.SDWriter(normalized_path)
    try:
        writer.write(first_valid)
    finally:
        writer.close()
    return True


def _extract_protein_chain_ids_from_pdb(pdb_path: str) -> list[str]:
    """Extract unique protein chain IDs from ATOM records in a PDB file."""
    chain_ids: set[str] = set()
    try:
        with open(pdb_path, "r", encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                if not line.startswith("ATOM"):
                    continue
                if len(line) <= 21:
                    continue
                chain_id = line[21].strip()
                if chain_id:
                    chain_ids.add(chain_id)
    except Exception:
        return []
    return sorted(chain_ids)


def _extract_protein_chain_ids_from_structure(structure_path: str) -> list[str]:
    """Extract protein chain IDs from PDB/mmCIF without modifying coordinates."""
    path = Path(structure_path)
    suffix = path.suffix.lower()
    if suffix in {".pdb", ".ent"}:
        return _extract_protein_chain_ids_from_pdb(str(path))

    if suffix not in {".cif", ".mmcif"}:
        return []

    try:
        import gemmi

        structure = gemmi.read_structure(str(path))
        chain_ids: set[str] = set()
        for model in structure:
            for chain in model:
                for residue in chain:
                    if residue.het_flag == "A":
                        chain_id = (chain.name or "").strip()
                        if chain_id:
                            chain_ids.add(chain_id)
                        break
        return sorted(chain_ids)
    except Exception:
        return []


@celery_app.task(name="backend.worker.tasks.flush_notification_digest")
def flush_notification_digest(to_email: str) -> None:
    """Send the batched summary for one recipient (scheduled with a countdown
    when their digest window opened; see backend.services.mailer)."""
    try:
        from backend.services.mailer import flush_notification_digest as flush
        flush(to_email)
    except Exception:
        logger.error("digest flush failed for %s", to_email, exc_info=True)


@celery_app.task(bind=True, acks_late=False)
def predict_task(self, predict_args: dict):
    """
    Launch an isolated prediction subprocess: GPU management, subprocess
    timeout control, progress tracking, and authenticated result upload.

    acks_late=False on purpose: peptide-design parents run for DAYS while the
    broker visibility timeout is 24h — late-ack multi-day tasks are therefore
    GUARANTEED redelivered mid-run/after completion, and the duplicate process
    races the original: it re-exports from checkpoints whose tmp paths were
    cleaned, ships hollow/dissociated zips over finished ones, and marks
    finished tasks FAILURE. At-most-once + manual resubmit (checkpointed) is
    the only safe delivery mode for this task.
    """
    gpu_id = -1
    gpu_acquired_at = 0.0
    task_capability = ""
    allocated_gpu_ids: list[int] = []
    reported_gpu_id = -1
    reported_gpu_ids: list[int] = []
    task_id = self.request.id
    task_temp_dir = None 
    output_archive_path = ""
    tracker = None
    is_peptide_design = False
    subprocess_timeout = SUBPROCESS_TIMEOUT

    try:
        # 初始化进度跟踪器
        redis_client = get_redis_client()
        raise_if_task_cancelled(redis_client, task_id)
        tracker = TaskProgressTracker(task_id, redis_client)
        tracker.start_heartbeat()
        tracker.update_status("starting", "Initializing task")
        raise_if_task_cancelled(redis_client, task_id)
        normalized_workflow = _normalize_prediction_workflow(predict_args.get('workflow'))
        peptide_options = predict_args.get('peptide_design_options') or {}
        proposer_backend = str(
            peptide_options.get('peptideProposerBackend')
            or peptide_options.get('peptide_proposer_backend') or 'esm3'
        ).strip().lower()
        # RFD4 strategy generates inside the parent task: it needs a GPU like
        # any prediction, unlike the ESM3 loop whose heavy work runs per candidate.
        is_peptide_design = normalized_workflow == 'peptide_design'
        low_vram = coerce_bool(predict_args.get("low_vram"), False)
        if normalized_workflow == 'peptide_design':
            if proposer_backend == 'rfd4':
                subprocess_timeout = _resolve_rfd4_parent_subprocess_timeout(predict_args)
            else:
                subprocess_timeout = _resolve_peptide_parent_subprocess_timeout(predict_args)
        if is_peptide_design:
            logger.info(
                f"Task {task_id}: Peptide workflow detected. "
                "Using per-candidate GPU allocation to avoid long GPU reservation."
            )
            self.update_state(
                state='PROGRESS',
                meta={'status': 'Scheduling peptide candidate subtasks (GPU allocated per candidate)'}
            )
            tracker.update_status("preparing", "Scheduling peptide candidate subtasks")
        else:
            tracker.update_status("preparing", "Resolving CCD codes")
            predict_args["ccd_resolution"] = resolve_ccd_before_gpu(
                predict_args.get("backend"), predict_args.get("yaml_content"),
                predict_args.get("custom_ccd_molecules"))
            logger.info(f"Task {task_id}: Attempting to acquire GPU.")
            task_capability, task_priority = task_schedule_info(self)
            tracker.update_status("acquiring_gpu", "Waiting for GPU allocation" + _describe_gpu_wait(task_capability))
            raise_if_task_cancelled(redis_client, task_id)
            gpu_id = acquire_gpu_with_non_peptide_wait_registration(
                task_id=task_id, timeout=0, priority=task_priority,
                cancel_check=lambda: raise_if_task_cancelled(redis_client, task_id))
            gpu_acquired_at = time.time()
            raise_if_task_cancelled(redis_client, task_id)
            allocated_gpu_ids = [gpu_id]
            reported_gpu_id = gpu_id
            reported_gpu_ids = list(allocated_gpu_ids)
            self.update_state(state='PROGRESS', meta={'status': f'Acquired GPU {gpu_id}. Starting computation.'})
            logger.info(f"Task {task_id}: Acquired GPU {gpu_id}. Creating temporary directory.")
            tracker.update_status("gpu_acquired", f"Using GPU {gpu_id}")
        
        task_temp_dir = str(task_storage().scratch.task_dir(task_id, "boltz_task"))
        output_archive_path = os.path.join(task_temp_dir, task_storage().results.archive_name(task_id))
        predict_args['output_archive_path'] = output_archive_path
        predict_args['task_id'] = task_id
        if is_peptide_design:
            predict_args['peptide_progress_path'] = os.path.join(task_temp_dir, "peptide_progress.json")

        args_file_path = os.path.join(task_temp_dir, 'args.json')
        with open(args_file_path, 'w') as f:
            json.dump(predict_args, f)
        logger.info(f"Task {task_id}: Arguments saved to '{args_file_path}'.")
        tracker.update_status("preparing", "Setting up temporary workspace")

        proc_env = os.environ.copy()
        if is_peptide_design:
            # Parent peptide workflow only orchestrates candidate workers.
            proc_env.pop("CUDA_VISIBLE_DEVICES", None)
            proc_env.pop("VBIO_ASSIGNED_GPU_ID", None)
        else:
            proc_env["CUDA_VISIBLE_DEVICES"] = str(gpu_id)
            # Host GPU index for nested docker runtimes so they don't fall back to GPU 0.
            proc_env["VBIO_ASSIGNED_GPU_ID"] = str(gpu_id)
        proc_env["VBIO_TASK_ID"] = task_id
        raise_if_task_cancelled(redis_client, task_id)
        
        command = [
            sys.executable,
            "-m",
            "backend.runtime.run_single_prediction",
            args_file_path 
        ]

        if is_peptide_design:
            logger.info(
                f"Task {task_id}: Running peptide orchestration subprocess. "
                f"Subprocess timeout: {'disabled' if subprocess_timeout <= 0 else f'{subprocess_timeout}s'}. "
                f"Command: {' '.join(command)}"
            )
            initial_runtime_meta = _build_peptide_runtime_meta(predict_args, allocated_gpu_ids)
            initial_runtime_meta['subprocess_timeout_seconds'] = subprocess_timeout
            self.update_state(state='PROGRESS', meta=initial_runtime_meta)
            tracker.update_status(
                "running",
                str(initial_runtime_meta.get('status') or "Executing peptide candidate subtasks"),
                payload=initial_runtime_meta
            )
        else:
            gpu_log_text = str(gpu_id)
            logger.info(
                f"Task {task_id}: Running prediction on GPU {gpu_log_text}. "
                f"Subprocess timeout: {subprocess_timeout}s. Command: {' '.join(command)}"
            )
            self.update_state(state='PROGRESS', meta={'status': f'Running prediction on GPU {gpu_id}'})
            tracker.update_status("running", f"Executing prediction with GPU {gpu_id}")
        
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=proc_env,
            start_new_session=True
        )
        
        # 注册进程ID用于监控
        tracker.register_process(process.pid)

        progress_stop_event = threading.Event()
        progress_thread = None
        if is_peptide_design:
            def _emit_peptide_progress() -> None:
                last_meta = None
                while not progress_stop_event.wait(PROGRESS_UPDATE_INTERVAL):
                    try:
                        runtime_meta = _build_peptide_runtime_meta(predict_args, allocated_gpu_ids)
                        if runtime_meta == last_meta:
                            continue
                        status_text = str(runtime_meta.get('status') or '').strip()
                        if status_text:
                            tracker.update_status("running", status_text, payload=runtime_meta)
                        try:
                            # progress thread runs outside the task request
                            # context, so update_state needs the task id
                            # passed explicitly
                            self.update_state(
                                state='PROGRESS', meta=runtime_meta,
                                task_id=task_id)
                        except Exception as state_exc:
                            logger.warning(
                                "Task %s: Failed to update Celery peptide progress state: %s",
                                task_id,
                                state_exc,
                            )
                        last_meta = runtime_meta
                    except Exception as progress_exc:
                        logger.warning(
                            "Task %s: Failed to emit peptide progress update: %s",
                            task_id,
                            progress_exc,
                        )

            progress_thread = threading.Thread(
                target=_emit_peptide_progress,
                daemon=True,
                name=f"peptide-progress-{task_id[:8]}"
            )
            progress_thread.start()

        stdout = ''
        stderr = ''
        try:
            stdout, stderr = _communicate_with_optional_timeout(process, subprocess_timeout)
        except subprocess.TimeoutExpired as e:
            stdout, stderr = kill_process_group(process)
            revoked_summary = None
            if is_peptide_design:
                revoked_summary = _revoke_registered_peptide_subtasks(task_id, terminate=True)
            error_message = (
                f"Subprocess for task {task_id} timed out after {subprocess_timeout} seconds.\n"
                f"Stderr (tail):\n{truncate_text(stderr, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}\n"
                f"Stdout (tail):\n{truncate_text(stdout, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}"
            )
            if revoked_summary and (
                revoked_summary.get("found")
                or revoked_summary.get("revoked")
                or revoked_summary.get("failed")
            ):
                error_message = (
                    f"{error_message}\n"
                    f"Revoked peptide subtasks: {json.dumps(revoked_summary, ensure_ascii=False)}"
                )
            logger.error(error_message)
            tracker.update_status("timeout", f"Process timeout after {subprocess_timeout}s")
            raise SubprocessHardTimeout(error_message) from e
        finally:
            progress_stop_event.set()
            if progress_thread and progress_thread.is_alive():
                progress_thread.join(timeout=5)

        if process.returncode != 0:
            error_message = format_subprocess_failure("task", task_id, process.returncode, stderr, stdout)
            logger.error(error_message)
            tracker.update_status("failed", f"Process failed with exit code {process.returncode}")
            raise RuntimeError(error_message)
        
        logger.info(f"Task {task_id}: Subprocess completed successfully. Checking for results archive.")
        tracker.update_status("processing_output", "Processing results")

        if not os.path.exists(output_archive_path):
            error_message = f"Subprocess completed, but no results archive found at expected path: {output_archive_path}. Stderr: {stderr}"
            logger.error(error_message)
            tracker.update_status("failed", "No results archive found")
            raise FileNotFoundError(error_message)
        
        self.update_state(state='PROGRESS', meta={'status': f'Uploading results for task {task_id}'})
        logger.info(f"Task {task_id}: Results archive found at '{output_archive_path}'. Initiating upload.")
        tracker.update_status("uploading", "Uploading results to central API")

        if allocated_gpu_ids:
            released = sorted(set(allocated_gpu_ids))
            for allocated_gpu in released:
                release_gpu(gpu_id=allocated_gpu, task_id=task_id)
            logger.info(f"Task {task_id}: Released GPUs {released} before result upload.")
            allocated_gpu_ids = []
            gpu_id = -1
        if gpu_acquired_at:
            _update_gpu_runtime_ewma(task_capability, time.time() - gpu_acquired_at)
            gpu_acquired_at = 0.0

        design_runtime_meta = {}
        if is_peptide_design:
            try:
                parsed_progress = _read_json_record(str(predict_args.get('peptide_progress_path') or '').strip())
                if isinstance(parsed_progress, dict):
                    design_runtime_meta = parsed_progress
            except Exception as progress_exc:
                logger.warning(f"Task {task_id}: Failed to read peptide progress metadata: {progress_exc}")
        
        upload_response = upload_result_to_central_api(task_id, output_archive_path, os.path.basename(output_archive_path))
        
        final_meta = {
            'status': 'Complete', 
            'gpu_id': reported_gpu_id,
            'gpu_ids': reported_gpu_ids,
            'upload_info': upload_response,
            'result_file': os.path.basename(output_archive_path) 
        }
        if design_runtime_meta:
            final_meta.update(design_runtime_meta)
        self.update_state(state='SUCCESS', meta=final_meta)
        logger.info(f"Task {task_id}: Prediction completed and results uploaded successfully. Final status: SUCCESS.")
        tracker.update_status("completed", "Task completed successfully")
        notify_task_terminal(predict_args, task_id, "SUCCESS", "prediction")
        return final_meta

    except Ignore:
        raise
    except Exception as e:
        logger.error(f"Task {task_id} failed: {e}", exc_info=True)
        if output_archive_path and os.path.exists(output_archive_path):
            quarantine_result_archive(task_id, output_archive_path)
        # 父任务失败时撤销已排队候选，避免空跑 GPU 推理。
        if is_peptide_design:
            try:
                revoked = _revoke_registered_peptide_subtasks(task_id, terminate=True)
                if revoked and (
                    revoked.get("found") or revoked.get("revoked") or revoked.get("failed")
                ):
                    logger.warning(
                        f"Task {task_id}: revoked peptide subtasks after parent failure: "
                        f"{json.dumps(revoked, ensure_ascii=False)}"
                    )
            except Exception as revoke_exc:
                logger.warning(f"Task {task_id}: peptide subtask revocation failed: {revoke_exc}")
        if tracker:
            tracker.update_status("failed", truncate_text(e, MAX_STATUS_DETAILS_CHARS))
        self.update_state(state='FAILURE', meta=build_failure_meta(e))
        notify_task_terminal(predict_args, task_id, "FAILURE", "prediction")
        raise e

    finally:
        terminate_task_containers_by_task_id(task_id)

        if allocated_gpu_ids:
            released = set()
            for allocated_gpu in allocated_gpu_ids:
                if allocated_gpu in released:
                    continue
                released.add(allocated_gpu)
                release_gpu(gpu_id=allocated_gpu, task_id=task_id)
            logger.info(f"Task {task_id}: Released GPUs {sorted(released)}.")
        elif gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
            logger.info(f"Task {task_id}: Released GPU {gpu_id}.")
        
        if task_temp_dir and os.path.exists(task_temp_dir):
            try:
                task_storage().scratch.release(Path(task_temp_dir))
                logger.info(f"Task {task_id}: Cleaned up temporary directory '{task_temp_dir}'.")
            except OSError as cleanup_exc:
                logger.warning(f"Task {task_id}: temp dir cleanup failed ({cleanup_exc}).")

        if tracker:
            tracker.stop_heartbeat()
            logger.info(f"Task {task_id}: Cleanup completed")


@celery_app.task(
    bind=True, name="tasks.peptide_candidate_worker_task",
    # Transient-infrastructure retry: network/timeout failures get backoff
    # with jitter (prevents GPU-pool thundering herd). Application errors
    # fail fast; acks_late + reject_on_worker_lost handle worker-crash
    # requeue instead.
    autoretry_for=TRANSIENT_ERRORS,
    retry_backoff=30,
    retry_backoff_max=600,
    retry_jitter=True,
    max_retries=3,
    acks_late=True,
    reject_on_worker_lost=True,
)
def peptide_candidate_worker_task(self, worker_payload: dict):
    """
    Execute one peptide-design candidate as an independent Celery task.
    GPU allocation is handled inside backend.runtime.run_single_prediction worker mode.
    """
    # Poison-pill guard: reject_on_worker_lost requeues with retries
    # unchanged, so max_retries never increments on the crash-requeue path.
    # Track delivery attempts and abort after 4 to stop the loop.
    redelivery_key = f"vbio:redelivery:{self.request.id}"
    try:
        guard_redis = get_redis_client()
        if not guard_redis.set(redelivery_key, 1, nx=True, ex=3600):
            attempts = guard_redis.incr(redelivery_key)
        else:
            attempts = 1
        if attempts > 4:
            raise RuntimeError(
                f"Candidate task {self.request.id[:8]} exceeded 4 worker "
                "redeliveries — aborting to protect the GPU pool")
    except RuntimeError:
        raise
    except redis.RedisError:
        # Redis unreachable: guard disabled for this delivery; the counter
        # TTL bounds the exposure window.
        logger.warning("redelivery guard unavailable (Redis unreachable) for %s",
                       self.request.id)

    # Parent-plan cancellation: queued candidates must not start (and burn a
    # GPU slot for hours) for a plan the user already cancelled. The payload
    # carries the parent task id; the marker is the same task_cancelled:<id>
    # key terminate_task_runtime writes for the parent.
    candidate_lock_held = False
    parent_task_id = str((worker_payload or {}).get("parent_task_id") or "").strip()
    if parent_task_id:
        try:
            if get_redis_client().exists(f"task_cancelled:{parent_task_id}"):
                logger.info(
                    "Candidate %s: parent plan %s is cancelled — not starting.",
                    self.request.id[:8], parent_task_id[:8])
                raise Ignore()
        except Ignore:
            raise
        except Exception:
            logger.warning("Candidate %s: parent cancel-marker check failed; starting anyway.",
                           self.request.id[:8])

    # Single-run lock: acks_late + 24h visibility means a candidate that sits
    # queued >24h (GPU pool contention) is redelivered while the first delivery
    # may still be running/starting — two processes racing on one candidate_dir.
    # The lock trades crash-requeue recovery for double-run prevention; the
    # parent surfaces a missing candidate result honestly, and 24h bounds any
    # leak. Released in the finally below on normal completion.
    candidate_lock_key = f"vbio:cand-lock:{self.request.id}"
    try:
        lock_redis = get_redis_client()
        if not lock_redis.set(candidate_lock_key, "held", nx=True, ex=24 * 3600):
            logger.info(
                "Candidate %s: single-run lock held elsewhere — duplicate delivery ignored.",
                self.request.id[:8])
            raise Ignore()
    except Ignore:
        raise
    except Exception:
        logger.warning("Candidate %s: single-run lock unavailable; proceeding unlocked.",
                       self.request.id[:8])
    else:
        candidate_lock_held = True

    task_id = self.request.id
    process = None
    try:
        if not isinstance(worker_payload, dict):
            raise ValueError("peptide_candidate_worker_task requires a dict payload.")

        candidate_dir = str(worker_payload.get("candidate_dir") or "").strip()
        if not candidate_dir:
            raise ValueError("peptide_candidate_worker_task requires candidate_dir.")
        os.makedirs(candidate_dir, exist_ok=True)

        archive_path = str(worker_payload.get("archive_path") or "").strip()
        if not archive_path:
            archive_path = os.path.join(candidate_dir, "result.zip")

        args_path = str(worker_payload.get("worker_args_path") or "").strip()
        if not args_path:
            args_path = os.path.join(candidate_dir, "worker_args.json")

        candidate_predict_args = worker_payload.get("predict_args", {}) or {}

        payload = {
            "__peptide_candidate_worker__": True,
            "temp_dir": candidate_dir,
            "yaml_content": worker_payload.get("candidate_yaml"),
            "output_archive_path": archive_path,
            "predict_args": candidate_predict_args,
            "mol1_pocket_sequence_contacts": worker_payload.get("pocket_sequence_contacts"),
            "model_name": worker_payload.get("model_name"),
            "backend": str(worker_payload.get("backend") or "boltz"),
            "__peptide_worker_acquire_gpu__": True,
            "__peptide_worker_task_id__": str(task_id),
        }
        with open(args_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)

        proc_env = os.environ.copy()
        proc_env.pop("CUDA_VISIBLE_DEVICES", None)
        proc_env["VBIO_TASK_ID"] = str(task_id)
        proc_env["VBIO_PEPTIDE_WORKER_TASK_ID"] = str(task_id)
        if parent_task_id:
            proc_env["VBIO_PARENT_TASK_ID"] = str(parent_task_id)

        command = [sys.executable, "-m", "backend.runtime.run_single_prediction", args_path]
        self.update_state(state="PROGRESS", meta={"status": "Peptide candidate task started"})
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=proc_env,
            start_new_session=True,
        )

        try:
            stdout, stderr = _communicate_with_optional_timeout(process, PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            stdout, stderr = kill_process_group(process)
            raise SubprocessHardTimeout(
                f"Peptide candidate task {task_id} timed out after {PEPTIDE_CANDIDATE_SUBPROCESS_TIMEOUT}s.\n"
                f"Stderr (tail):\n{truncate_text(stderr, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}\n"
                f"Stdout (tail):\n{truncate_text(stdout, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}"
            ) from exc
    finally:
        if process is not None:
            try:
                terminate_task_containers_by_task_id(task_id)
            except Exception:
                pass
        if candidate_lock_held:
            try:
                get_redis_client().delete(f"vbio:cand-lock:{task_id}")
            except Exception:
                pass

    if process.returncode != 0:
        raise RuntimeError(format_subprocess_failure("peptide candidate task", task_id, process.returncode, stderr, stdout))

    if not os.path.exists(archive_path):
        raise FileNotFoundError(f"Peptide candidate task {task_id} completed without archive: {archive_path}")

    self.update_state(state="SUCCESS", meta={"status": "Complete", "archive_path": archive_path})
    return {
        "task_id": task_id,
        "archive_path": archive_path,
        "candidate_dir": candidate_dir,
    }


    

@celery_app.task(
    bind=True,
    soft_time_limit=config.BOLTZ2SCORE_TASK_SOFT_TIME_LIMIT_SECONDS,
    time_limit=config.BOLTZ2SCORE_TASK_HARD_TIME_LIMIT_SECONDS,
)
def boltz2score_task(self, score_args: dict):
    """Celery task for running Boltz2Score (confidence; optional affinity)."""
    gpu_id = -1
    reported_gpu_id = -1
    gpu_acquired_at = 0.0
    task_capability = ""
    task_id = self.request.id
    task_temp_dir = None
    output_archive_path = ""
    tracker = None

    try:
        redis_client = get_redis_client()
        tracker = TaskProgressTracker(task_id, redis_client)
        tracker.start_heartbeat()
        tracker.update_status("starting", "Initializing Boltz2Score task")

        # Fail before GPU allocation: dock builds the ligand from SMILES, and
        # an empty SMILES would only fail deep inside the container after
        # the GPU is reserved.
        if str(score_args.get('mode') or 'dock').strip().lower() == 'dock' and not str(score_args.get('ligand_smiles') or '').strip():
            raise RuntimeError("dock mode requires a non-empty ligand_smiles.")

        logger.info(f"Task {task_id}: Attempting to acquire GPU for Boltz2Score.")
        raise_if_task_cancelled(redis_client, task_id)
        task_capability, task_priority = task_schedule_info(self)
        tracker.update_status("acquiring_gpu", "Waiting for GPU allocation" + _describe_gpu_wait(task_capability))

        gpu_id = acquire_gpu_with_non_peptide_wait_registration(
            task_id=task_id, timeout=0, priority=task_priority,
            cancel_check=lambda: raise_if_task_cancelled(redis_client, task_id))
        gpu_acquired_at = time.time()
        reported_gpu_id = gpu_id
        raise_if_task_cancelled(redis_client, task_id)
        self.update_state(state='PROGRESS', meta={'status': f'Acquired GPU {gpu_id}. Starting Boltz2Score.'})
        logger.info(f"Task {task_id}: Acquired GPU {gpu_id}. Creating temporary directory.")
        tracker.update_status("gpu_acquired", f"Using GPU {gpu_id}")

        task_temp_dir = str(task_storage().scratch.task_dir(task_id, "boltz2score_task"))
        input_filename = None
        input_file_path = None
        extra_archive_files = []
        inputs_dir = None
        using_separate_inputs = False

        has_protein_input = 'protein_file_content' in score_args
        has_ligand_file_input = 'ligand_file_content' in score_args
        has_ligand_smiles_input = bool((score_args.get('ligand_smiles') or '').strip())
        staging_mode = str(score_args.get('mode') or 'dock').strip().lower()

        if has_protein_input and (has_ligand_file_input or has_ligand_smiles_input):
            using_separate_inputs = True
            protein_filename = secure_filename(score_args['protein_filename']) or 'protein.pdb'
            ligand_filename = secure_filename(score_args.get('ligand_filename') or "ligand.sdf")

            protein_file_path = os.path.join(task_temp_dir, protein_filename)
            with open(protein_file_path, 'w', encoding='utf-8') as f:
                f.write(score_args['protein_file_content'])

            _persist_affinity_uploads(
                task_id,
                target=(protein_filename, score_args['protein_file_content']),
                ligand=(score_args.get('ligand_filename'), score_args.get('ligand_file_content')),
            )

            ligand_file_path = os.path.join(task_temp_dir, ligand_filename)
            if staging_mode == 'dock':
                # dock mode: the capability generates the 3-D conformer from
                # SMILES itself; no ligand file is staged.
                ligand_file_path = None
            elif has_ligand_file_input:
                with open(ligand_file_path, 'w', encoding='utf-8') as f:
                    f.write(score_args['ligand_file_content'])
                if _trim_sdf_to_first_valid_molecule(ligand_file_path):
                    logger.info(
                        "Task %s: detected multi-molecule ligand SDF; keeping only the first valid ligand entry.",
                        task_id,
                    )
            else:
                if not ligand_filename.lower().endswith('.sdf'):
                    ligand_filename = f"{Path(ligand_filename).stem or 'ligand'}.sdf"
                    ligand_file_path = os.path.join(task_temp_dir, ligand_filename)
                _write_smiles_to_sdf(score_args['ligand_smiles'], ligand_file_path)
                logger.info(
                    "Task %s: Generated ligand SDF from SMILES for Boltz2Score separate mode.",
                    task_id,
                )

            detected_target_chain = None
            if not score_args.get('target_chain'):
                detected_chain_ids = _extract_protein_chain_ids_from_structure(protein_file_path)
                if detected_chain_ids:
                    detected_target_chain = ",".join(detected_chain_ids)

            input_file_path = None
            input_filename = None

            inputs_dir = os.path.join(task_temp_dir, "inputs")
            os.makedirs(inputs_dir, exist_ok=True)
            shutil.copyfile(protein_file_path, os.path.join(inputs_dir, protein_filename))
            if ligand_file_path:
                shutil.copyfile(ligand_file_path, os.path.join(inputs_dir, ligand_filename))
                extra_archive_files.extend([
                    os.path.join(inputs_dir, protein_filename),
                    os.path.join(inputs_dir, ligand_filename),
                ])
            else:
                extra_archive_files.append(os.path.join(inputs_dir, protein_filename))

        else:
            input_filename = secure_filename(score_args['input_filename']) or 'input.cif'
            input_file_path = os.path.join(task_temp_dir, input_filename)
            with open(input_file_path, 'w', encoding='utf-8') as f:
                f.write(score_args['input_file_content'])

        output_dir = os.path.join(task_temp_dir, "output")
        work_dir = os.path.join(task_temp_dir, "work")
        os.makedirs(output_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)

        structure_refine = coerce_bool(
            score_args.get('structure_refine'),
            BOLTZ2SCORE_DEFAULT_STRUCTURE_REFINE,
        )
        requested_mode = str(score_args.get('mode') or 'dock').strip().lower()
        if requested_mode not in {'score', 'pose', 'refine', 'interface', 'dock'}:
            # The route validates modes; an unknown mode here means route/worker
            # drift or a task enqueued outside the API — fail instead of
            # silently running as 'score'.
            raise ValueError(
                f"Unsupported boltz2score mode {requested_mode!r}; "
                "expected one of score/pose/refine/interface/dock."
            )
        compute_ipsae = coerce_bool(score_args.get('compute_ipsae'), False)
        # boltz2score 推理必须走 MSA server（历史开关已失效，恒为 True）
        use_msa_server = True
        msa_server_url = str(getattr(config, "MSA_SERVER_URL", "") or "").strip()
        if not msa_server_url:
            raise RuntimeError("MSA_SERVER_URL 未配置，无法执行 boltz2score 任务。")
        default_recycling_steps = (
            BOLTZ2SCORE_REFINE_RECYCLING_STEPS
            if structure_refine
            else BOLTZ2SCORE_DEFAULT_RECYCLING_STEPS
        )
        default_sampling_steps = (
            BOLTZ2SCORE_REFINE_SAMPLING_STEPS
            if structure_refine
            else BOLTZ2SCORE_DEFAULT_SAMPLING_STEPS
        )
        default_diffusion_samples = (
            BOLTZ2SCORE_REFINE_DIFFUSION_SAMPLES
            if structure_refine
            else BOLTZ2SCORE_DEFAULT_DIFFUSION_SAMPLES
        )

        # 非 score 模式的扩散参数由 capabilities 的 MODE_CONFIGS 提供
        # （benchmark 验证配置）。score-only 默认 sampling_steps=1 一旦透传，
        # 会触发 Karras sigma 调度除零（sigma 表全 NaN → SVD error 3）；
        # 这些模式只在用户显式指定时才覆盖。
        defer_diffusion_defaults = requested_mode != 'score'

        def _resolve_diffusion_arg(key: str, default: Any) -> Any:
            if defer_diffusion_defaults and score_args.get(key) is None:
                return None
            return _positive_int_or_default(score_args.get(key), default)

        recycling_steps = _resolve_diffusion_arg('recycling_steps', default_recycling_steps)
        sampling_steps = _resolve_diffusion_arg('sampling_steps', default_sampling_steps)
        diffusion_samples = _resolve_diffusion_arg('diffusion_samples', default_diffusion_samples)
        max_parallel_samples = _positive_int_or_default(
            score_args.get('max_parallel_samples'),
            BOLTZ2SCORE_DEFAULT_MAX_PARALLEL_SAMPLES,
        )
        raw_seed = score_args.get('seed')
        seed = BOLTZ2SCORE_DEFAULT_SEED
        if isinstance(raw_seed, int):
            seed = max(0, raw_seed)
        elif isinstance(raw_seed, str):
            seed_text = raw_seed.strip()
            if seed_text:
                try:
                    seed = max(0, int(seed_text))
                except ValueError:
                    logger.warning(
                        "Task %s: ignoring invalid Boltz2Score seed %r, using default seed=%d",
                        task_id,
                        raw_seed,
                        BOLTZ2SCORE_DEFAULT_SEED,
                    )

        boltz2score_entry = [
            "python",
            "/workspace/vbio/capabilities/boltz2score/boltz2score.py",
            "--output_dir", output_dir,
            "--work_dir", work_dir,
            "--accelerator", "gpu",
            "--devices", "1",
            "--num_workers", "0",
            "--mode", requested_mode,
        ]
        # 扩散参数为 None（未显式指定）时不传，让 capabilities 落到各模式
        # 验证配置，而不是被 CLI 的 score-only 默认覆盖。
        if recycling_steps is not None:
            boltz2score_entry.extend(["--recycling_steps", str(recycling_steps)])
        if sampling_steps is not None:
            boltz2score_entry.extend(["--sampling_steps", str(sampling_steps)])
        if diffusion_samples is not None:
            boltz2score_entry.extend(["--diffusion_samples", str(diffusion_samples)])
        boltz2score_entry.extend([
            "--max_parallel_samples", str(max_parallel_samples),
        ])
        if structure_refine:
            boltz2score_entry.append("--structure_refine")
        if use_msa_server:
            boltz2score_entry.extend(["--use_msa_server", "--msa_server_url", msa_server_url])
        if using_separate_inputs:
            boltz2score_entry.extend(["--protein_file", protein_file_path])
            if requested_mode == 'dock':
                ligand_smiles_arg = str(score_args.get('ligand_smiles') or '').strip()
                boltz2score_entry.extend(["--ligand_smiles", ligand_smiles_arg])
                if 'center_x' in score_args:
                    boltz2score_entry.extend([
                        "--center_x", str(float(score_args['center_x'])),
                        "--center_y", str(float(score_args['center_y'])),
                        "--center_z", str(float(score_args['center_z'])),
                    ])
                if 'size_x' in score_args:
                    boltz2score_entry.extend([
                        "--size_x", str(float(score_args['size_x'])),
                        "--size_y", str(float(score_args['size_y'])),
                        "--size_z", str(float(score_args['size_z'])),
                    ])
                if score_args.get('pocket_residues'):
                    boltz2score_entry.extend(["--pocket_residues", str(score_args['pocket_residues'])])
                if score_args.get('pocket_ligand_content'):
                    pocket_ligand_filename = secure_filename(
                        score_args.get('pocket_ligand_filename') or 'pocket_ligand.pdb'
                    )
                    pocket_ligand_path = os.path.join(task_temp_dir, pocket_ligand_filename)
                    with open(pocket_ligand_path, 'w', encoding='utf-8') as f:
                        f.write(score_args['pocket_ligand_content'])
                    boltz2score_entry.extend(["--pocket_ligand", pocket_ligand_path])
                    extra_archive_files.append(pocket_ligand_path)
            else:
                boltz2score_entry.extend(["--ligand_file", ligand_file_path])
        else:
            boltz2score_entry.extend(["--input", input_file_path])
        boltz2score_entry.extend(["--seed", str(seed)])
        if compute_ipsae:
            boltz2score_entry.append("--compute_ipsae")
        if coerce_bool(score_args.get('compute_interactions'), True):
            boltz2score_entry.append("--compute_interactions")

        target_chain = score_args.get('target_chain') or (detected_target_chain if using_separate_inputs else None)
        ligand_chain = score_args.get('ligand_chain')
        if using_separate_inputs:
            target_chain = target_chain or "A"
            ligand_chain = ligand_chain or "L"
        if target_chain:
            boltz2score_entry.extend(["--target_chain", target_chain])
        if ligand_chain:
            boltz2score_entry.extend(["--ligand_chain", ligand_chain])
        if score_args.get('affinity_refine'):
            boltz2score_entry.append("--affinity_refine")
        if score_args.get('enable_affinity'):
            boltz2score_entry.append("--enable_affinity")
        ligand_smiles_map = score_args.get('ligand_smiles_map')
        if isinstance(ligand_smiles_map, dict) and ligand_smiles_map:
            boltz2score_entry.extend(["--ligand_smiles_map", json.dumps(ligand_smiles_map, ensure_ascii=False)])
            logger.info(
                "Task %s: applying ligand_smiles_map keys: %s",
                task_id,
                sorted(ligand_smiles_map.keys()),
            )

        tracker.update_status("running", "Executing Boltz2Score subprocess")
        logger.info(
            "Task %s: Boltz2Score settings: mode=%s, compute_ipsae=%s, structure_refine=%s, use_msa_server=%s, "
            "recycling_steps=%s, sampling_steps=%s, diffusion_samples=%s, max_parallel_samples=%s, seed=%s, msa_server_url=%s",
            task_id,
            requested_mode,
            compute_ipsae,
            structure_refine,
            use_msa_server,
            recycling_steps,
            sampling_steps,
            diffusion_samples,
            max_parallel_samples,
            seed,
            msa_server_url,
        )
        command, task_container_name = _build_gpu_docker_python_command(
            task_id=task_id,
            gpu_id=gpu_id,
            task_temp_dir=task_temp_dir,
            runtime_label="boltz2score",
            python_entry=boltz2score_entry,
        )
        remove_container(task_container_name)
        logger.info(
            "Task %s: Running Boltz2Score. Docker command: %s",
            task_id,
            " ".join(shlex.quote(part) for part in command),
        )
        raise_if_task_cancelled(redis_client, task_id)

        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(BASE_DIR),
            start_new_session=True,
        )

        tracker.register_process(process.pid)

        try:
            stdout, stderr = process.communicate(timeout=SUBPROCESS_TIMEOUT)
        except subprocess.TimeoutExpired as e:
            stdout, stderr = kill_process_group(process)
            remove_container(task_container_name)
            error_message = (
                f"Subprocess for Boltz2Score task {task_id} timed out after {SUBPROCESS_TIMEOUT} seconds.\n"
                f"Stderr (tail):\n{truncate_text(stderr, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}\n"
                f"Stdout (tail):\n{truncate_text(stdout, MAX_STDIO_TAIL_CHARS, prefer_tail=True)}"
            )
            logger.error(error_message)
            tracker.update_status("timeout", f"Process timeout after {SUBPROCESS_TIMEOUT}s")
            raise TimeoutError(error_message) from e

        if process.returncode != 0:
            error_message = format_subprocess_failure("Boltz2Score task", task_id, process.returncode, stderr, stdout)
            logger.error(error_message)
            tracker.update_status("failed", f"Process failed with exit code {process.returncode}")
            raise RuntimeError(error_message)

        tracker.update_status("processing_output", "Packaging Boltz2Score results")

        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
            logger.info(f"Task {task_id}: Released GPU {gpu_id} before result upload.")
            gpu_id = -1
        if gpu_acquired_at:
            _update_gpu_runtime_ewma(task_capability, time.time() - gpu_acquired_at)
            gpu_acquired_at = 0.0

        output_archive_path = os.path.join(task_temp_dir, task_storage().results.archive_name(task_id))
        with zipfile.ZipFile(output_archive_path, 'w', compression=zipfile.ZIP_DEFLATED) as zipf:
            for root, _, files in os.walk(output_dir):
                rel_root = os.path.relpath(root, output_dir)
                if rel_root == os.path.join("affinity", "work") or rel_root.startswith(
                    os.path.join("affinity", "work") + os.sep
                ):
                    continue
                for file in files:
                    if _should_skip_large_result_file(file):
                        continue
                    file_path = os.path.join(root, file)
                    arcname = os.path.relpath(file_path, output_dir)
                    zipf.write(file_path, arcname)

            archive_candidates = set(extra_archive_files)
            if input_file_path and os.path.exists(input_file_path):
                archive_candidates.add(input_file_path)

            for file_path in sorted(archive_candidates):
                if not os.path.exists(file_path):
                    continue
                if inputs_dir and os.path.commonpath([inputs_dir, file_path]) == inputs_dir:
                    arcname = os.path.relpath(file_path, task_temp_dir)
                else:
                    arcname = os.path.basename(file_path)
                zipf.write(file_path, arcname)

        self.update_state(state='PROGRESS', meta={'status': f'Uploading results for task {task_id}'})
        tracker.update_status("uploading", "Uploading results to central API")


        upload_response = upload_result_to_central_api(task_id, output_archive_path, os.path.basename(output_archive_path))

        final_meta = {
            'status': 'Complete',
            'gpu_id': reported_gpu_id,
            'upload_info': upload_response,
            'result_file': os.path.basename(output_archive_path)
        }
        self.update_state(state='SUCCESS', meta=final_meta)
        notify_task_terminal(score_args, task_id, "SUCCESS", "boltz2score job")
        tracker.update_status("completed", "Task completed successfully")
        logger.info(f"Task {task_id}: Boltz2Score completed and results uploaded successfully.")
        return final_meta

    except Ignore:
        # Cancellation checkpoints raise Ignore — it must propagate untouched,
        # else a cancelled task reads as FAILURE in /status.
        raise

    except Exception as e:
        logger.error(f"Task {task_id} failed: {e}", exc_info=True)
        if output_archive_path and os.path.exists(output_archive_path):
            quarantine_result_archive(task_id, output_archive_path)
        if tracker:
            tracker.update_status("failed", truncate_text(e, MAX_STATUS_DETAILS_CHARS))
        self.update_state(state='FAILURE', meta=build_failure_meta(e))
        notify_task_terminal(score_args, task_id, "FAILURE", "boltz2score job")
        raise e

    finally:
        terminate_task_containers_by_task_id(task_id)

        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
            logger.info(f"Task {task_id}: Released GPU {gpu_id}.")

        if task_temp_dir and os.path.exists(task_temp_dir):
            try:
                task_storage().scratch.release(Path(task_temp_dir))
                logger.info(f"Task {task_id}: Cleaned up temporary directory '{task_temp_dir}'.")
            except OSError as cleanup_exc:
                logger.warning(f"Task {task_id}: temp dir cleanup failed ({cleanup_exc}).")

        if tracker:
            tracker.stop_heartbeat()
            logger.info(f"Task {task_id}: Cleanup completed")


# Register sibling task modules so Celery workers (whose include list is this
# module only) know every task defined outside tasks.py.
from backend.worker.export_tasks_excel import export_tasks_excel_task  # noqa: E402,F401
from backend.worker import protenix2dock_task  # noqa: E402,F401
from backend.worker import affinity_train_task  # noqa: E402,F401
from backend.worker import lead_opt_halo_task  # noqa: E402,F401
