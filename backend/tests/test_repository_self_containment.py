"""部署只依赖仓库内的代码：挂载来自仓库或配置的目录，运行环境来自镜像。"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_DIR = REPO_ROOT / "deploy" / "docker"
GUARD = Path(__file__).resolve()
SOCKET_MOUNT = "/var/run/docker.sock"
OUTSIDE_ENVIRONMENT = re.compile(
    r"/data/Boltz2Score|/data/miniforge|/home/[A-Za-z0-9_.-]+/|[A-Za-z0-9_./-]*\.venv/bin/python")
SOURCE_SUFFIXES = (".py", ".sh", ".yml", ".yaml", ".toml", ".example", ".env")
EXCLUDED_PARTS = {"vendor", "node_modules", "venv", "supabase-lite"}


def _tracked_sources() -> list[Path]:
    listing = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"], capture_output=True, text=True, check=True)
    tracked = []
    for name in listing.stdout.splitlines():
        path = REPO_ROOT / name
        if path.suffix not in SOURCE_SUFFIXES and not path.name.endswith(".Dockerfile"):
            continue
        if path == GUARD or EXCLUDED_PARTS.intersection(path.relative_to(REPO_ROOT).parts):
            continue
        if path.is_file():
            tracked.append(path)
    return tracked


def _bind_mounts():
    for compose in sorted(DEPLOY_DIR.glob("*.compose.yml")):
        document = yaml.safe_load(compose.read_text()) or {}
        named = set(document.get("volumes") or {})
        for service, definition in (document.get("services") or {}).items():
            for entry in (definition or {}).get("volumes") or []:
                source = str(entry).split(":", 1)[0]
                yield compose, service, source, source in named


def _inside_repository(compose: Path, source: str) -> bool:
    resolved = (compose.parent / source).resolve()
    return resolved == REPO_ROOT or REPO_ROOT in resolved.parents


def test_every_bind_mount_is_a_configured_directory_or_the_docker_socket():
    offenders = [
        f"{compose.name} {service}: {source}"
        for compose, service, source, named in _bind_mounts()
        if not (named or source == SOCKET_MOUNT or source.startswith("${")
                or _inside_repository(compose, source))
    ]
    assert not offenders, f"挂载写死了宿主机路径：{offenders}"


def test_no_source_points_at_an_interpreter_or_environment_outside_the_repository():
    offenders = []
    for path in _tracked_sources():
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
            if OUTSIDE_ENVIRONMENT.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}")
    assert not offenders, f"源码依赖仓库外的运行环境：{offenders}"
