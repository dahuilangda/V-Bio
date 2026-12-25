from __future__ import annotations

import pytest

from backend.runtime.backends.model_cache import EngineCache, HubCache


def test_cache_mounts_the_host_directory_into_the_container():
    assert EngineCache("/data/weights", "/workspace/weights").volume() == [
        "--volume", "/data/weights:/workspace/weights"]


def test_read_only_cache_appends_the_mount_mode():
    assert EngineCache("/data/weights", "/workspace/weights", read_only=True).volume() == [
        "--volume", "/data/weights:/workspace/weights:ro"]


@pytest.mark.parametrize("host_dir, container_dir", [
    ("weights", "/workspace/weights"),
    ("/data/weights", "workspace/weights"),
])
def test_cache_paths_must_be_absolute(host_dir, container_dir):
    with pytest.raises(ValueError):
        EngineCache(host_dir, container_dir)


def test_hub_cache_without_an_endpoint_runs_offline():
    cache = HubCache("/data/hf_cache", "/workspace/hf_cache")
    assert cache.environment() == [
        "--env", "HF_HOME=/workspace/hf_cache",
        "--env", "HF_HUB_OFFLINE=1",
        "--env", "TRANSFORMERS_OFFLINE=1",
    ]
    assert cache.volume() == ["--volume", "/data/hf_cache:/workspace/hf_cache"]


def test_hub_cache_with_an_endpoint_reaches_the_mirror():
    cache = HubCache("/data/hf_cache", "/workspace/hf_cache", endpoint="https://hf-mirror.com")
    assert cache.environment() == [
        "--env", "HF_HOME=/workspace/hf_cache",
        "--env", "HF_ENDPOINT=https://hf-mirror.com",
    ]
