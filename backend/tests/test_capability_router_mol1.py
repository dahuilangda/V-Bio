"""mol1/molkdock 能力映射与后端拦截的回归测试。"""
from __future__ import annotations

import pytest

from backend.scheduling.capability_router import capability_from_prediction_backend


@pytest.mark.parametrize(
    ("backend", "expected"),
    [
        ("mol1", "mol1"),
        ("mol-1", "mol1"),
        ("mol1dock", "mol1"),
        ("mol-1-dock", "mol1"),
        ("protenix", "protenix"),
        ("protenix2dock", "protenix2dock"),
    ],
)
def test_capability_from_prediction_backend(backend, expected):
    assert capability_from_prediction_backend(backend) == expected


def test_unknown_prediction_backend_raises():
    import pytest

    with pytest.raises(ValueError, match="Unsupported prediction backend"):
        capability_from_prediction_backend("esm3")
