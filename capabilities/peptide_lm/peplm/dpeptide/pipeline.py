"""Product flip for the D-peptide route."""

from __future__ import annotations

from pathlib import Path

import gemmi

from . import mirror as mirror_mod


def flip_product(mirror_space_structure: Path, out_path: Path) -> Path:
    """(D-target + L-peptide) -> mirror -> (L-target + D-peptide) product."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.suffix.lower() in {".cif", ".mmcif"}:
        doc = gemmi.cif.read(str(mirror_space_structure))
        x = doc.sole_block().find_values("_atom_site.Cartn_x")
        if not len(x):
            raise ValueError("Missing atom coordinates")
        for index, value in enumerate(x):
            x[index] = str(-float(value))
        doc.write_file(str(out_path))
        return out_path
    st = gemmi.read_structure(str(mirror_space_structure))
    st.setup_entities()
    mirror_mod.mirror_structure(st)
    st.setup_entities()
    st.write_pdb(str(out_path))
    return out_path
