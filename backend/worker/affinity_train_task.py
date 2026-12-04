"""protenix2dock affinity-head training task.

Runs capabilities/protenix2dock/train_affinity.py inside the Protenix
runtime image. Sharded epochs via --resume_ckpt: each shard persists a
checkpoint the next resumes from. Route: POST /api/affinity_train.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import subprocess
import zipfile

from celery.exceptions import Ignore

from backend.core import config
from backend.core.celery_app import celery_app
from backend.runtime.docker_exec import remove_container
from backend.runtime.storage import task_storage
from backend.services.common_utils import TASK_COMPLETED_STATUS
from backend.worker.docker_cmd import (
    build_task_docker_skeleton,
    engine_extra_args,
    image_and_python,
    protenix_runtime_mounts,
)
from backend.worker.task_support import (
    MAX_STATUS_DETAILS_CHARS,
    SubprocessHardTimeout,
    TaskProgressTracker,
    acquire_gpu_with_non_peptide_wait_registration,
    build_failure_meta,
    discard_task_workspace,
    kill_process_group,
    raise_if_task_cancelled,
    stream_process_output,
    task_schedule_info,
    terminate_task_containers_by_task_id,
    truncate_text,
    upload_result_to_central_api,
)
from gpu_manager import get_redis_client, release_gpu

logger = logging.getLogger(__name__)

_TRAIN_SCRIPT = "/workspace/vbio/capabilities/protenix2dock/train_affinity.py"
_TRAIN_DATA_ROOT = config.AFFINITY_TRAINING_DATA_ROOT
_MSA_CACHE_DIR = "/data/msa_cache"

# [progress] epoch=0/4 sample=10/1000 step=11 loss=1.2345
_PROGRESS_RE = re.compile(
    r"\[progress\] epoch=(\d+)/(\d+) sample=(\d+)/(\d+) step=(\d+) loss=([\d.eE+-]+)"
)


@celery_app.task(bind=True, name="backend.worker.tasks.affinity_train_task", acks_late=False)
def affinity_train_task(self, train_args: dict):
    """acks_late=False on purpose: a training shard can run for days under a
    24h broker visibility timeout, and the redelivered copy would start a
    second run whose container name evicts the first. At-most-once delivery
    with --resume_ckpt is the only safe mode for this task."""
    task_id = self.request.id
    redis_client = get_redis_client()
    tracker = TaskProgressTracker(task_id, redis_client)
    tracker.start_heartbeat()
    gpu_id = -1
    task_temp_dir = None
    output_archive_path = ""
    uploaded = False
    keep_temp_dir = not bool(train_args.get("work_dir"))

    try:
        hard_timeout = int(train_args["timeout_seconds"])
        _capability, task_priority = task_schedule_info(self)
        tracker.update_status("waiting_gpu", "Waiting for GPU allocation")
        gpu_id = acquire_gpu_with_non_peptide_wait_registration(
            task_id=task_id, timeout=0, priority=task_priority,
            cancel_check=lambda: raise_if_task_cancelled(redis_client, task_id))
        tracker.update_status("running", f"Acquired GPU {gpu_id}. Starting affinity training.")
        raise_if_task_cancelled(redis_client, task_id)

        task_temp_dir = os.path.join(_TRAIN_DATA_ROOT, f"train_task_{task_id}")
        os.makedirs(task_temp_dir, exist_ok=True)
        work_dir = train_args.get("work_dir") or os.path.join(task_temp_dir, "work")
        os.makedirs(work_dir, exist_ok=True)

        # Inputs live on the HOST and are mounted into the training container;
        # this worker container may not share those mounts, so no existence
        # checks here — the training entry validates inside its container.
        index_csv = train_args.get("index_csv") or os.path.join(_TRAIN_DATA_ROOT, "curated_300k/train.csv")
        val_csv = train_args.get("val_csv") or os.path.join(_TRAIN_DATA_ROOT, "curated_300k/val.csv")

        entry: list[str] = [
            "--index_csv", index_csv,
            "--work_dir", work_dir,
            "--epochs", str(int(train_args["epochs"])),
            "--rel_weight", str(float(train_args["rel_weight"])),
            "--msa_prob", str(float(train_args["msa_prob"])),
            "--lr", str(float(train_args["lr"])),
            "--ckpt_every", str(int(train_args["ckpt_every"])),
            "--num_blocks", str(int(train_args["num_blocks"])),
            "--dropout", str(float(train_args["dropout"])),
            "--val_csv", val_csv,
            "--msa_cache_dir", _MSA_CACHE_DIR,
        ]
        for key in ("max_seq_len", "val_limit"):
            if train_args.get(key) is not None:
                entry.extend([f"--{key}", str(int(train_args[key]))])
        resume = train_args.get("resume_ckpt")
        if resume:
            entry.extend(["--resume_ckpt", str(resume)])

        command, container_name = build_task_docker_skeleton(
            task_id=task_id, gpu_id=gpu_id, runtime_label="affinity-train",
        )
        protenix_runtime_mounts(command)
        command.extend([
            "--volume", f"{_TRAIN_DATA_ROOT}:{_TRAIN_DATA_ROOT}",
            "--workdir", "/workspace/vbio/capabilities/protenix2dock",
            *engine_extra_args(str(getattr(config, "PROTENIX_DOCKER_EXTRA_ARGS", "") or "")),
        ])
        image, python_bin = image_and_python()
        command.append(image)
        command.append(python_bin)
        command.append(_TRAIN_SCRIPT)
        command.extend(entry)

        remove_container(container_name)
        logger.info("Task %s: affinity-train docker: %s", task_id,
                    " ".join(shlex.quote(p) for p in command))
        tracker.update_status("running", "Training in progress")
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            bufsize=1,
        )
        tracker.register_process(process.pid)

        # Stream stdout for progress heartbeats (training logs [progress] lines).
        last_progress = ""
        tail_lines: list[str] = []

        def _handle_output(line: str) -> None:
            nonlocal last_progress
            tail_lines.append(line)
            if len(tail_lines) > 200:
                tail_lines.pop(0)
            m = _PROGRESS_RE.search(line)
            if m:
                last_progress = (
                    f"epoch {m.group(1)}/{m.group(2)} sample {m.group(3)}/{m.group(4)} "
                    f"loss {m.group(6)}"
                )
                tracker.update_status("running", f"Training: {last_progress}")
            raise_if_task_cancelled(redis_client, task_id)

        def _poll() -> None:
            raise_if_task_cancelled(redis_client, task_id)

        try:
            stream_process_output(process, _handle_output, timeout_seconds=hard_timeout, on_poll=_poll)
        except SubprocessHardTimeout:
            kill_process_group(process)
            raise
        process.wait()
        rc = process.returncode

        if rc != 0:
            tail_text = "\n".join(tail_lines[-40:])
            raise RuntimeError(
                f"affinity training failed (exit {rc}). Tail:\n{tail_text}"
            )

        tracker.update_status("processing_output", "Packaging training artifacts")
        output_archive_path = os.path.join(task_temp_dir, task_storage().results.archive_name(task_id))
        with zipfile.ZipFile(output_archive_path, "w") as zipf:
            for fname in (
                "protenix_affinity_head.pt",
                "protenix_affinity_head_avg.pt",
            ):
                fpath = os.path.join(work_dir, fname)
                if os.path.exists(fpath):
                    zipf.write(fpath, fname)
            log_file = os.path.join(task_temp_dir, "train.log")
            with open(log_file, "w", encoding="utf-8") as fh:
                fh.write("\n".join(tail_lines))
            zipf.write(log_file, "train.log")

        tracker.update_status("uploading", "Uploading artifacts")
        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
            gpu_id = -1
        upload_response = upload_result_to_central_api(
            task_id, output_archive_path, os.path.basename(output_archive_path)
        )
        uploaded = True

        final_meta = {
            "status": TASK_COMPLETED_STATUS,
            "upload_info": upload_response,
            "result_file": os.path.basename(output_archive_path),
            "last_progress": last_progress,
            "checkpoint_dir": work_dir,
        }
        self.update_state(state="SUCCESS", meta=final_meta)
        tracker.update_status("completed", f"Training shard complete: {last_progress}")
        return final_meta

    except Ignore:
        raise
    except Exception as e:  # noqa: BLE001
        logger.error(f"Task {task_id} failed: {e}", exc_info=True)
        tracker.update_status("failed", truncate_text(e, MAX_STATUS_DETAILS_CHARS))
        self.update_state(state="FAILURE", meta=build_failure_meta(e))
        raise
    finally:
        tracker.stop_heartbeat()
        terminate_task_containers_by_task_id(task_id)
        if gpu_id != -1:
            release_gpu(gpu_id=gpu_id, task_id=task_id)
        if not keep_temp_dir:
            discard_task_workspace(task_id, task_temp_dir, output_archive_path, uploaded)
