"""Single source of truth for peptide-design physical/geometry constants."""
from __future__ import annotations

import os

AMINO_ACID_MAPPING = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C",
    "GLU": "E", "GLN": "Q", "GLY": "G", "HIS": "H", "ILE": "I",
    "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P",
    "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V",
}
ONE_TO_THREE_AMINO_ACID = {one: three for three, one in AMINO_ACID_MAPPING.items()}

PRODUCT_BOUND_MAX_DISTANCE_A = 12.0

REFINE_INTERPENETRATION_MIN_A = 2.3
REFINE_ABSOLUTE_PAIR_MIN_A = 2.2
REFINE_PACKING_BAND_A = 2.8

BACKBONE_CA_CA_MIN_A = 2.80
SEZ_RING_BOND_CUTOFF_A = 2.5

DPEPTIDE_PLDDT_GATE_DEFAULT = 55.0
DPEPTIDE_PLDDT_GATE_D_DEFAULT = 50.0


def plddt_gate_for_chirality(chirality: str) -> float:
    """Gate for a chirality ('l'/'d'), with operator overrides per side."""
    key = "DPEPTIDE_PLDDT_GATE_D" if str(chirality or "").strip().lower() == "d" else "DPEPTIDE_PLDDT_GATE"
    raw = os.environ.get(key, "").strip()
    try:
        return float(raw)
    except ValueError:
        pass
    try:
        raw_default = os.environ.get("DPEPTIDE_PLDDT_GATE", "").strip()
        return float(raw_default) if raw_default else (
            DPEPTIDE_PLDDT_GATE_D_DEFAULT
            if key.endswith("_D")
            else DPEPTIDE_PLDDT_GATE_DEFAULT
        )
    except ValueError:
        return DPEPTIDE_PLDDT_GATE_DEFAULT
