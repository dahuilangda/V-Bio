from __future__ import annotations

import re
from pathlib import Path

import yaml

DEPLOY_DIR = Path(__file__).resolve().parents[2] / "deploy" / "docker"
WORKER_ENTRYPOINTS = ("cpu-worker", "gpu-worker")
CCD_DICTIONARY = "/data/protenix/common_cache"
VARIABLE_DEFAULT = re.compile(r"\$\{[A-Z_][A-Z0-9_]*:-([^}]*)\}")
PROPOSAL_ONLY_CAPABILITIES = {"esm3"}


def _container_path(entry: str) -> str:
    return VARIABLE_DEFAULT.sub(lambda match: match.group(1), str(entry)).split(":")[1].rstrip("/") or "/"


def _covers(path: str, target: str) -> bool:
    return path == target or target.startswith(path + "/")


def _capabilities(definition: dict) -> set[str]:
    declared = str(((definition or {}).get("environment") or {}).get("GPU_WORKER_CAPABILITIES") or "")
    return {capability.strip() for capability in declared.split(",") if capability.strip()}


def _scoring_workers():
    for compose in sorted(DEPLOY_DIR.glob("*.compose.yml")):
        services = (yaml.safe_load(compose.read_text()) or {}).get("services") or {}
        for name, definition in services.items():
            command = str((definition or {}).get("command") or "")
            runs_worker = any(f"runtime_entrypoint {entry}" in command for entry in WORKER_ENTRYPOINTS)
            capabilities = _capabilities(definition)
            proposes_only = bool(capabilities) and capabilities <= PROPOSAL_ONLY_CAPABILITIES
            if runs_worker and not proposes_only:
                yield compose.name, name, [entry for entry in (definition or {}).get("volumes") or []]


def test_every_scoring_worker_mounts_the_directory_of_the_protenix_ccd_dictionary():
    offenders = [
        f"{compose}:{service}"
        for compose, service, volumes in _scoring_workers()
        if not any(_covers(_container_path(entry), CCD_DICTIONARY) for entry in volumes)
    ]
    assert not offenders, f"worker 未挂载 Protenix CCD 字典目录 {CCD_DICTIONARY}: {offenders}"


def test_the_container_path_is_read_after_variable_defaults_are_resolved():
    assert _container_path("${VBIO_HOST_ROOT:-/data/V-Bio}:${VBIO_HOST_ROOT:-/data/V-Bio}") == "/data/V-Bio"
    assert _container_path("/var/run/docker.sock:/var/run/docker.sock") == "/var/run/docker.sock"
    assert _container_path("${RESULTS_BASE_DIR:-/data/boltz_central_results}:/data/boltz_central_results:ro") == (
        "/data/boltz_central_results")
    assert _container_path("${PROTENIX_SOURCE_DIR_HOST:-/data/protenix}:/data/protenix") == "/data/protenix"
