from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.runtime import msa_pipeline  # noqa: E402
from backend.worker import protenix2dock_task as p2d  # noqa: E402

SERVER = ["--msa_server_url", "http://msa"]


@pytest.mark.parametrize("score_args, expected", [
    ({}, SERVER),
    ({"use_msa_server": True}, SERVER),
    ({"use_msa_server": False}, []),
    ({"use_msa_server": "false"}, []),
    ({"use_msa_server": 0}, []),
    ({"msa_mode": "none"}, []),
    ({"use_msa_server": True, "msa_mode": "none"}, []),
    ({"msa_mode": "uniref"}, SERVER + ["--msa_mode", "uniref"]),
    ({"msa_mode": "ENV"}, SERVER + ["--msa_mode", "env"]),
    ({"msa_mode": "auto"}, SERVER + ["--msa_mode", "auto"]),
    ({"msa_mode": "everything"}, SERVER),
])
def test_the_subtask_follows_the_msa_policy_it_is_given(monkeypatch, score_args, expected):
    monkeypatch.setattr(p2d.config, "MSA_SERVER_URL", "http://msa", raising=False)
    assert p2d._resolve_msa_arguments(score_args) == expected


def test_a_deployment_without_an_msa_server_passes_no_server_argument(monkeypatch):
    monkeypatch.setattr(p2d.config, "MSA_SERVER_URL", "", raising=False)
    assert p2d._resolve_msa_arguments({"msa_mode": "uniref"}) == ["--msa_mode", "uniref"]


def test_the_policy_is_read_from_the_task_arguments():
    assert msa_pipeline.msa_policy({}) == {"use_msa_server": True, "msa_mode": ""}
    assert msa_pipeline.msa_policy({"use_msa_server": False, "msa_mode": " None "}) == {
        "use_msa_server": False, "msa_mode": "none"}
    assert msa_pipeline.msa_policy({"use_msa_server": True, "msa_mode": "uniref"}) == {
        "use_msa_server": True, "msa_mode": "uniref"}
