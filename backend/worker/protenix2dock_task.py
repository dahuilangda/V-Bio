"""protenix2dock celery task: six-mode protein-ligand workflow on the Protenix engine, submitted through the V-Bio task system."""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any

from celery.exceptions import Ignore
from werkzeug.utils import secure_filename

from backend.core import config
from backend.core.celery_app import celery_app
from backend.runtime.docker_exec import remove_container
from backend.runtime.storage import task_storage
from backend.services.common_utils import TASK_COMPLETED_STATUS
from backend.worker.docker_cmd import (
    build_task_docker_skeleton,
    image_and_python,
    protenix_runtime_mounts,
    sanitize_docker_extra_args,
)
from backend.worker.task_support import (
    MAX_STATUS_DETAILS_CHARS,
    SUBPROCESS_TIMEOUT,
    TRANSIENT_ERRORS,
    SubprocessHardTimeout,
    TaskProgressTracker,
    acquire_gpu_for_task,
    build_failure_meta,
    discard_task_workspace,
    format_subprocess_failure,
    kill_process_group,
    notify_task_terminal,
    raise_if_task_cancelled,
    stream_process_output,
    terminate_task_containers_by_task_id,
    truncate_text,
    upload_result_to_central_api,
)
from gpu_manager import get_redis_client, release_gpu

logger = logging.getLogger(__name__)

P2D_SCRIPT = "/workspace/vbio/capabilities/protenix2dock/protenix2dock.py"
VALID_P2D_MODES = {"score", "pose", "refine", "interface", "dock", "peptide"}
POCKET_KEYS = frozenset({
    "center_x", "center_y", "center_z", "size_x", "size_y", "size_z",
    "pocket_residues", "pocket_ligand_content", "pocket_ligand_filename",
    "pocket_res", "pocket_upper",
})
_STAGE_RE = re.compile(r"INFO protenix2dock: (.+)")


