"""Shared docker command skeleton for GPU task containers: naming/labels,
nvidia runtime, shm sizing, GPU pinning, repo mount, env basics. Engine
builders compose on top."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from backend.core import config

REPO_MOUNT_CONTAINER = "/workspace/vbio"

# 私有 runtime 镜像不会存在于任何公共 registry;docker run 遇到缺失镜像会先尝试
# pull(数秒到数分钟,registry 不可达时更久),期间 GPU 租约被空占,最终报出的
# exit 125 对用户不可读。预检把这类失败收敛为亚秒级、带构建指引的业务错误。
IMAGE_PRECHECK_TIMEOUT_SECONDS = 30


def docker_warn(message: str) -> None:
    import sys
    print(f"[WARN] {message}", file=sys.stderr)


def sanitize_docker_extra_args(raw_args: list, log=None) -> list:
    """Drop malformed -e/--env tokens to avoid breaking docker image resolution."""
    sanitized: list = []
    index = 0
    while index < len(raw_args):
        token = raw_args[index]
        if token in {"--env", "-e"}:
            if index + 1 >= len(raw_args):
                if log:
                    log(f"Ignore malformed docker arg {token} without value.")
                index += 1
                continue
            value = raw_args[index + 1]
            if "=" not in value:
                if log:
                    log(f"Ignore malformed docker env arg {token} {value} (expect KEY=VALUE).")
                index += 2
                continue
            sanitized.extend([token, value])
            index += 2
            continue
        sanitized.append(token)
        index += 1
    return sanitized


def collect_gpu_device_group_ids() -> list:
    """Host group ids owning NVIDIA/DRI device files, re-added inside containers."""
    candidate_nodes = [
        Path("/dev/nvidiactl"),
        Path("/dev/nvidia-uvm"),
        Path("/dev/nvidia-uvm-tools"),
    ]
    candidate_nodes.extend(sorted(Path("/dev").glob("nvidia[0-9]*")))
    if Path("/dev/dri").exists():
        candidate_nodes.extend(sorted(Path("/dev/dri").glob("renderD*")))

    group_ids: list = []
    for node in candidate_nodes:
        try:
            group_ids.append(node.stat().st_gid)
        except OSError:
            continue
    return list(dict.fromkeys(group_ids))


def docker_args_has_flag(args: list, flag: str) -> bool:
    """Check whether a Docker CLI flag is already present in extra args."""
    normalized = str(flag or "").strip()
    if not normalized:
        return False
    return any(tok == normalized or tok.startswith(f"{normalized}=") for tok in args)


def make_task_container_name(task_id: str, runtime_label: str = "runtime") -> str:
    token = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(task_id or "").strip()).strip(".-_").lower()
    if not token:
        token = "task"
    runtime_token = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(runtime_label or "runtime")).strip(".-_").lower()
    if not runtime_token:
        runtime_token = "runtime"
    return f"vbio-{runtime_token}-{token[:40]}"


def readable_docker_failure_diagnosis(return_code: int, tail_text: str) -> str:
    """把 docker run 失败的常见根因翻译成用户可读的诊断行(空串=未知)。"""
    tail = (tail_text or "").lower()
    checks = [
        ("no such image", "运行时镜像不存在(可能已被删除;请重建或导入镜像)"),
        ("pull access denied", "镜像不可拉取:私有镜像未构建/未导入,或 registry 凭据缺失"),
        ("unknown runtime", "docker daemon 缺少 nvidia runtime 配置(/etc/docker/daemon.json)"),
        ("driver/library version mismatch",
         "宿主机 NVIDIA 驱动与内核模块版本不一致:驱动更新后尚未重启,重启主机前无法启动新的 GPU 容器"),
        ("failed to inject cdi devices", "GPU 设备注入失败:宿主机 NVIDIA 驱动、CDI 规格或设备编号异常"),
        ("no space left on device", "磁盘空间不足:请清理 /data 下的 docker 镜像、结果与缓存"),
        ("cuda out of memory", "GPU 显存不足(CUDA OOM):可能与其他任务或池外进程争用"),
        ("conflict. the container name", "容器名冲突:同任务旧容器仍在,稍后重试或手动清理"),
        ("device requested from driver", "GPU 设备不可用:驱动与容器运行时配置异常"),
    ]
    for needle, message in checks:
        if needle in tail:
            return f"诊断: {message}"
    if return_code == 137:
        return "诊断: 容器被 SIGKILL(OOM 或被外部终止)"
    if return_code == 125:
        return "诊断: docker 自身错误(配置/参数/镜像问题,见 Last output)"
    return ""



def engine_extra_args(raw: str) -> list[str]:
    return sanitize_docker_extra_args(shlex.split(raw or ""))


def docker_failure(engine: str, return_code: int, tail_text: str, log_path, hint: str = "") -> RuntimeError:
    """A docker run failure that carries the engine's own traceback, not only the output tail."""
    traceback = ""
    try:
        lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        lines = []
    starts = [index for index, line in enumerate(lines) if "Traceback (most recent call last):" in line]
    if starts:
        traceback = "\nTraceback:\n" + "".join(lines[starts[-1]:]).strip()
    return RuntimeError(
        f"{engine} Docker run failed with exit code {return_code}. "
        f"{readable_docker_failure_diagnosis(return_code, tail_text)}\n"
        f"Last output:\n{tail_text}{traceback}{hint}\nFull log: {log_path}"
    )


