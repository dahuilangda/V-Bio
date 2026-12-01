from __future__ import annotations

import sys
from pathlib import Path

import pytest

from backend.core import config

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "capabilities" / "peptide_lm"))


def test_boltz2score_environment_is_resolved_from_the_configured_venv(monkeypatch, tmp_path):
    from peplm.paths import boltz2score_python, boltz2score_site_packages

    venv = tmp_path / "boltz2score"
    (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    monkeypatch.setattr(config, "BOLTZ2SCORE_VENV_DIR", str(venv))

    assert boltz2score_python() == venv / "bin" / "python"
    assert boltz2score_site_packages() == venv / "lib" / "python3.12" / "site-packages"

    (venv / "lib" / "python3.13").mkdir()
    with pytest.raises(RuntimeError, match="恰好包含一个"):
        boltz2score_site_packages()


def test_boltz2score_environment_lives_outside_the_repository():
    from backend.core.config import BASE_DIR
    from peplm.paths import boltz2score_python

    assert BASE_DIR not in boltz2score_python().parents


def test_dpeptide_scoring_reads_the_configured_environment(monkeypatch, tmp_path):
    from peplm.dpeptide import scoring

    venv = tmp_path / "boltz2score"
    (venv / "lib" / "python3.12" / "site-packages").mkdir(parents=True)
    monkeypatch.setattr(config, "BOLTZ2SCORE_VENV_DIR", str(venv))

    assert scoring._boltz_root() == venv / "lib" / "python3.12" / "site-packages"
