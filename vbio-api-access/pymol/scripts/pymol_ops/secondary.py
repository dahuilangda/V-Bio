from __future__ import annotations

from typing import Any


def _hand(atoms: dict[str, Any]) -> float:
    if not {"CA", "N", "C", "CB"} <= atoms.keys():
        return 0.0
    n, c, b = ([x - y for x, y in zip(atoms[name].coord, atoms["CA"].coord)] for name in ("N", "C", "CB"))
    return sum(b[i] * (n[i - 2] * c[i - 1] - n[i - 1] * c[i - 2]) for i in range(3))


def _unassigned_d_chains(cmd: Any, selection: str) -> set[tuple[str, str]]:
    chains: dict[tuple[str, str], dict[tuple[str, str], dict[str, Any]]] = {}
    for atom in cmd.get_model(f"({selection}) and polymer.protein and name N+CA+C+CB and q > 0", state=1).atom:
        residues = chains.setdefault((atom.segi, atom.chain), {})
        atoms = residues.setdefault((atom.resi, atom.resn), {})
        if atom.name not in atoms or atom.q > atoms[atom.name].q:
            atoms[atom.name] = atom
    missing = set()
    for key, residues in chains.items():
        if any("CA" in atoms and atoms["CA"].ss in ("H", "S") for atoms in residues.values()):
            continue
        hands = [_hand(atoms) for atoms in residues.values()]
        if sum(hand < -0.5 for hand in hands) >= 3 and not any(hand > 0.5 for hand in hands):
            missing.add(key)
    return missing


def complete_secondary(cmd: Any, selection: str) -> int:
    chains = _unassigned_d_chains(cmd, selection)
    if not chains:
        return 0
    scratch = cmd.get_unused_name("_mirrored")
    try:
        cmd.create(scratch, f"({selection}) and polymer.protein and q > 0", source_state=1, target_state=1, zoom=0)
        cmd.disable(scratch)
        cmd.alter_state(1, scratch, "x=-x")
        cmd.dss(scratch, state=1)
        assigned = {
            (a.segi, a.chain, a.resi, a.resn): a.ss
            for a in cmd.get_model(f"{scratch} and name CA and ss H+S").atom
            if (a.segi, a.chain) in chains
        }
    finally:
        cmd.delete(scratch)
    if assigned:
        cmd.alter(selection, "ss=assigned.get((segi,chain,resi,resn),ss)", space={"assigned": assigned})
        cmd.rebuild(selection, "cartoon")
    return len(assigned)
