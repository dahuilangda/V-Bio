from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.runtime import msa_pipeline  # noqa: E402
from backend.runtime.msa_pipeline import MsaPolicy, OFF, get_sequence_hash  # noqa: E402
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


@pytest.mark.parametrize("args, policy", [
    ({}, MsaPolicy("auto")),
    ({"msa_mode": " Uniref "}, MsaPolicy("uniref")),
    ({"msa_mode": "everything"}, MsaPolicy("auto")),
    ({"use_msa_server": False, "msa_mode": "env"}, MsaPolicy(OFF)),
    ({"use_msa_server": False}, MsaPolicy(OFF)),
    ({"use_msa_server": "False"}, MsaPolicy(OFF)),
    ({"use_msa_server": 0, "msa_mode": "uniref"}, MsaPolicy(OFF)),
    ({"use_msa_server": True, "msa_mode": "env"}, MsaPolicy("env")),
])
def test_the_policy_is_read_from_the_task_arguments(args, policy):
    assert MsaPolicy.from_args(args) == policy


def test_a_disabled_policy_round_trips_as_disabled_task_arguments():
    assert MsaPolicy(OFF).as_args() == {"use_msa_server": False, "msa_mode": "off"}
    assert MsaPolicy("uniref").as_args() == {"use_msa_server": True, "msa_mode": "uniref"}


SHORT, LONG = "ACDEFGHIKLMNPQRSTVWY", "M" * 60


def test_the_search_tier_follows_the_policy_and_the_chain_length():
    assert MsaPolicy("auto").cache_path(SHORT).name.endswith(f"msa_{get_sequence_hash(SHORT)}_uniref.a3m")
    assert MsaPolicy("auto").cache_path(LONG).name.endswith(f"msa_{get_sequence_hash(LONG)}.a3m")
    assert MsaPolicy("uniref").cache_path(LONG).name.endswith(f"msa_{get_sequence_hash(LONG)}_uniref.a3m")
    assert MsaPolicy("env").cache_path(SHORT).name.endswith(f"msa_{get_sequence_hash(SHORT)}.a3m")


def test_the_cache_helper_accepts_a_policy_or_a_mode():
    assert msa_pipeline.msa_cache_path(LONG, MsaPolicy("uniref")) == msa_pipeline.msa_cache_path(LONG, "uniref")


def test_a_task_without_the_server_runs_its_chains_as_single_sequences(monkeypatch, tmp_path):
    requested = []

    def _request(sequence, **kwargs):
        requested.append(kwargs)
        return {"a3m_content": f">query\n{sequence}\n"}

    monkeypatch.setattr(msa_pipeline, "request_msa_from_server", _request)
    monkeypatch.setattr(msa_pipeline, "MSA_CACHE_CONFIG", {"cache_dir": str(tmp_path / "cache"), "enable_cache": True})
    monkeypatch.setattr(msa_pipeline, "MSA_SERVER_URL", "http://msa")
    external = "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: " + LONG + "\n"
    provided = external.replace("sequence: " + LONG, "sequence: " + LONG + "\n      msa: given.a3m")

    def work(name):
        directory = tmp_path / name
        directory.mkdir()
        return str(directory)

    off = msa_pipeline.build_alignments(external, work("off"), MsaPolicy(OFF))

    assert requested == []
    assert off.fetched is False
    assert off.paths["A"].read_text() == f">A\n{LONG}\n"

    directory = Path(work("provided"))
    (directory / "given.a3m").write_text(">A\n" + "M" * 10 + "\n")
    kept = msa_pipeline.build_alignments(provided, str(directory), MsaPolicy(OFF))
    assert kept.paths["A"] == directory / "given.a3m"
    assert requested == []

    msa_pipeline.build_alignments(external, work("uniref"), MsaPolicy("uniref"))
    assert [call["msa_mode"] for call in requested] == ["uniref"]
