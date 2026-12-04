"""protenix2dock low_vram resolution: only an explicit request enables it."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.worker import protenix2dock_task as p2d  # noqa: E402


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        ("true", True),
        ("True", True),
        ("false", False),
        ("FALSE", False),
        ("0", False),
        ("1", True),
        ("on", True),
        ("off", False),
        ("maybe", None),
        ("", None),
        (object(), None),
    ],
)
def test_coerce_opt_bool(raw, expected):
    assert p2d._coerce_opt_bool(raw) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        (False, False),
        ("false", False),
        ("true", True),
    ],
)
def test_explicit_request_is_honoured(raw, expected):
    assert p2d._resolve_low_vram({"low_vram": raw}) is expected


@pytest.mark.parametrize(
    "score_args",
    [
        {},
        {"low_vram": None},
        {"low_vram": "maybe"},
        {"low_vram": ""},
        {"gpu_id": 0, "gpu_total_memory_mib": 81920},
        {"gpu_id": 0, "gpu_total_memory_mib": 24564},
    ],
)
def test_default_off_regardless_of_gpu(score_args):
    assert p2d._resolve_low_vram(score_args) is False


def test_gpu_pool_metadata_is_not_part_of_the_resolver():
    assert not hasattr(p2d, "get_gpu_total_memory_mib")
