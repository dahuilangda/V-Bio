from __future__ import annotations

import os
import random
import re
import subprocess
import time
from pathlib import Path
from typing import Any, List, Optional

from backend.runtime.storage import task_storage


def discover_cuda_devices() -> List[str]:
    try:
        smi_proc = subprocess.run(
            ["nvidia-smi", "-L"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("未找到 nvidia-smi，无法枚举 GPU。") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("nvidia-smi -L 超时，无法枚举 GPU。") from exc
    if smi_proc.returncode != 0:
        raise RuntimeError(
            f"nvidia-smi -L 失败 (exit {smi_proc.returncode}): "
            f"{(smi_proc.stderr or '').strip()[:200]}")
    return [
        line.split(":")[0].replace("GPU", "").strip()
        for line in smi_proc.stdout.splitlines()
        if line.strip().startswith("GPU")
    ]


def determine_docker_gpu_arg(visible_devices: Optional[str]) -> str:
    available = discover_cuda_devices()
    if not available:
        raise RuntimeError("nvidia-smi 未列出任何 GPU。")

    if not visible_devices:
        return "all"

    tokens = [token.strip() for token in visible_devices.split(',') if token.strip()]
    if not tokens:
        raise RuntimeError("检测到 CUDA_VISIBLE_DEVICES 已设置，但未包含有效设备索引。")

    numeric_tokens = [token for token in tokens if token.isdigit()]
    invalid = [token for token in numeric_tokens if token not in available]
    if invalid:
        raise RuntimeError(
            "请求使用的 GPU 索引在当前机器上不可用: "
            f"{', '.join(invalid)}。可用索引: {', '.join(available)}")

    return f"device={','.join(tokens)}"


def safe_runtime_token(raw: Any) -> str:
    token = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(raw or "").strip()).strip("._-")
    if token:
        return token[:72]
    return f"pxm_{int(time.time())}_{random.randint(1000, 9999)}"


def resolve_backend_results_root(backend: str, task_id: Optional[str],
                                 temp_dir: str) -> Path:
    backend_token = str(backend or "").strip().lower() or "unknown"
    runtime_token = safe_runtime_token(
        task_id or os.environ.get("VBIO_TASK_ID") or Path(temp_dir).name)
    return task_storage().results.task_dir(backend_token, runtime_token)


def resolve_backend_work_root(results_root: Path) -> Path:
    return task_storage().results.work_dir(results_root)


def normalize_gpu_ids(raw_gpu_ids) -> list[int]:
    if isinstance(raw_gpu_ids, int):
        return [raw_gpu_ids]
    if not isinstance(raw_gpu_ids, (list, tuple)):
        return []
    normalized: list[int] = []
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
