"""PDB nomenclature of custom residues, for predictors that infer geometry from atom names."""
import json
from functools import lru_cache
from typing import Any, Dict, List, Tuple

from rdkit import Chem

ATOM_NAME_LIMIT = 4
BACKBONE = ("CA", "CB", "CG", "CD", "CE", "CZ", "CH", "CI")
GREEK = "BGDEZHIKLMN"

SIDE_CHAINS: Dict[str, Tuple[str, str]] = {
    "A": ("NC(C)", "N CA CB"),
    "R": ("NC(CCCNC(=N)N)", "N CA CB CG CD NE CZ NH1 NH2"),
    "N": ("NC(CC(N)=O)", "N CA CB CG ND2 OD1"),
    "D": ("NC(CC(=O)O)", "N CA CB CG OD1 OD2"),
    "C": ("NC(CS)", "N CA CB SG"),
    "Q": ("NC(CCC(N)=O)", "N CA CB CG CD NE2 OE1"),
    "E": ("NC(CCC(=O)O)", "N CA CB CG CD OE1 OE2"),
    "H": ("NC(Cc1cncn1)", "N CA CB CG CD2 NE2 CE1 ND1"),
    "I": ("NC(C(C)CC)", "N CA CB CG2 CG1 CD1"),
    "L": ("NC(CC(C)C)", "N CA CB CG CD1 CD2"),
    "K": ("NC(CCCCN)", "N CA CB CG CD CE NZ"),
    "M": ("NC(CCSC)", "N CA CB CG SD CE"),
    "F": ("NC(Cc1ccccc1)", "N CA CB CG CD1 CE1 CZ CE2 CD2"),
    "P": ("N1CCCC1", "N CD CG CB CA"),
    "S": ("NC(CO)", "N CA CB OG"),
    "T": ("NC(C(O)C)", "N CA CB OG1 CG2"),
    "W": ("NC(Cc1cnc2ccccc12)", "N CA CB CG CD1 NE1 CE2 CZ2 CH2 CZ3 CE3 CD2"),
    "Y": ("NC(Cc1ccc(O)cc1)", "N CA CB CG CD1 CE1 CZ OH CE2 CD2"),
    "V": ("NC(C(C)C)", "N CA CB CG2 CG1"),
}


@lru_cache(maxsize=None)
def _template(smiles: str) -> Chem.Mol:
    return Chem.MolFromSmarts(smiles)


def _anchored(mol: Chem.Mol, pattern: str, labels: str, anchors: Dict[str, int]) -> Dict[int, str]:
    template = _template(pattern)
    names = labels.split()
    for match in mol.GetSubstructMatches(template, uniquify=False):
        if all(match[names.index(name)] == index for name, index in anchors.items()):
            return {index: label for index, label in zip(match, names) if label not in anchors}
    return {}


def _outnumbered(atom: Chem.Atom, named: Dict[int, str]) -> bool:
    return any(
        sibling.GetAtomicNum() == atom.GetAtomicNum() and sibling.GetIdx() not in named
        for parent in atom.GetNeighbors() if parent.GetIdx() in named
        for sibling in parent.GetNeighbors())


def _branch_size(atom: Chem.Atom, parent: int) -> int:
    seen = {atom.GetIdx()}
    frontier = [atom]
    while frontier:
        frontier = [sibling for current in frontier for sibling in current.GetNeighbors()
                    if sibling.GetAtomicNum() > 1 and sibling.GetIdx() not in seen and sibling.GetIdx() != parent]
        seen.update(sibling.GetIdx() for sibling in frontier)
    return len(seen)


def _oxyacid(atom: Chem.Atom) -> bool:
    oxygens = sum(1 for neighbour in atom.GetNeighbors() if neighbour.GetAtomicNum() == 8)
    return atom.GetAtomicNum() == 15 or (atom.GetAtomicNum() == 16 and oxygens >= 2)


