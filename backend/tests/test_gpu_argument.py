from __future__ import annotations

import subprocess

import pytest

from backend.runtime.backends import support


class _Listing:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_the_gpu_argument_follows_the_listed_devices(monkeypatch):
    monkeypatch.setattr(support.subprocess, "run", lambda *args, **kwargs: _Listing(
        0, "GPU 0: NVIDIA GeForce RTX 4090 (UUID: GPU-a)\nGPU 1: NVIDIA GeForce RTX 4090 (UUID: GPU-b)\n"))

    assert support.determine_docker_gpu_arg("1") == "device=1"
    with pytest.raises(RuntimeError, match="请求使用的 GPU 索引在当前机器上不可用: 2"):
        support.determine_docker_gpu_arg("2")


@pytest.mark.parametrize("failure, message", [
    (_Listing(255, stderr="Failed to initialize NVML: Unknown Error\n"),
     r"\(exit 255\): Failed to initialize NVML: Unknown Error"),
    (_Listing(0), "未列出任何 GPU"),
    (subprocess.TimeoutExpired("nvidia-smi", 5), "超时"),
    (FileNotFoundError("nvidia-smi"), "未找到 nvidia-smi"),
])
def test_a_gpu_listing_that_failed_says_why(monkeypatch, failure, message):
    def run(*args, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(support.subprocess, "run", run)
    with pytest.raises(RuntimeError, match=message):
        support.determine_docker_gpu_arg(None)
