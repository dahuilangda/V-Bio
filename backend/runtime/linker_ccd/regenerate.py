"""Regenerate the bicyclic-linker CCD resources (ZBR/SEZ/29N/BS3 .cif + linker_mols.pkl)."""

import pickle
import sys
from pathlib import Path

import numpy as np
from rdkit import Chem

from backend.runtime.custom_ccd_builder import build_ligand_ccd_mmcif

LINKERS = ("SEZ", "29N", "BS3")


def main(ccd_pkl: str) -> None:
    with open(ccd_pkl, "rb") as handle:
        ccd = pickle.load(handle)
    out_dir = Path(__file__).resolve().parent
    mols = {}
    for code in LINKERS:
        if code not in ccd:
            raise KeyError(f"CCD {code} not found in {ccd_pkl}")
        mol = ccd[code]
        (out_dir / f"{code}.cif").write_text(
            build_ligand_ccd_mmcif(code, mol, label=f"{code} bicyclic linker")
        )
        mol.atom_map = {atom.GetProp("name"): atom.GetIdx() for atom in mol.GetAtoms()}
        mol.ref_conf_id = 0
        mol.ref_mask = np.ones(mol.GetNumAtoms(), dtype=bool)
        mols[code] = mol
    Chem.SetDefaultPickleProperties(Chem.PropertyPickleOptions.AllProps)
    with (out_dir / "linker_mols.pkl").open("wb") as handle:
        pickle.dump(mols, handle)
    print(f"Regenerated {', '.join(LINKERS)} -> {out_dir}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/data/boltz_cache/ccd.pkl")
