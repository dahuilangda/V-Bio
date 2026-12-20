from __future__ import annotations

from itertools import accumulate

from rdkit import Chem
from rdkit.Chem import Crippen, rdMolDescriptors

from backend.runtime.cyclic_peptide import assemble_peptide
from backend.runtime.peptide_solubility import peptide_balance, solubility


LINKER_CORES = {
    "ZBR": "*Cc1cc(C*)cc(C*)c1",
    "SEZ": "*Cc1cc(C*)cc(C*)c1",
    "29N": "*CCC(=O)N1CN(C(=O)CC*)CN(C(=O)CC*)C1",
}


def _attach_linker(chain: Chem.Mol, sizes: list[int], anchors: list[int], linker: str) -> Chem.Mol:
    offsets = list(accumulate(sizes, initial=0))
    core = Chem.MolFromSmiles(LINKER_CORES[linker])
    arms = [atom for atom in core.GetAtoms() if atom.GetAtomicNum() == 0]
    product = Chem.RWMol(Chem.CombineMols(chain, core))
    start = chain.GetNumAtoms()
    for pos, arm in zip(anchors, arms, strict=True):
        sulfur, = (i for i in range(offsets[pos], offsets[pos + 1]) if chain.GetAtomWithIdx(i).GetAtomicNum() == 16)
        product.AddBond(sulfur, start + arm.GetNeighbors()[0].GetIdx(), Chem.BondType.SINGLE)
    for arm in reversed(arms):
        product.RemoveAtom(start + arm.GetIdx())
    return product.GetMol()


def peptide_composition(sequence: str, mode: str, linker: str, modifications: list,
                        custom: list, anchors: list[int], *, chirality: str = "l") -> dict | None:
    if not sequence or mode not in {"cyclic", "bicyclic"}:
        return None
    try:
        positions = {int(item["position"]) for item in modifications}
        if len(positions) != len(modifications) or any(pos < 1 or pos > len(sequence) for pos in positions):
            return None
        protein = {"sequence": sequence, "modifications": modifications}
        mol, sizes = assemble_peptide(protein, custom, cyclic=mode == "cyclic")
        if mode == "bicyclic":
            sites = sorted(set(anchors)) if anchors else [i for i, aa in enumerate(sequence) if aa == "C"]
            if len(sites) != 3 or any(i < 0 or i >= len(sequence) or sequence[i] != "C" or i + 1 in positions for i in sites):
                return None
            mol = _attach_linker(mol, sizes, sites, linker)
        Chem.SanitizeMol(mol)
        if len(Chem.GetMolFrags(mol)) != 1 or any(a.GetAtomicNum() == 0 for a in mol.GetAtoms()):
            return None
        tpsa = rdMolDescriptors.CalcTPSA(mol)
        mass = rdMolDescriptors.CalcExactMolWt(mol)
        balance = peptide_balance(mol)
        if not balance:
            return None
        comparable = mode == "cyclic" and 6 <= len(sequence) <= 12 and 6 <= balance["peptide_carbonyls"] <= 12
        evidence = solubility(mol, balance["index"], comparable, chirality == "l")
        return {"version": 1, "aromatic_rings": rdMolDescriptors.CalcNumAromaticRings(mol),
                "clogp": round(Crippen.MolLogP(mol), 8), "ring_count": rdMolDescriptors.CalcNumRings(mol),
                "heavy_atoms": mol.GetNumHeavyAtoms(), "balance": balance,
                "solubility": evidence, "tpsa": round(tpsa, 4), "exact_mass": round(mass, 6),
                "polar_density": round(100 * tpsa / mass, 6)}
    except (ValueError, KeyError, TypeError, RuntimeError):
        return None
