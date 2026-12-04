"""配置按消费者分发：注入容器的环境只含后端进程读取的小节。

分界由代码推导——后端读取的键不能放在前端小节（容器拿不到），只有管理网关读取的键
必须放在前端小节（否则会随配置文件注入每一个容器）。
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = REPO_ROOT / "configs" / "vbio.example.toml"
LOADER = REPO_ROOT / "configs" / "load_vbio_config.py"

READ_RE = re.compile(
    r"""(?:
        os\.environ(?:\.get|\.setdefault|\.pop)?\(\s*
      | os\.environ\[\s*
      | getenv\(\s*
      | _env_(?:float|int|bool|str)\(\s*
      | _env\(\s*
    )["']([A-Z][A-Z0-9_]+)["']""",
    re.VERBOSE,
)
BACKEND_SOURCES = ("backend", "capabilities")
GATEWAY_SOURCES = ("frontend/server",)


def _loader():
    spec = importlib.util.spec_from_file_location("load_vbio_config", LOADER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_keys(sources: tuple[str, ...]) -> set[str]:
    keys: set[str] = set()
    for source in sources:
        for path in (REPO_ROOT / source).rglob("*.py"):
            if "tests" in path.relative_to(REPO_ROOT).parts or ".venv" in path.parts:
                continue
            keys.update(READ_RE.findall(path.read_text(encoding="utf-8", errors="ignore")))
    return keys


def _sections() -> dict[str, set[str]]:
    with open(EXAMPLE, "rb") as handle:
        return {name: set(entries) for name, entries in tomllib.load(handle).items()}


def _run_loader(config: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(LOADER), "--file", str(config), *arguments],
        capture_output=True, text=True, check=True,
    )


def test_the_container_env_carries_the_backend_sections_only(tmp_path):
    config = tmp_path / "vbio.toml"
    config.write_text(
        '[core]\nVBIO_API_TOKEN = "runtime-token"\n'
        '[database]\nVBIO_MONITOR_DATABASE_URL = "postgres://monitor"\n'
        '[management]\nVBIO_SESSION_SECRET = "session-secret"\nPGRST_JWT_SECRET = "signing-secret"\n'
        '[copilot]\nVBIO_COPILOT_API_KEY = "llm-key"\n'
        '[frontend]\nVITE_SUPER_ADMIN_USERNAMES = "admin"\n',
        encoding="utf-8",
    )
    env_file = tmp_path / "generated.env"
    _run_loader(config, "--env-file", str(env_file))
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines == ["VBIO_API_TOKEN=runtime-token", "VBIO_MONITOR_DATABASE_URL=postgres://monitor"]


def test_the_gateway_export_still_reads_every_section(tmp_path):
    config = tmp_path / "vbio.toml"
    config.write_text(
        '[core]\nVBIO_API_TOKEN = "runtime-token"\n[management]\nVBIO_SESSION_SECRET = "session-secret"\n',
        encoding="utf-8",
    )
    exported = _run_loader(config, "--export").stdout
    assert "export VBIO_API_TOKEN='runtime-token'" in exported
    assert "export VBIO_SESSION_SECRET='session-secret'" in exported


def test_a_key_the_backend_reads_is_never_in_a_gateway_section():
    frontend_sections = _loader().FRONTEND_SECTIONS
    placed = {key: name for name, keys in _sections().items() if name in frontend_sections for key in keys}
    misplaced = {f"{key} [{placed[key]}]" for key in _read_keys(BACKEND_SOURCES) & placed.keys()}
    assert not misplaced, (
        f"后端读取的键放在了只由网关载入的小节，容器拿不到：{sorted(misplaced)}"
    )


def test_a_key_only_the_gateway_reads_is_in_a_gateway_section():
    frontend_sections = _loader().FRONTEND_SECTIONS
    backend_keys = _read_keys(BACKEND_SOURCES)
    gateway_only = _read_keys(GATEWAY_SOURCES) - backend_keys
    placed = {key: name for name, keys in _sections().items() if name not in frontend_sections for key in keys}
    exposed = {f"{key} [{placed[key]}]" for key in gateway_only & placed.keys()}
    assert not exposed, (
        f"只有管理网关读取的键放在了后端小节，会注入每一个容器：{sorted(exposed)}"
    )


def test_the_gateway_sections_exist_in_the_template():
    assert _loader().FRONTEND_SECTIONS <= _sections().keys()
