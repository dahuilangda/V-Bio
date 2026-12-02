"""CCD component template loader (components.cif ideal coordinates).

The aromatic-ring and covalent-bond guidance bands in core/constraints read
ideal interatomic distances from the PDB Chemical Component Dictionary.
Loaded once per residue type and cached.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

_CCD_CACHE: dict[str, dict[str, np.ndarray]] = {}
_CCD_DOCUMENT = None


def ccd_block(res_name: str):
    """The dictionary block of a component, or None when it has no entry."""
    global _CCD_DOCUMENT
    if _CCD_DOCUMENT is None:
        import gemmi

        path = Path(os.environ.get("PROTENIX_ROOT_DIR", "/cache") + "/common/components.cif")
        if not path.exists():
            path = Path("/data/protenix/common_cache/components.cif")
        _CCD_DOCUMENT = gemmi.cif.read(str(path)) if path.exists() else False
    return _CCD_DOCUMENT.find_block(res_name.upper()) if _CCD_DOCUMENT else None


def _ideal_coordinates(block) -> dict[str, np.ndarray]:
    """Reference atom positions of a component: the ideal conformer, else the
    experimental model coordinates."""
    coords: dict[str, np.ndarray] = {}
    table = block.find("_chem_comp_atom.",
                       ["atom_id", "pdbx_model_Cartn_x_ideal",
                        "pdbx_model_Cartn_y_ideal", "pdbx_model_Cartn_z_ideal",
                        "model_Cartn_x", "model_Cartn_y", "model_Cartn_z"])
    for row in table:
        name = str(row[0]).strip()
        try:
            coords[name] = np.array([float(row[1]), float(row[2]), float(row[3])])
        except (ValueError, IndexError):
            try:
                coords[name] = np.array([float(row[4]), float(row[5]), float(row[6])])
            except (ValueError, IndexError):
                continue
    return coords


def _load_ccd_template(res_name: str) -> dict[str, np.ndarray]:
    """Load ideal coordinates for a residue from the CCD components.cif."""
    if res_name not in _CCD_CACHE:
        block = ccd_block(res_name)
        _CCD_CACHE[res_name] = _ideal_coordinates(block) if block is not None else {}
    return _CCD_CACHE[res_name]


_BACKBONE = ("N", "CA", "C")