def _stem(atom: Chem.Atom, parent: Chem.Atom, parent_name: str, n_rooted: bool) -> str:
    element = atom.GetSymbol().upper()
    if _oxyacid(atom):
        return element
    if atom.GetAtomicNum() == 8 and _oxyacid(parent):
        return f"O{parent.GetSymbol().upper()}"
    depth = GREEK.index(parent_name[1]) + 2 if len(parent_name) > 1 and parent_name[1] in GREEK else 1
    if depth > len(GREEK):
        raise ValueError("Custom residue has a branch too long for PDB nomenclature.")
    return element + GREEK[depth - 1] + ("N" if n_rooted else "")


def _numbered(stem: str, number: int) -> str:
    return f"{stem[0]}{number}{stem[1:]}" if stem[0] == "O" and stem[1:] in ("P", "S") else f"{stem}{number}"


def pdb_atom_names(mol: Chem.Mol, topology: Dict[str, Any], base_residue: str, *, amidated: bool = False) -> Dict[int, str]:
    """PDB names of the heavy atoms of a residue: backbone, parent side chain, then Greek letters."""
    path = [int(index) for index in topology["path"]]
    names = {path[0]: "N", int(topology["c_idx"]): "C", int(topology["o_idx"]): "O",
             int(topology["oxt_idx"]): "NXT" if amidated else "OXT"}
    names.update(zip(path[1:-1], BACKBONE))
    heavy = {atom.GetIdx(): atom for atom in mol.GetAtoms() if atom.GetAtomicNum() > 1}
    side_chain = SIDE_CHAINS.get(base_residue)
    inherited = _anchored(mol, *side_chain, {"N": path[0], "CA": path[1]}) if side_chain else {}
    kept = dict(names)
    for index, name in inherited.items():
        if not _outnumbered(heavy[index], inherited | names):
            kept[index] = name

    order = list(kept)
    before: Dict[int, int] = {}
    for index in order:
        for neighbour in heavy[index].GetNeighbors():
            if neighbour.GetIdx() in heavy and neighbour.GetIdx() not in kept and neighbour.GetIdx() not in before:
                before[neighbour.GetIdx()] = index
                order.append(neighbour.GetIdx())

    rooted = {path[0]}
    stems: Dict[int, str] = {}
    for index in order:
        if index in kept:
            continue
        parent = before[index]
        if parent in rooted:
            rooted.add(index)
        stems[index] = _stem(heavy[index], heavy[parent], stems.get(parent) or kept[parent], parent in rooted)

    siblings: Dict[Tuple[int, str], List[int]] = {}
    for index, stem in stems.items():
        siblings.setdefault((before[index], stem), []).append(index)
    taken = set(kept.values())
    for (parent, stem), members in siblings.items():
        members.sort(key=lambda index: (-_branch_size(heavy[index], parent), index))
        for number, index in enumerate(members, start=1):
            name = stem if len(members) == 1 else _numbered(stem, number)
            while name in taken:
                number += 1
                name = _numbered(stem, number)
            kept[index] = name
            taken.add(name)

    if len(set(kept.values())) != len(kept) or any(len(name) > ATOM_NAME_LIMIT for name in kept.values()):
        raise ValueError("Custom residue atoms could not be given unique PDB names of at most 4 characters.")
    return kept


def adopt_pdb_atom_names(mol: Chem.Mol) -> Chem.Mol:
    """Rename the heavy atoms of a built residue in place to its PDB names."""
    names = pdb_atom_names(
        mol, json.loads(mol.GetProp("residue_topology")), mol.GetProp("base_residue"), amidated=mol.GetBoolProp("amidated"))
    for atom in mol.GetAtoms():
        if atom.GetIdx() in names:
            atom.SetProp("platform_name", atom.GetProp("name"))
            atom.SetProp("pdb_name", names[atom.GetIdx()])
            for key in ("name", "atom_name", "alt_name"):
                atom.SetProp(key, names[atom.GetIdx()])
    mol.atom_map = {atom.GetProp("name"): atom.GetIdx() for atom in mol.GetAtoms() if atom.GetAtomicNum() > 1}
    return mol


def atom_name_map(mol: Chem.Mol) -> Dict[str, str]:
    """The PDB names of a residue's atoms, keyed by the names the platform gave them."""
    return {atom.GetProp("platform_name"): atom.GetProp("pdb_name") for atom in mol.GetAtoms() if atom.HasProp("pdb_name")}
