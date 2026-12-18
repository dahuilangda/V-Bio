from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "capabilities" / "peptide_lm"))


def test_dpeptide_scoring_imports_the_boltz2score_package_of_the_repository():
    from peplm.dpeptide import scoring

    root = scoring._boltz_root()
    assert root == REPO_ROOT / "capabilities" / "boltz2score"
    assert (root / "core" / "inference.py").is_file()