def ensure_image(image: str, *, timeout_seconds: int = IMAGE_PRECHECK_TIMEOUT_SECONDS) -> None:
    """Fail fast when the runtime image is absent locally.

    Raises RuntimeError with an actionable message; never pulls (runtime images
    are built/loaded from this repository, not registries).
    """
    resolved = str(image or "").strip()
    if not resolved:
        raise RuntimeError("运行时镜像名未配置，无法启动 Docker 任务。")
    if not shutil.which("docker"):
        return  # 无 docker CLI 的环境交给实际执行路径报错
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", resolved, "--format", "{{.Id}}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=max(5, int(timeout_seconds)), check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"镜像存在性预检超时({timeout_seconds}s): docker daemon 无响应, "
            f"任务未启动容器。原始异常: {exc}"
        ) from exc
    if probe.returncode == 0:
        return
    raise RuntimeError(
        f"运行时镜像 `{resolved}` 不存在，任务未启动容器、未消耗 GPU 时间。"
        f"请在 GPU 主机构建或导入该镜像（参考 docs/deployment/model-services.md："
        f"docker build -f deploy/docker/<runtime>.Dockerfile -t {resolved} .，"
        f"或 docker load < 导出包）。原始报错：{(probe.stderr or '').strip()[:200]}"
    )


def assigned_gpu_id() -> int:
    raw = str(os.environ.get("VBIO_ASSIGNED_GPU_ID") or os.environ.get("CUDA_VISIBLE_DEVICES") or "").strip()
    tokens = [token for token in raw.split(",") if token.strip()]
    if len(tokens) != 1 or not tokens[0].isdigit():
        raise RuntimeError(f"a task container needs exactly one assigned GPU, got {raw!r}")
    return int(tokens[0])


def task_container_name(task_id: str, runtime_label: str, scope: str = "") -> str | None:
    """Name of a task's container; scope tells apart the containers one task runs in parallel."""
    if not str(task_id or "").strip():
        return None
    return make_task_container_name(f"{task_id}-{scope}" if scope else task_id, runtime_label)


def task_labels(task_id: str, runtime_label: str, scope: str = "") -> list[str]:
    """--name and task labels for a task container; empty when the task has no id."""
    name = task_container_name(task_id, runtime_label, scope)
    if name is None:
        return []
    return ["--name", name, "--label", f"boltz.task_id={task_id}", "--label", f"boltz.runtime={runtime_label}"]


