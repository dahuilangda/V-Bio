#!/usr/bin/env python3
"""Bicyclic linker registry -- the single configuration point shared by every backend (rfd4 generation, mol1 / protenix / alphafold3 verification"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class BicyclicLinker:
    ccd: str
    arm_atoms: Tuple[str, str, str]
    engines: frozenset
    note: str = ""
    af3_userccd: bool = False
    protenix_overlay: bool = False


LINKERS: Dict[str, BicyclicLinker] = {
    "ZBR": BicyclicLinker(
        "ZBR", ("C7", "C8", "C9"),
        frozenset({"rfd4", "mol1", "protenix", "protenix2dock", "alphafold3", "boltz"}),
        "1,3,5-tris(bromomethyl)benzene (TBMB)",
    ),
    "SEZ": BicyclicLinker(
        "SEZ", ("CD", "C1", "C2"),
        frozenset({"protenix", "protenix2dock"}),
        "tris-arm benzene core (protenix CCD only)",
        af3_userccd=True, protenix_overlay=True,
    ),
    "29N": BicyclicLinker(
        "29N", ("C16", "C19", "C25"),
        frozenset({"protenix", "protenix2dock"}),
        "tris-arm linker (protenix CCD only)",
        af3_userccd=True, protenix_overlay=True,
    ),
}


def get_linker(ccd: str) -> BicyclicLinker:
    """Look up a linker; unknown codes raise with the supported set."""
    code = str(ccd or "").strip().upper()
    linker = LINKERS.get(code)
    if linker is None:
        raise ValueError(
            f"未知双环 linker CCD：{ccd}（支持：{sorted(LINKERS)}；"
            "BS3 为对称臂，无法表达三条独立共价键，不在双环支持范围）")
    return linker


DEFAULT_LINKER = "SEZ"
PROPOSER_LINKER = {"rfd4": "ZBR"}


def default_linker(proposer: str = "") -> str:
    """The linker a bicyclic design closes with when the request names none.

    A proposer that builds the anchors itself can only build the ones it has a
    skeleton for, so it names its own default; the scoring stage must then use
    the same one."""
    return PROPOSER_LINKER.get(str(proposer or "").strip().lower(), DEFAULT_LINKER)


def linker_for(options: dict, proposer: str, *keys: str) -> str:
    """The linker of a request: the first key it names, else the proposer's default."""
    for key in keys:
        value = str(options.get(key) or "").strip().upper()
        if value:
            return value
    return default_linker(proposer)


def supported_by(ccd: str, engine: str) -> bool:
    """Whether the engine can take this linker: it closes the bonds natively or has a skeleton for it."""
    linker = LINKERS.get(str(ccd or "").strip().upper())
    return linker is not None and str(engine or "").strip().lower() in linker.engines

def atom_map() -> Dict[str, List[str]]:
    """{ccd: [arm atoms]} for consumers that only need the legacy shape
    (candidate-yaml bond construction, linker-code detection)."""
    return {ccd: list(linker.arm_atoms) for ccd, linker in LINKERS.items()}
