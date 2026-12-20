from __future__ import annotations

import json
import math
import os
from functools import lru_cache
from pathlib import Path
from statistics import median, quantiles

from rdkit import Chem


_PEPTIDE = Chem.MolFromSmarts("[N]-[C;X4]-[C](=[O])-[N]")
_DEFAULT = Path.home() / ".local/share/vbio/solubility/chembl-37.json"


def peptide_balance(mol: Chem.Mol) -> dict | None:
    matches = mol.GetSubstructMatches(_PEPTIDE)
    carbonyls = {match[2] for match in matches}
    nitrogens = {match[4] for match in matches}
    if not carbonyls:
        return None
    masked = sum(mol.GetAtomWithIdx(i).GetTotalNumHs(includeNeighbors=True) == 0 for i in nitrogens)
    carbon = sum(atom.GetAtomicNum() == 6 for atom in mol.GetAtoms()) - len(carbonyls)
    polar = sum(atom.GetAtomicNum() in (7, 8) for atom in mol.GetAtoms()) - masked
    if carbon <= 0:
        return None
    return {
        "index": round(100 * polar / carbon, 6),
        "polar_fraction": round(polar / (polar + carbon), 9),
        "polar_atoms": polar,
        "other_carbons": carbon,
        "peptide_carbonyls": len(carbonyls),
        "non_donor_amide_n": masked,
    }


@lru_cache(maxsize=4)
def _load(path: Path, modified: int) -> tuple[dict, list]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["source"] != "ChEMBL 37":
        raise ValueError
    reference = []
    exact = {}
    for row in data["structures"]:
        observations = row["observations"]
        values = []
        for item in observations:
            if not (0 < item["um"] < math.inf and 6.5 <= item["ph"] <= 7.5 and item["assay"] and item["document"]):
                raise ValueError
            if item["ph"] == 7.4:
                values.append(item["um"])
        exact[row["smiles"]] = observations
        if values and 6 <= row["motifs"] <= 12 and 0 < row["index"] < math.inf:
            reference.append((row["index"], median(values), row["document"]))
    return exact, sorted(reference)


def solubility(mol: Chem.Mol, index: float, comparable: bool, allow_exact: bool) -> dict:
    path = Path(os.getenv("VBIO_SOLUBILITY_REFERENCE") or _DEFAULT)
    try:
        exact, reference = _load(path, path.stat().st_mtime_ns)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return {"status": "unavailable"}
    source = "ChEMBL 37"
    if allow_exact:
        copy = Chem.Mol(mol)
        for atom in copy.GetAtoms():
            atom.SetAtomMapNum(0)
        observations = exact.get(Chem.MolToSmiles(copy))
        if observations and all(s.specified == Chem.StereoSpecified.Specified for s in Chem.FindPotentialStereo(copy)):
            return {"status": "measured", "source": source, "observations": observations}
    if not comparable or len(reference) < 20 or not reference[0][0] <= index <= reference[-1][0]:
        return {"status": "out_of_scope"}
    distances = [round(abs(score - index), 6) for score, _, _ in reference]
    cutoff = sorted(distances)[19]
    group = [row for row, distance in zip(reference, distances) if distance <= cutoff]
    documents = len({row[2] for row in group})
    if documents < 2:
        return {"status": "insufficient_sources"}
    q1, q2, q3 = quantiles([row[1] for row in group], n=4, method="inclusive")
    return {
        "status": "reference", "source": source, "ph": 7.4,
        "n": len(group), "documents": documents, "index_range": [group[0][0], group[-1][0]],
        "q25_um": q1, "median_um": q2, "q75_um": q3,
    }