def build_task_docker_skeleton(
    *,
    task_id: str,
    gpu_id: int,
    runtime_label: str,
    base_dir: Optional[str] = None,
    shm_size: str = "16g",
) -> tuple[list[str], str]:
    """Return (partial command, container_name) with common flags applied;
    the caller appends image, engine volumes/env, and argv."""
    container_name = task_container_name(task_id, runtime_label)
    command = ["docker", "run", "--rm", *task_labels(task_id, runtime_label), "--runtime", "nvidia"]
    if shm_size:
        command.extend(["--shm-size", shm_size])
    command.extend(["--gpus", f"device={int(gpu_id)}"])

    repo = base_dir or (getattr(config, "BASE_DIR", None) or "/data/V-Bio")
    command.extend([
        "--volume", f"{repo}:{REPO_MOUNT_CONTAINER}:ro",
        "--workdir", REPO_MOUNT_CONTAINER,
        "--env", f"VBIO_TASK_ID={task_id}",
    ])
    return command, container_name


def protenix_runtime_mounts(
    command: list[str], cache_overlay=None, source: tuple[str, str] | None = None
) -> list[str]:
    """Append the standard protenix runtime mounts/env (model, caches, shm).

    cache_overlay is a directory of files that replace their namesakes in the
    shared cache, such as the CCD files merged with the job's custom residues.
    Each file is mounted over the shared cache, which stays one read-only
    mount. source is a (host, container) pair that mounts the engine tree at
    its own container path and points PYTHONPATH there; the repository mount is
    used otherwise.
    """
    if not config.PROTENIX_MODEL_DIR:
        raise ValueError(
            "PROTENIX_MODEL_DIR is not configured; refusing to build a "
            "container with a literal 'None:/workspace/model:ro' volume")
    command.extend([
        "--volume", f"{config.PROTENIX_MODEL_DIR}:{config.PROTENIX_CONTAINER_MODEL_DIR}:ro",
        "--volume", f"{config.PROTENIX_COMMON_CACHE_DIR}:/cache/common:ro",
        # rw：protenix2dock 回写共享 MSA 缓存
        "--volume", f"{config.VBIO_MSA_CACHE_DIR}:/data/msa_cache",
        "--volume", "/dev/shm:/dev/shm",
        "--env", f"PYTHONPATH={source[1] if source else REPO_MOUNT_CONTAINER + '/vendor/protenix-source'}",
        "--env", "PROTENIX_ROOT_DIR=/cache",
    ])
    if cache_overlay is not None:
        for path in sorted(Path(cache_overlay).iterdir()):
            command.extend(["--volume", f"{path}:/cache/common/{path.name}:ro"])
    if source:
        command.extend(["--volume", f"{source[0]}:{source[1]}:ro"])
    # Writable whole-module cache: model construction takes ~80 s per task;
    # the pickled module loads in seconds.
    module_cache_dir = str(getattr(config, "PROTENIX_MODULE_CACHE_DIR", "") or "").strip()
    if module_cache_dir:
        container_dir = "/cache/module_cache"
        command.extend([
            "--volume", f"{module_cache_dir}:{container_dir}",
            "--env", f"PROTENIX_MODULE_CACHE_DIR={container_dir}",
        ])
    return command


def image_and_python(image: Optional[str] = None) -> tuple[str, str]:
    """Resolve (image, python_bin) with validation."""
    resolved = str(image or getattr(config, "PROTENIX_DOCKER_IMAGE", "") or "").strip()
    if not resolved:
        raise RuntimeError("PROTENIX_DOCKER_IMAGE 未配置，无法启动 Docker 任务。")
    ensure_image(resolved)
    python_bin = str(getattr(
        config, "PROTENIX_PYTHON_BIN",
        "/usr/local/micromamba/envs/protenix/bin/python",
    ))
    return resolved, python_bin
