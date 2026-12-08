"""Benchmark targets: classic peptide-binding proteins with co-crystal peptides."""

from __future__ import annotations

import urllib.request
from pathlib import Path

from peplm.data.mine_pdb_binders import parse_pdb_seqres
from peplm.paths import default_run_dir

TARGETS = {
    "mdm2": {"pdb": "1YCR", "receptor_chain": "A", "peptide_chain": "B"},
    "keap1": {"pdb": "2FLU", "receptor_chain": "X", "peptide_chain": "P"},
    "bclxl": {"pdb": "1BXL", "receptor_chain": "A", "peptide_chain": "B"},
}
CACHE = default_run_dir("pdb_cache")


def load_target(name: str) -> dict:
    spec = TARGETS[name]
    path = CACHE / f"{spec['pdb']}.pdb"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(
            f"https://files.rcsb.org/download/{spec['pdb']}.pdb", path)
    chains = parse_pdb_seqres(path.read_text())
    receptor_chain = spec["receptor_chain"]
    if receptor_chain not in chains:
        receptor_chain = max(chains, key=lambda c: len(chains[c]))
    receptor = chains[receptor_chain]
    peptide = chains.get(spec["peptide_chain"])
    if peptide is None:
        peptide = min((s for c, s in chains.items() if c != spec["receptor_chain"]),
                      key=len)
    return {"name": name, "pdb": spec["pdb"], "receptor": receptor,
            "seed_peptide": peptide, "peptide_len": len(peptide)}
