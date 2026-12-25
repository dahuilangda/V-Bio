from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.structure import load_residue_codes, parse_protein_chains

_ATOMS = (("N", 0.0), ("CA", 1.2), ("C", 2.4), ("O", 3.6))


def _pdb(residue_names: dict[int, str], chain: str = "B", extra: dict[str, dict[int, str]] | None = None) -> str:
    lines, serial = [], 0
    for chain_name, names in {chain: residue_names, **(extra or {})}.items():
        for position in range(1, max(names) + 1):
            for atom, x in _ATOMS:
                serial += 1
                lines.append(
                    f"ATOM  {serial:5d} {atom:<4s} {names.get(position, 'ALA'):3s} {chain_name}{position:4d}    "
                    f"{x:8.3f}{0.0:8.3f}{0.0:8.3f}{1.0:6.2f}{0.0:6.2f}          {atom[0]}")
    return "\n".join(lines) + "\nEND\n"


def test_without_a_map_a_truncated_name_stays_truncated(tmp_path):
    path = tmp_path / "staged.pdb"
    path.write_text(_pdb({3: "U6B"}))

    chain = parse_protein_chains(path, keep_chains=["B"])[0]

    assert chain.sequence == "AAX"
    assert chain.modifications == [{"ptmPosition": 3, "ptmType": "CCD_U6B"}]


def test_a_map_restores_the_residue_code_a_pdb_file_truncated(tmp_path):
    path = tmp_path / "staged.pdb"
    path.write_text(_pdb({3: "U6B"}))
    codes = {"B": {"3": {"ccd": "U6B44E61", "base": "F"}}}

    chain = parse_protein_chains(path, keep_chains=["B"], residue_codes=codes)[0]

    assert chain.sequence == "AAF"
    assert [res["residue_name"] for res in chain.residues] == ["ALA", "ALA", "U6B44E61"]
    assert chain.modifications == [{"ptmPosition": 3, "ptmType": "CCD_U6B44E61"}]


def test_a_map_for_another_chain_is_ignored(tmp_path):
    path = tmp_path / "staged.pdb"
    path.write_text(_pdb({1: "U6B"}, chain="C", extra={"D": {1: "U6B"}}))
    codes = {"C": {"1": {"ccd": "U6B44E61", "base": "F"}}}

    sequences = {chain.chain_name: chain.sequence for chain in parse_protein_chains(path, residue_codes=codes)}

    assert sequences == {"C": "F", "D": "X"}


def test_codes_are_loaded_from_json(tmp_path):
    path = tmp_path / "residue_codes.json"
    codes = {"B": {"12": {"ccd": "NLE", "base": "L"}}}
    path.write_text(json.dumps(codes))

    assert load_residue_codes(str(path)) == codes
    assert load_residue_codes(None) == {}


@pytest.mark.parametrize("payload", [
    [],
    {"B": ["U6B44E61"]},
    {"B": {"3": "U6B44E61"}},
    {"B": {"3": {"ccd": "U6B44E61"}}},
])
def test_malformed_codes_are_refused(tmp_path, payload):
    path = tmp_path / "residue_codes.json"
    path.write_text(json.dumps(payload))

    with pytest.raises(ValueError):
        load_residue_codes(str(path))
