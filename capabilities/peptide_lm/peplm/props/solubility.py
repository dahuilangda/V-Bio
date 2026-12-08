"""Peptide solubility oracle."""

from __future__ import annotations

import math

from peplm.props.charge import net_charge
from peplm.residues import HYDROPATHY

AROMATIC = set("FWY") | {"[PTR]"}


def solubility_score(tokens: list[str], cyclic: bool = False) -> float:
    if not tokens:
        return 0.0
    n = len(tokens)
    mean_kd = sum(HYDROPATHY.get(t, 0.0) for t in tokens) / n
    hydro = 1.0 - min(1.0, max(0.0, (mean_kd + 4.5) / 9.0))

    charge = abs(net_charge(tokens))
    charge_term = min(1.0, charge / max(1.0, 0.25 * n))

    arom = sum(1 for t in tokens if t in AROMATIC) / n
    arom_term = max(0.0, 1.0 - 3.0 * arom)

    length_term = 1.0 / (1.0 + math.exp((n - 45) / 10.0))

    score = (0.45 * hydro + 0.30 * charge_term + 0.15 * arom_term + 0.10 * length_term)
    return float(min(1.0, max(0.0, score)))
