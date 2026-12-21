from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from rdkit import Chem

from backend.core.errors import UserInputError
from backend.runtime.custom_ccd_builder import (
    find_residue_backbone_topology,
    residue_topology_from_backbone_override,
)

CCD_RESIDUE_SMILES = json.loads(Path(__file__).with_name("peptide_ccd.json").read_text(encoding="utf-8"))

STANDARD_RESIDUE_SMILES = {
    "A": "N[C@@H](C)C(=O)O",
    "R": "N[C@@H](CCCNC(=N)N)C(=O)O",
    "N": "N[C@@H](CC(N)=O)C(=O)O",
    "D": "N[C@@H](CC(=O)O)C(=O)O",
    "C": "N[C@@H](CS)C(=O)O",
    "Q": "N[C@@H](CCC(N)=O)C(=O)O",
    "E": "N[C@@H](CCC(=O)O)C(=O)O",
    "G": "NCC(=O)O",
    "H": "N[C@@H](Cc1c[nH]cn1)C(=O)O",
    "I": "N[C@@H]([C@@H](C)CC)C(=O)O",
    "L": "N[C@@H](CC(C)C)C(=O)O",
    "K": "N[C@@H](CCCCN)C(=O)O",
    "M": "N[C@@H](CCSC)C(=O)O",
    "F": "N[C@@H](Cc1ccccc1)C(=O)O",
    "P": "N1CCC[C@H]1C(=O)O",
    "S": "N[C@@H](CO)C(=O)O",
    "T": "N[C@@H]([C@H](O)C)C(=O)O",
    "W": "N[C@@H](Cc1c[nH]c2ccccc12)C(=O)O",
    "Y": "N[C@@H](Cc1ccc(O)cc1)C(=O)O",
    "V": "N[C@@H](C(C)C)C(=O)O",
}


def residue_definition(letter: str, ccd: str | None, custom_by_code: Mapping[str, dict]) -> tuple[str, dict | None]:
    if not ccd:
        if letter not in STANDARD_RESIDUE_SMILES:
            raise UserInputError(f"无法还原残基 {letter}，首尾环化需要整条链的完整分子。")
        return STANDARD_RESIDUE_SMILES[letter], None
    custom = custom_by_code.get(ccd)
    if custom:
        return str(custom["smiles"]), custom.get("backbone")
    from backend.runtime.peptide_design_backend import PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES

    preset = PEPTIDE_PRESET_CUSTOM_CCD_MOLECULES.get(ccd)
    if preset:
        return str(preset["smiles"]), None
    if ccd in CCD_RESIDUE_SMILES:
        return CCD_RESIDUE_SMILES[ccd], None
    raise UserInputError(
        f"无法还原 CCD 残基 {ccd}，首尾环化需要整条链的完整分子；请改用自定义残基 SMILES。")


def residue_amide_donor(ccd: str, definitions: Mapping[str, dict]) -> bool:
    smiles, backbone = residue_definition("", ccd, definitions)
    mol = Chem.MolFromSmiles(smiles)
    if mol is None or len(Chem.GetMolFrags(mol)) != 1:
        raise UserInputError(f"非天然残基 {ccd} 需要完整的单组分结构。")
    topology = (residue_topology_from_backbone_override(mol, backbone) if backbone
                else find_residue_backbone_topology(mol))
    nitrogen = mol.GetAtomWithIdx(topology["n_idx"])
    if nitrogen.GetTotalNumHs() < 1:
        raise UserInputError(f"非天然残基 {ccd} 的主链氮无法形成肽键。")
    return nitrogen.GetTotalNumHs() >= 2


def assemble_peptide(protein: Mapping[str, Any], custom_molecules: list[dict], *,
                     cyclic: bool) -> tuple[Chem.Mol, list[int]]:
    custom_by_code = {
        str(m["ccd"]).upper(): m for m in custom_molecules if m.get("kind", "residue") == "residue"}
    positions = {int(m["position"]): str(m["ccd"]).upper() for m in protein.get("modifications") or []}
    combo = Chem.RWMol()
    ends = []
    sizes = []
    sequence = "".join(str(protein.get("sequence") or "").split())
    for position, letter in enumerate(sequence, start=1):
        smiles, backbone = residue_definition(letter, positions.get(position), custom_by_code)
        mol = Chem.MolFromSmiles(smiles)
        if mol is None:
            raise UserInputError(f"无法解析残基 SMILES: {smiles}")
        topology = (
            residue_topology_from_backbone_override(mol, backbone) if backbone
            else find_residue_backbone_topology(mol))
        offset = combo.GetNumAtoms()
        combo.InsertMol(mol)
        ends.append(tuple(offset + topology[key] for key in ("n_idx", "c_idx", "oxt_idx")))
        sizes.append(mol.GetNumAtoms() - 1)
    links = ends if cyclic else ends[:-1]
    for previous, current in zip(links, ends[1:] + ends[:1]):
        combo.AddBond(previous[1], current[0], Chem.BondType.SINGLE)
    for end in sorted(links, key=lambda end: end[2], reverse=True):
        combo.RemoveAtom(end[2])
    if not cyclic and sizes:
        sizes[-1] += 1
    return combo.GetMol(), sizes


def build_cyclic_peptide(protein: Mapping[str, Any], custom_molecules: list[dict]) -> tuple[str, list[int]]:
    mol, sizes = assemble_peptide(protein, custom_molecules, cyclic=True)
    return Chem.MolToSmiles(mol, canonical=False), sizes