def _coerce_opt_bool(value: Any) -> bool | None:
    """Tri-state bool: True/False from common encodings, None if absent/unparseable."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    token = str(value).strip().lower()
    if token in {"1", "true", "yes", "on"}:
        return True
    if token in {"0", "false", "no", "off"}:
        return False
    return None


def _resolve_low_vram(score_args: dict) -> bool:
    """low_vram: ONLY an explicit user request enables it (default off)."""
    requested = _coerce_opt_bool(score_args.get("low_vram"))
    return bool(requested)


def _resolve_msa_arguments(score_args: dict) -> list[str]:
    mode = str(score_args.get("msa_mode") or "").strip().lower()
    if _coerce_opt_bool(score_args.get("use_msa_server")) is False or mode == "none":
        return []
    server = str(getattr(config, "MSA_SERVER_URL", "") or "").strip()
    arguments = ["--msa_server_url", server] if server else []
    return arguments + (["--msa_mode", mode] if mode in ("uniref", "env", "auto") else [])


def _resolve_residue_arguments(score_args: dict, task_temp_dir: str) -> list[str]:
    codes = score_args.get("residue_codes") or {}
    if not codes:
        return []
    path = os.path.join(task_temp_dir, "residue_codes.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(codes, fh)
    return ["--residue_codes", path]


def _ccd_overlay(score_args: dict, work_dir: str) -> Path | None:
    from backend.runtime.run_single_prediction import merge_custom_ccd_with_existing_cache

    return merge_custom_ccd_with_existing_cache(
        Path(str(getattr(config, "PROTENIX_COMMON_CACHE_DIR", "") or "").strip()),
        Path(work_dir) / "common_overlay",
        score_args.get("custom_ccd_molecules") or [],
    )


def _validated_request(score_args: dict) -> tuple[str, int]:
    requested_mode = str(score_args.get("mode") or "dock").strip().lower()
    if requested_mode not in VALID_P2D_MODES:
        raise ValueError(f"Unsupported protenix2dock mode {requested_mode!r}")
    from backend.runtime.peptide_docking import DOCKING_MODES

    docking = score_args.get("peptide_docking_mode", "fixed")
    if docking not in DOCKING_MODES or (docking != "fixed" and requested_mode != "peptide"):
        raise ValueError("Invalid peptide docking mode")
    if score_args.get("peptide_pocket") and docking == "fixed":
        raise ValueError("Peptide pocket requires a receptor template")
    unsupported = sorted(POCKET_KEYS & score_args.keys())
    if unsupported:
        raise ValueError(
            "protenix2dock docking is blind (whole-surface search) and does not accept "
            f"pocket parameters: {', '.join(unsupported)}.")
    if requested_mode == "dock" and not str(score_args.get("ligand_smiles") or "").strip():
        raise ValueError("protenix2dock dock mode requires ligand_smiles.")
    if requested_mode not in ("dock", "score", "peptide") and not score_args.get("ligand_file_content"):
        raise ValueError(f"protenix2dock {requested_mode} mode requires ligand_file.")
    seed_raw = score_args.get("seed")
    return requested_mode, 42 if seed_raw is None else max(0, int(seed_raw))


def _build_protenix2dock_command(
    *,
    task_id: str,
    gpu_id: int,
    task_temp_dir: str,
    entry_args: list[str],
    cache_overlay: Path | None = None,
) -> tuple[list[str], str]:
    """Docker command for the protenix runtime (protenix2dock capability)."""
    command, container_name = build_task_docker_skeleton(
        task_id=task_id, gpu_id=gpu_id, runtime_label="protenix2dock",
    )
    command.extend(["--volume", f"{task_temp_dir}:{task_temp_dir}"])
    protenix_runtime_mounts(command, cache_overlay=cache_overlay)

    affinity_ckpt = str(getattr(config, "PROTENIX2DOCK_AFFINITY_CKPT", "") or "").strip()
    if affinity_ckpt:
        command.extend(["--volume", f"{affinity_ckpt}:{affinity_ckpt}:ro"])
        command.extend(["--env", f"PROTENIX_AFFINITY_CKPT={affinity_ckpt}"])

    command.extend(sanitize_docker_extra_args(shlex.split(
        str(getattr(config, "PROTENIX_DOCKER_EXTRA_ARGS", "") or "")
    )))
    image, python_bin = image_and_python()
    command.append(image)
    command.append(python_bin)
    command.append(P2D_SCRIPT)
    command.extend(entry_args)
    return command, container_name


def _write_dpeptide_contract(task_id: str, score_args: dict, output_dir: str, peptide_chain: str) -> None:
    """dpeptide design-loop contract: mirror the boltz2 dpeptide task layout"""
    contract_root = str(task_storage().scratch.task_dir(task_id, "dpeptide_task", unique=False))
    out_root = os.path.join(contract_root, "out")
    tag = str(score_args.get("staged_filename") or "d_space_staged").strip() or "staged"
    docking = score_args.get("peptide_docking_mode", "fixed")
    accepted = None
    best = {}
    if docking != "fixed":
        with open(os.path.join(output_dir, "protenix2dock_summary.json"), encoding="utf-8") as fh:
            report = json.load(fh)
        if report.get("docked_mode") != docking:
            raise RuntimeError(f"Missing docking result for {docking}")
        accepted = {(row["seed"], str(row["sample"])) for row in report["confidences"]}
        best = report.get("best_by_interface") or report.get("best") or {}
    structure_dir = os.path.join(out_root, docking, tag)
    os.makedirs(structure_dir, exist_ok=True)
    scored = []
    scored_meta = []
    for cif_path in glob.glob(
        os.path.join(output_dir, "**", "predictions", "*_sample_*.cif"),
        recursive=True,
    ):
        stem = os.path.basename(cif_path)[:-4]
        base, _, sample = stem.rpartition("_sample_")
        if accepted is not None and (Path(cif_path).parent.parent.name, sample) not in accepted:
            continue
        conf_meta = os.path.join(
            os.path.dirname(cif_path),
            f"{base}_summary_confidence_sample_{sample}.json",
        )
        if not base or not os.path.exists(conf_meta):
            continue
        try:
            with open(conf_meta, encoding="utf-8") as fh:
                payload = json.load(fh)
        except Exception:  # noqa: BLE001
            logger.warning(
                "dpeptide contract: skipping unparsable confidence "
                "file %s", conf_meta, exc_info=True)
            continue
        iptm = float(payload.get("iptm") or 0.0)
        model_path = os.path.join(structure_dir, f"{tag}_model_{sample}.cif")
        shutil.copyfile(cif_path, model_path)
        conf_json = os.path.join(
            structure_dir, f"confidence_{tag}_model_{sample}.json")
        with open(conf_json, "w", encoding="utf-8") as fh:
            json.dump({**payload, "iptm": iptm}, fh)
        ips_src = os.path.join(
            os.path.dirname(cif_path), f"{base}_ipsae_sample_{sample}.json")
        if os.path.exists(ips_src):
            try:
                shutil.copyfile(
                    ips_src,
                    os.path.join(structure_dir, f"ipsae_{tag}_model_{sample}.json"))
            except OSError:
                logger.warning(
                    "dpeptide contract: per-sample ipsae copy failed for %s",
                    ips_src, exc_info=True)
        scored.append((iptm, model_path))
        scored_meta.append((os.path.dirname(cif_path), model_path, base))
    if not scored:
        raise RuntimeError(
            f"protenix2dock peptide mode produced no samples under {output_dir}"
        )
    scored.sort(reverse=True)
    best_iptm, best_path = scored[0]
    sample_no = os.path.basename(best_path).rsplit("_model_", 1)[1][:-4]
    payload = {"iptm": best_iptm, "structure_dir": structure_dir,
               "best_cif": best_path, "docked_mode": docking,
               "engine": "protenix-v2",
               "blind_peptide": bool(score_args.get("blind_peptide"))}
    try:
        best_entry = next(
            (row for row in scored_meta if row[1] == best_path), None)
        if best_entry is not None:
            src_dir, src_base = best_entry[0], best_entry[2]
            ips_path = os.path.join(
                src_dir, f"{src_base}_ipsae_sample_{sample_no}.json")
            meta = None
            if os.path.exists(ips_path):
                with open(ips_path, encoding="utf-8") as fh:
                    meta = json.load(fh)
            if meta is None:
                with open(
                        os.path.join(src_dir, f"{src_base}_summary_confidence_sample_{sample_no}.json"),
                        encoding="utf-8",
                ) as fh:
                    summary = json.load(fh)
                meta = {
                    k: summary.get(k)
                    for k in ("ligand_ipsae_max", "ipsae_dom")
                } if summary.get("ligand_ipsae_max") is not None else None
            if meta:
                lig_plddt = meta.get("ligand_plddt_mean")
                if isinstance(lig_plddt, (int, float)):
                    payload["chain_mean_plddt"] = {peptide_chain: float(lig_plddt)}
                payload["ligand_ipsae_max"] = meta.get("ligand_ipsae_max")
                payload["ipsae_dom"] = meta.get("ipsae_dom")
    except Exception:  # noqa: BLE001
        logger.warning(
            "dpeptide contract: ipSAE metrics omitted (extraction "
            "failed) — the design loop ranks without them",
            exc_info=True)
    if docking != "fixed":
        payload["interface"] = best
        payload["peptide_chain"] = peptide_chain
        payload["samples"] = [os.path.basename(path) for _, path in scored]
    result_path = os.path.join(out_root, "confidence.json")
    with open(result_path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(result_path + ".tmp", result_path)
    logger.info("Task %s: dpeptide contract written (best iptm=%.3f).", task_id, best_iptm)


@celery_app.task(
    bind=True, name="backend.worker.tasks.protenix2dock_task",
    autoretry_for=TRANSIENT_ERRORS,
    retry_backoff=60,
    retry_backoff_max=900,
    retry_jitter=True,
    max_retries=2,
    acks_late=True,
    reject_on_worker_lost=True,
)
def protenix2dock_task(self, score_args: dict):
    started = time.monotonic()
    task_id = self.request.id
    redis_client = get_redis_client()
    tracker = TaskProgressTracker(task_id, redis_client)
    tracker.start_heartbeat()
    gpu_id = -1
    task_temp_dir = ""
    output_archive_path = ""
    uploaded = False

    try:
        requested_mode, seed = _validated_request(score_args)
        tracker.update_status("waiting_gpu", "Waiting for GPU allocation", payload={"progress": {"progress_percent": 5.0}})
        gpu_id = acquire_gpu_for_task(
            self, task_id=task_id,
            cancel_check=lambda: raise_if_task_cancelled(redis_client, task_id))
        reported_gpu = gpu_id
        tracker.update_status("running", f"Acquired GPU {gpu_id}. Starting protenix2dock.", payload={"progress": {"progress_percent": 10.0}})
        raise_if_task_cancelled(redis_client, task_id)

        task_temp_dir = str(task_storage().scratch.task_dir(task_id, "p2d_task", unique=False))
        output_dir = os.path.join(task_temp_dir, "output")
        work_dir = os.path.join(task_temp_dir, "work")
        os.makedirs(output_dir, exist_ok=True)
        os.makedirs(work_dir, exist_ok=True)

        entry: list[str] = [
            "--mode", requested_mode,
            "--output_dir", output_dir,
            "--work_dir", work_dir,
            "--msa_cache_dir", "/data/msa_cache",
            "--seed", str(seed),
        ]
        entry.extend(_resolve_msa_arguments(score_args))
        if _resolve_low_vram(score_args):
            entry.append("--low_vram")

        protein_content = score_args.get("protein_file_content")
        if protein_content:
            protein_file = os.path.join(
                task_temp_dir, secure_filename(score_args.get("protein_filename") or "protein.pdb"))
            with open(protein_file, "w", encoding="utf-8") as fh:
                fh.write(protein_content)
            entry.extend(["--protein_file", protein_file])
        ligand_content = score_args.get("ligand_file_content")
        if ligand_content:
            ligand_file = os.path.join(
                task_temp_dir, secure_filename(score_args.get("ligand_filename") or "ligand.sdf"))
            with open(ligand_file, "w", encoding="utf-8") as fh:
                fh.write(ligand_content)
            entry.extend(["--ligand_file", ligand_file])
        if requested_mode == "dock":
            entry.extend(["--ligand_smiles", str(score_args.get("ligand_smiles") or "").strip()])

        input_content = score_args.get("input_file_content")
        if input_content and not protein_content:
            combined_suffix = ".pdb" if requested_mode == "peptide" else ".cif"
            combined = os.path.join(task_temp_dir, secure_filename(
                score_args.get("input_filename") or f"input{combined_suffix}"))
            with open(combined, "w", encoding="utf-8") as fh:
                fh.write(input_content)
            entry.extend(["--input", combined])

        peptide_chain = str(score_args.get("peptide_chain") or "B").strip()
        if requested_mode == "peptide":
            entry.extend(["--peptide_chain", peptide_chain])
            docking = score_args.get("peptide_docking_mode", "fixed")
            if docking != "fixed":
                entry.append(f"--{docking}")
                if score_args.get("peptide_pocket"):
                    entry.extend(["--peptide_pocket", str(score_args["peptide_pocket"])])
            linker_chain = str(score_args.get("linker_chain") or "").strip()
            linker_ccd = str(score_args.get("linker_ccd") or "SEZ").strip().upper()
            bond_pairs = str(score_args.get("bond_pairs") or "").strip()
            if not linker_chain and bond_pairs and ";" in bond_pairs:
                refs = [r for r in bond_pairs.replace(";", ",").split(",") if ":" in r]
                for ref in refs:
                    letter = ref.split(":", 1)[0].strip()
                    if letter and letter != peptide_chain:
                        linker_chain = letter
                        break
            if linker_chain:
                if not bond_pairs:
                    raise ValueError("peptide mode linker requires bond_pairs.")
                entry.extend(["--linker_chain", linker_chain, "--linker_ccd", linker_ccd])
            if bond_pairs:
                entry.extend(["--bond_pairs", bond_pairs])
            if score_args.get("peptide_sequence"):
                entry.extend(["--peptide_sequence", str(score_args["peptide_sequence"])])
            if score_args.get("score_only"):
                entry.append("--score_only")
            if score_args.get("blind_peptide"):
                entry.append("--blind_peptide")
            entry.extend(_resolve_residue_arguments(score_args, task_temp_dir))

        target_chain = str(score_args.get("target_chain") or "").strip()
        if target_chain:
            entry.extend(["--target_chain", target_chain])

        for opt in ("sampling_steps", "diffusion_samples"):
            if score_args.get(opt) is not None:
                entry.extend([f"--{opt}", str(int(score_args[opt]))])

        interface_chains = str(score_args.get("interface_chains") or "").strip()
        if interface_chains:
            entry.extend(["--interface_chains", interface_chains])

        command, container_name = _build_protenix2dock_command(
            task_id=task_id, gpu_id=gpu_id, task_temp_dir=task_temp_dir, entry_args=entry,
            cache_overlay=_ccd_overlay(score_args, work_dir),
        )
        remove_container(container_name)
        logger.info("Task %s: protenix2dock docker: %s", task_id,
                    " ".join(shlex.quote(p) for p in command))
        raise_if_task_cancelled(redis_client, task_id)

        tracker.update_status("running", f"Running protenix2dock ({requested_mode})", payload={"progress": {"progress_percent": 30.0}})
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, start_new_session=True, bufsize=1,
        )
        tracker.register_process(process.pid)

        tail_lines: list[str] = []

        def _handle_output(line: str) -> None:
            tail_lines.append(line)
            if len(tail_lines) > 200:
                tail_lines.pop(0)
            m = _STAGE_RE.search(line)
            if m:
                tracker.update_status(
                    "running", m.group(1)[:200],
                    payload={"progress": {"progress_percent": 50.0}})
            raise_if_task_cancelled(redis_client, task_id)

        def _poll() -> None:
            raise_if_task_cancelled(redis_client, task_id)

        try:
            stream_process_output(
                process, _handle_output,
                timeout_seconds=SUBPROCESS_TIMEOUT, on_poll=_poll,
            )
        except SubprocessHardTimeout:
            kill_process_group(process)
            raise
        process.wait()
        output_tail = "\n".join(tail_lines)

        if process.returncode != 0:
            raise RuntimeError(
                format_subprocess_failure(
                    "protenix2dock task", task_id, process.returncode, "", output_tail
                )
            )

        tracker.update_status("processing_output", "Packaging protenix2dock results", payload={"progress": {"progress_percent": 85.0}})

        if score_args.get("dpeptide_contract"):
            _write_dpeptide_contract(task_id, score_args, output_dir, peptide_chain)

        output_archive_path = os.path.join(task_temp_dir, task_storage().results.archive_name(task_id))
        with zipfile.ZipFile(output_archive_path, "w") as zipf:
            for root, _dirs, files in os.walk(output_dir):
                for fname in sorted(files):
                    fpath = os.path.join(root, fname)
                    rel = os.path.relpath(fpath, output_dir)
                    zipf.write(fpath, f"protenix/output/{rel}")

        tracker.update_status("uploading", "Uploading results to central API", payload={"progress": {"progress_percent": 92.0}})
        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
            gpu_id = -1
        upload_response = upload_result_to_central_api(
            task_id, output_archive_path, os.path.basename(output_archive_path)
        )
        uploaded = True

        summary_path = os.path.join(output_dir, "protenix2dock_summary.json")
        summary: dict[str, Any] = {}
        if os.path.exists(summary_path):
            try:
                with open(summary_path, encoding="utf-8") as fh:
                    summary = json.load(fh)
            except Exception:  # noqa: BLE001
                summary = {}

        final_meta = {
            "status": TASK_COMPLETED_STATUS,
            "gpu_id": reported_gpu,
            "upload_info": upload_response,
            "result_file": os.path.basename(output_archive_path),
            "mode": requested_mode,
            "best": summary.get("best"),
            "best_by_interface": summary.get("best_by_interface"),
        }
        self.update_state(state="SUCCESS", meta=final_meta)
        tracker.update_status("completed", TASK_COMPLETED_STATUS, payload={"progress": {"progress_percent": 100.0}})
        notify_task_terminal(score_args, task_id, "SUCCESS", f"protenix2dock {requested_mode}", started=started)
        return final_meta

    except Ignore:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Task {task_id} failed: {e}", exc_info=True)
        tracker.update_status("failed", truncate_text(e, MAX_STATUS_DETAILS_CHARS))
        will_retry = isinstance(e, TRANSIENT_ERRORS) and self.request.retries < self.max_retries
        if not will_retry:
            notify_task_terminal(score_args, task_id, "FAILURE", "protenix2dock job", started=started, error=e)
        self.update_state(state="FAILURE", meta=build_failure_meta(e))
        raise
    finally:
        tracker.stop_heartbeat()
        terminate_task_containers_by_task_id(task_id)
        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
        discard_task_workspace(task_id, task_temp_dir, output_archive_path, uploaded)
