"""Residue reference geometry from the chemical component dictionary."""

from __future__ import annotations

import numpy as np

from core.ccd import ideal_coordinates


def load_ccd_template(res_name: str) -> dict[str, np.ndarray]:
    """Ideal atom positions of a residue; empty when the component has no entry."""
    return ideal_coordinates(res_name)
