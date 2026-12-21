import argparse
import json
from pathlib import Path

from gemmi import cif
from rdkit import Chem

BACKBONE = Chem.MolFromSmarts("[NX3;+0;H1,H2;!$(NC=O)]-[CX4]-C(=O)[OH]")
POSSIBLE_BACKBONE = Chem.MolFromSmarts("[#7]~[#6]-C(=O)[OH,O-]")
OUTPUT = Path(__file__).resolve().parents[1] / "runtime" / "peptide_ccd.json"


def peptide_smiles(block: cif.Block) -> str | None:
    kind = cif.as_string(block.find_value("_chem_comp.type") or "").upper()
    if kind not in {"L-PEPTIDE LINKING", "D-PEPTIDE LINKING", "PEPTIDE LINKING"}:
        return None
    for row in block.find("_pdbx_chem_comp_descriptor.", ["type", "descriptor"]):
        if row.str(0) != "SMILES_CANONICAL":
            continue
        mol = Chem.MolFromSmiles(row.str(1))
        if mol is None or len(Chem.GetMolFrags(mol)) != 1:
            continue
        matches = mol.GetSubstructMatches(BACKBONE)
        if len(matches) != 1 or len(mol.GetSubstructMatches(POSSIBLE_BACKBONE)) != 1:
            continue
        alpha = mol.GetAtomWithIdx(matches[0][1])
        if kind != "PEPTIDE LINKING" and alpha.GetChiralTag() == Chem.ChiralType.CHI_UNSPECIFIED:
            continue
        return Chem.MolToSmiles(mol)
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("components", type=Path)
    args = parser.parse_args()
    entries = {block.name: smiles for block in cif.read_file(str(args.components))
               if (smiles := peptide_smiles(block))}
    OUTPUT.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n", encoding="utf-8")
