"""Structure parsing for protenix2dock."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import gemmi

_TO_STANDARD: dict[str, str] = {
    "CSO": "C", "CSD": "C", "CME": "C", "OCS": "C",
    "HYP": "P",
    "FME": "M",
}
_CCD_MODIFICATIONS: dict[str, str] = {
    "PCA": "Q",
    "CSX": "C",
    "SEP": "S", "TPO": "T",
    "AIB": "A",
    "NLE": "L",
    "NVA": "V",
    "ORN": "K",
    "CIT": "R",
    "HSE": "S",
    "HCY": "C",
    "MSE": "M",
    "SEC": "C",
    "MLY": "K",
    "DAL": "A",
    "BALA": "A",
    "PTR": "Y",
    "MANS": "S", "MANT": "T", "MANN": "N",
    "NAGS": "S", "NAGT": "T", "NAGN": "N",
    "GALS": "S", "GALT": "T",
    "FUCS": "S", "GLCS": "S", "XYLS": "S",
}
_DROP_RESIDUES = {"ACE", "NMA", "HOH", "DOD"}

THREE_TO_ONE = {
    "ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C",
    "GLN": "Q", "GLU": "E", "GLY": "G", "HIS": "H", "ILE": "I",
    "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P",
    "SER": "S", "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V",
}


@dataclass
class ProteinChainData:
    """One parsed protein chain, ordered for the Protenix input json."""

    chain_name: str
    sequence: str
    residues: list[dict] = field(default_factory=list)
    seqids: list[tuple[int, str]] = field(default_factory=list)

    @classmethod
    def from_sequence(cls, chain_name: str, sequence: str, codes: dict[str, dict[str, str]]) -> ProteinChainData:
        if set(codes) - {str(i) for i in range(1, len(sequence) + 1)}:
            raise ValueError(f"Residue code outside chain {chain_name}")
        residues = []
        for position, letter in enumerate(sequence, 1):
            entry = codes.get(str(position))
            if entry is None:
                if letter not in THREE_TO_ONE.values():
                    raise ValueError(f"Unknown residue {letter} at {chain_name}:{position}")
                residues.append({"ccd": None})
            else:
                code = str(entry["ccd"]).strip().upper()
                if not code or str(entry["base"]).strip().upper() != letter:
                    raise ValueError(f"Residue code conflicts with sequence at {chain_name}:{position}")
                residues.append({"ccd": code, "residue_name": code})
        return cls(chain_name, sequence, residues)

    @property
    def modifications(self) -> list[dict]:
        return [
            {"ptmPosition": i + 1, "ptmType": f"CCD_{res['residue_name']}"}
            for i, res in enumerate(self.residues)
            if res["ccd"] is not None
        ]


def is_polymer_residue(res: gemmi.Residue) -> bool:
    name = res.name.strip().upper()
    if name in _DROP_RESIDUES:
        return False
    if name in THREE_TO_ONE or name in _TO_STANDARD or name in _CCD_MODIFICATIONS:
        return True
    return (
        res.find_atom("N", "*") is not None
        and res.find_atom("CA", "*") is not None
        and res.find_atom("C", "*") is not None
    )


def polymer_chain(chain: gemmi.Chain, chain_id: str | None = None) -> gemmi.Chain:
    """A copy of chain holding its polymer residues, named chain_id when given."""
    kept = gemmi.Chain(chain_id or chain.name)
    for residue in chain:
        if is_polymer_residue(residue):
            kept.add_residue(residue)
    return kept


def parse_protein_chains(
    structure_path: Path,
    keep_chains: list[str] | None = None,
    residue_codes: dict[str, dict[str, dict[str, str]]] | None = None,
) -> list[ProteinChainData]:
    """Parse polymer chains from a structure file into Protenix-ready data."""
    structure = gemmi.read_structure(str(structure_path))
    structure.setup_entities()

    keep = {c.strip().upper() for c in (keep_chains or []) if c.strip()}
    chains: list[ProteinChainData] = []
    for chain in structure[0]:
        if keep and chain.name.strip().upper() not in keep:
            continue
        overrides = (residue_codes or {}).get(chain.name.strip().upper()) or {}
        residues: list[dict] = []
        seq: list[str] = []
        seqids: list[tuple[int, str]] = []
        for res in chain:
            name = res.name.strip().upper()
            if not is_polymer_residue(res):
                continue
            atoms = {}
            for atom in res:
                atom_name = atom.name.strip()
                if atom.element == gemmi.Element("H") or atom_name.startswith("H"):
                    continue
                atoms[atom_name] = (atom.pos.x, atom.pos.y, atom.pos.z)
            if not atoms:
                continue
            override = overrides.get(str(len(residues) + 1))
            if override:
                name = str(override["ccd"]).strip().upper()
                letter, ccd = str(override["base"]).strip().upper(), name
            elif name in THREE_TO_ONE:
                letter, ccd = THREE_TO_ONE[name], None
            elif name in _TO_STANDARD:
                letter, ccd = _TO_STANDARD[name], None
            else:
                letter, ccd = _CCD_MODIFICATIONS.get(name, "X"), name
            seq.append(letter)
            residues.append({"residue_name": name, "ccd": ccd, "atoms": atoms})
            seqids.append((res.seqid.num, res.seqid.icode.strip()))
        if residues:
            chains.append(
                ProteinChainData(
                    chain_name=chain.name.strip(),
                    sequence="".join(seq),
                    residues=residues,
                    seqids=seqids,
                )
            )
    if not chains:
        raise ValueError(
            f"No polymer chains parsed from {structure_path}."
            + (f" Requested chains: {sorted(keep)}." if keep else "")
        )
    return chains


def load_residue_codes(path: str | None) -> dict[str, dict[str, dict[str, str]]]:
    """Residue codes per chain and polymer position, restoring names a PDB file truncates."""
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"residue codes must map chains to positions: {path}")
    for chain, positions in data.items():
        if not isinstance(positions, dict):
            raise ValueError(f"residue codes of chain {chain} must map positions to codes: {path}")
        for position, entry in positions.items():
            if not isinstance(entry, dict) or not {"ccd", "base"} <= entry.keys():
                raise ValueError(f"residue code at {chain}:{position} needs ccd and base: {path}")
    return data

