"""HALO: Human-in-the-loop Active Lead Optimization."""

__version__ = "0.1.0"

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from halo import safe_compat  # noqa: E402,F401  (applies on import)
