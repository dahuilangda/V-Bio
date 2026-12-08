from __future__ import annotations

from pathlib import Path

from backend.worker import docker_cmd


def test_engine_extra_args_are_split_and_sanitised():
    assert docker_cmd.engine_extra_args("--runtime=nvidia --shm-size 8g") == ["--runtime=nvidia", "--shm-size", "8g"]
    assert docker_cmd.engine_extra_args("--env KEY=V --env broken") == ["--env", "KEY=V"]
    assert docker_cmd.engine_extra_args("") == []
    assert docker_cmd.engine_extra_args(None) == []


def test_docker_failure_carries_the_engine_traceback_from_the_full_log(tmp_path):
    log = tmp_path / "engine.log"
    log.write_text("loading model\nstep 1\nTraceback (most recent call last):\n  File \"engine.py\", line 7\n"
                   "RuntimeError: engine exploded\n")

    message = str(docker_cmd.docker_failure("Protenix", 1, "only the tail", log))

    assert message.startswith("Protenix Docker run failed with exit code 1. \nLast output:\nonly the tail")
    assert "Traceback:\nTraceback (most recent call last):" in message
    assert 'File "engine.py", line 7' in message and "RuntimeError: engine exploded" in message
    assert message.endswith(f"Full log: {log}")


def test_docker_failure_uses_the_last_traceback_in_the_log(tmp_path):
    log = tmp_path / "engine.log"
    log.write_text("Traceback (most recent call last):\nValueError: first\nTraceback (most recent call last):\n"
                   "ValueError: second\n")

    message = str(docker_cmd.docker_failure("Boltz2", 1, "", log))

    assert "ValueError: second" in message and "ValueError: first" not in message


def test_docker_failure_names_a_broken_host_gpu_stack():
    mismatch = "nvidia-container-cli: initialization error: nvml error: driver/library version mismatch: unknown"
    cdi = ("OCI runtime create failed: could not apply required modification to OCI specification: "
           "failed to inject CDI devices: unresolvable CDI devices runtime.nvidia.com/gpu=0: unknown")

    diagnosis = docker_cmd.readable_docker_failure_diagnosis(125, mismatch)
    assert "驱动与内核模块版本不一致" in diagnosis and "重启主机前无法启动新的 GPU 容器" in diagnosis
    assert "GPU 设备注入失败" in docker_cmd.readable_docker_failure_diagnosis(125, cdi)


def test_docker_failure_without_a_traceback_or_log_still_reports_exit_code_and_hint(tmp_path):
    missing = tmp_path / "absent.log"

    message = str(docker_cmd.docker_failure("AlphaFold3", 125, "docker: daemon error", missing, hint="\nHint: x"))

    assert "Traceback" not in message
    assert "exit code 125" in message and "docker 自身错误" in message
    assert message.index("Last output") < message.index("Hint: x") < message.index("Full log:")
