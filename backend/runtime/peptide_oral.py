"""Oral-delivery design profile for cyclic and bicyclic peptides after Bhardwaj et al., Cell 2022."""
from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from backend.core.engine_capabilities import engine_design_objectives

POLAR_FLOOR = 0.214
PERMEABILITY_VERSION = 2
ORAL_OPTION = "peptideOralDelivery"
MIN_LENGTH = 6
MAX_LENGTH = 12
BICYCLIC_MIN_LENGTH = 8
BICYCLIC_SEED_SLACK = 7
RESIDUES = "AVLFIP"
ANCHOR_RESIDUE = "C"
AMINO_ACIDS = "ACDEFGHIKLMNPQRSTVWY"
MIN_BACKBONE_HBONDS = {6: 1, 7: 1, 8: 2, 9: 2}
LONG_RING_MIN_HBONDS = 3
MIN_HBOND_SEPARATION = 3
MAX_MEAN_HYDROPATHY = 3.4
HBOND_MAX_DISTANCE_A = 3.5
HBOND_MIN_ANGLE_DEG = 120.0
N_H_DISTANCE_A = 1.0
HYDROPATHY = {"A": 1.8, "V": 4.2, "L": 3.8, "I": 4.5, "F": 2.8, "P": -1.6, "C": 2.5}
REFERENCE_SUBSTITUTIONS = {
    "G": "A", "S": "A", "C": "A", "N": "A", "D": "A",
    "T": "V", "Q": "V", "E": "V", "H": "V",
    "M": "L", "K": "L", "R": "L",
    "W": "F", "Y": "F",
}
SCORE_WEIGHTS = {"nh_satisfaction": 0.55, "hbond_floor": 0.25, "size": 0.20}
MIN_ENTROPY = 1.0
SEED_COUNT = 2
DRAW_ATTEMPTS = 1000
Point = Tuple[float, float, float]


@dataclass(frozen=True)
class Residue:
    n: Point
    h: Optional[Point]
    o: Point
    donor: bool


def requested(options: Dict[str, Any]) -> bool:
    value = options.get(ORAL_OPTION, False)
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def allowed_residues(excluded: Sequence[str] = ()) -> str:
    """The profile alphabet narrowed by the residues the request excludes."""
    return "".join(residue for residue in RESIDUES if residue not in set(excluded))


def excluded_residues() -> List[str]:
    return sorted(set(AMINO_ACIDS) - set(RESIDUES))


def min_length_for(design_mode: str) -> int:
    return BICYCLIC_MIN_LENGTH if design_mode == "bicyclic" else MIN_LENGTH


def fixed_length(length: int, min_length: int = MIN_LENGTH) -> int:
    """A single requested length, which the profile cannot leave."""
    if not min_length <= int(length) <= MAX_LENGTH:
        raise ValueError(f"渗透性模式的肽长度须在 {min_length}–{MAX_LENGTH} 之间，当前为 {int(length)}。")
    return int(length)


def length_window(low: Optional[int], high: Optional[int],
                  min_length: int = MIN_LENGTH) -> Tuple[int, int]:
    """The requested length window narrowed to the profile range; no window takes the whole range."""
    if low is None or high is None:
        return min_length, MAX_LENGTH
    window = max(min_length, int(low)), min(MAX_LENGTH, int(high))
    if window[0] > window[1]:
        raise ValueError(f"渗透性模式的肽长度窗口须与 {min_length}–{MAX_LENGTH} 有交集，当前为 {low}–{high}。")
    return window


def resolve_length(options: Dict[str, Any], fixed: int, low: Optional[int], high: Optional[int],
                   min_length: int = MIN_LENGTH) -> Tuple[Optional[int], Optional[int], int]:
    """(low, high, nominal) length of an oral request, the requested window narrowed to the profile."""
    if low is None:
        if "peptideBinderLength" in options:
            return None, None, fixed_length(fixed, min_length)
        low, high = min_length, MAX_LENGTH
    low, high = length_window(low, high, min_length)
    return low, high, high


def _optional_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fixed_mask_residues(options: Dict[str, Any]) -> int:
    mask = str(options.get("peptideSequenceMask") or options.get("peptide_sequence_mask") or "")
    return len(mask.upper().replace("X", "").strip())


def request_error(options: Dict[str, Any], design_mode: str, chirality: str, proposer: str) -> Optional[str]:
    """Why a request cannot run under the profile, or None when it can."""
    if not isinstance(options.get("peptideSolubility", False), bool):
        return "peptideSolubility must be a boolean."
    if options.get("peptideSolubility") and design_mode not in ("cyclic", "bicyclic"):
        return "Solubility ranking requires cyclic or bicyclic peptides."
    if not requested(options):
        return None
    if design_mode not in ("cyclic", "bicyclic"):
        return "渗透性模式支持头尾环化（cyclic）与双环（bicyclic）肽，不支持直链肽。"
    if chirality != "l":
        return "渗透性模式目前只支持 L 型肽。"
    if engine_design_objectives(proposer) != "shape":
        return _seed_space_error(_optional_int(options.get("peptideLengthMin", options.get("peptide_length_min"))),
                                 _fixed_mask_residues(options), design_mode)
    if options.get("peptideUseInitialSequence") is True:
        reference = str(options.get("peptideInitialSequence") or "").strip().upper()
        if not reference or not set(reference) <= set(AMINO_ACIDS):
            return "渗透性模式的参考序列须由标准氨基酸组成。"
    window = "peptideLengthMin" in options or "peptide_length_min" in options
    try:
        low, _, nominal = resolve_length(
            options, _optional_int(options.get("peptideBinderLength")) or MAX_LENGTH,
            _optional_int(options.get("peptideLengthMin", options.get("peptide_length_min"))) if window else None,
            _optional_int(options.get("peptideLengthMax", options.get("peptide_length_max"))) if window else None,
            min_length_for(design_mode))
    except ValueError as exc:
        return str(exc)
    modifications = options.get("peptideFixedModifications", [])
    if not isinstance(modifications, list):
        return "peptideFixedModifications 须为数组。"
    seen = set()
    for item in modifications:
        if not isinstance(item, dict) or not isinstance(item.get("ccd"), str) or not item["ccd"].strip():
            return "固定修饰须提供 CCD 和位点。"
        pos = item.get("position")
        if type(pos) is not int or not 1 <= pos <= (low or nominal):
            return "固定修饰位点必须在最短候选长度内。"
        if pos in seen:
            return f"第 {pos} 位存在重复固定修饰。"
        seen.add(pos)
    pool = options.get("peptideResiduePool", options.get("peptide_residue_pool", []))
    if not isinstance(pool, list) or any(not isinstance(row, dict) for row in pool):
        return "peptideResiduePool 须为残基数组。"
    for row in [*modifications, *pool]:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,12}", str(row.get("code") or row.get("ccd") or "")):
            return "残基编码须为 1–12 位字母、数字、下划线或短横线。"
    lower = options.get("peptideNonNaturalMin", 0)
    upper = options.get("peptideNonNaturalMax", 0)
    if type(lower) is not int or type(upper) is not int or not 0 <= lower <= upper <= nominal:
        return "非天然残基数量范围无效。"
    if upper and not any(row.get("kind") in ("preset", "custom") for row in pool):
        return "设置非天然残基数量前，请选择非天然残基。"
    if lower > (low or nominal) - len(seen) - (3 if design_mode == "bicyclic" else 0):
        return "可替换位点不足，请降低非天然残基最小数量。"
    return _seed_space_error(low, _fixed_mask_residues(options), design_mode)


def _seed_space_error(low: Optional[int], fixed: int, design_mode: str) -> Optional[str]:
    if design_mode != "bicyclic" or low is None or not fixed or low >= fixed + BICYCLIC_SEED_SLACK:
        return None
    return (f"双环渗透性设计的最短长度须不小于固定残基数 + {BICYCLIC_SEED_SLACK}"
            f"（{fixed} + {BICYCLIC_SEED_SLACK} = {fixed + BICYCLIC_SEED_SLACK}），当前 Min={low}。")


def min_backbone_hbonds(length: int) -> int:
    return MIN_BACKBONE_HBONDS.get(length, LONG_RING_MIN_HBONDS)


def ring_separation(first: int, second: int, length: int) -> int:
    distance = abs(first - second)
    return min(distance, length - distance)


def mean_hydropathy(sequence: str) -> float:
    residues = [HYDROPATHY[residue] for residue in sequence if residue in HYDROPATHY]
    return sum(residues) / len(residues) if residues else 0.0


@dataclass(frozen=True)
class Assessment:
    compliant: bool
    reasons: Tuple[str, ...]
    mean_hydropathy: float
    aromatic_count: int
    donor_count: int


def assess(sequence: str, cyclic: bool = True) -> Assessment:
    """Sequence-level check against the permeability rules; a bicyclic chain may carry Cys at its anchors."""
    sequence = str(sequence or "").upper()
    floor = min_length_for("cyclic" if cyclic else "bicyclic")
    alphabet = set(RESIDUES) | (set() if cyclic else {ANCHOR_RESIDUE})
    reasons: List[str] = []
    if not floor <= len(sequence) <= MAX_LENGTH:
        reasons.append("length_out_of_range")
    if set(sequence) - alphabet:
        reasons.append("residues_outside_alphabet")
    hydropathy = mean_hydropathy(sequence) if sequence else 0.0
    if hydropathy > MAX_MEAN_HYDROPATHY:
        reasons.append("too_hydrophobic")
    return Assessment(not reasons, tuple(reasons), round(hydropathy, 3), sequence.count("F"),
                      sum(1 for residue in sequence if residue != "P"))


def from_reference(sequence: str, length: Optional[int] = None) -> str:
    """The reference sequence carried into the profile alphabet by hydrophobic stand-ins, padded to length."""
    letters = [REFERENCE_SUBSTITUTIONS.get(residue, residue)
               for residue in str(sequence or "").upper() if residue.isalpha()]
    letters = letters[:MAX_LENGTH if length is None else length]
    letters += ["A"] * max(0, (MIN_LENGTH if length is None else length) - len(letters))
    positions = [index for index, residue in enumerate(letters) if residue in "ILV"]
    while mean_hydropathy("".join(letters)) > MAX_MEAN_HYDROPATHY and positions:
        letters[positions.pop(0)] = "A"
    return "".join(letters)


def mask_from_reference(mask: Any) -> str:
    """A design mask with its fixed residues carried into the profile alphabet, free positions and Cys anchors kept."""
    return "".join(char if char in "XC" else REFERENCE_SUBSTITUTIONS.get(char, char)
                   for char in str(mask or "").upper())


def random_sequence(alphabet: str, length: int, rng: random.Random) -> str:
    """A compliant sequence drawn from the alphabet."""
    for _ in range(DRAW_ATTEMPTS):
        sequence = "".join(rng.choice(alphabet) for _ in range(length))
        if assess(sequence).compliant:
            return sequence
    raise ValueError(f"无法从残基集合 {alphabet} 中得到符合渗透性模式的 {length} 肽。")


def seed_sequences(alphabet: str, lengths: Sequence[int], rng: random.Random) -> List[str]:
    """Compliant starting sequences spread over the length range."""
    spread = sorted({rng.randint(min(lengths), max(lengths)) for _ in range(SEED_COUNT)})
    return [random_sequence(alphabet, length, rng) for length in spread]


def _angle(first: Point, vertex: Point, second: Point) -> float:
    arms = ([first[axis] - vertex[axis] for axis in range(3)],
            [second[axis] - vertex[axis] for axis in range(3)])
    denominator = math.sqrt(sum(value * value for value in arms[0])
                            * sum(value * value for value in arms[1]))
    if denominator < 1e-9:
        return 0.0
    cosine = sum(x * y for x, y in zip(*arms)) / denominator
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _match_donors(candidates: Dict[int, List[int]]) -> Dict[int, int]:
    owner: Dict[int, int] = {}

    def assign(donor: int, seen: Set[int]) -> bool:
        for acceptor in candidates.get(donor, ()):
            if acceptor in seen:
                continue
            seen.add(acceptor)
            if acceptor not in owner or assign(owner[acceptor], seen):
                owner[acceptor] = donor
                return True
        return False

    for donor in sorted(candidates):
        assign(donor, set())
    return {donor: acceptor for acceptor, donor in owner.items()}


def backbone_hbonds(residues: Sequence[Residue], cyclic: bool = True) -> Dict[str, Any]:
    """Backbone NH groups paired with internal acceptors, one donor per acceptor."""
    length = len(residues)

    def separated(donor: int, acceptor: int) -> bool:
        distance = ring_separation(donor, acceptor, length) if cyclic else abs(donor - acceptor)
        return distance >= MIN_HBOND_SEPARATION

    candidates: Dict[int, List[int]] = {}
    for donor, residue in enumerate(residues):
        if not residue.donor:
            continue
        candidates[donor] = sorted(
            (acceptor for acceptor, other in enumerate(residues)
             if separated(donor, acceptor)
             and math.dist(residue.n, other.o) <= HBOND_MAX_DISTANCE_A
             and (residue.h is None or _angle(residue.n, residue.h, other.o) >= HBOND_MIN_ANGLE_DEG)),
            key=lambda acceptor: math.dist(residue.n, residues[acceptor].o))
    bonds = _match_donors(candidates)
    donors = [index for index, residue in enumerate(residues) if residue.donor]
    return {
        "residue_count": length,
        "donor_count": len(donors),
        "bonds": sorted(bonds.items()),
        "unsatisfied": [donor for donor in donors if donor not in bonds],
    }


def _unit(vector: Sequence[float]) -> Point:
    length = math.sqrt(sum(value * value for value in vector))
    if length <= 1e-9:
        return 0.0, 0.0, 0.0
    return vector[0] / length, vector[1] / length, vector[2] / length


def _position(atom: Any) -> Point:
    return atom.pos.x, atom.pos.y, atom.pos.z


def residues_from_chain(residues: Sequence[Any], cyclic: bool = True, donors: Optional[Dict[int, bool]] = None) -> Optional[List[Residue]]:
    """Backbone geometry of gemmi residues; the open N-terminus of a bicyclic chain keeps an undirected amine."""
    import gemmi

    backbone = []
    for residue in residues:
        atoms = {name: residue.find_atom(name, "*") for name in ("N", "CA", "C", "O")}
        if any(atom is None for atom in atoms.values()):
            return None
        backbone.append({name: _position(atom) for name, atom in atoms.items()})
    result = []
    for index, atoms in enumerate(backbone):
        n = atoms["N"]
        if index == 0 and not cyclic:
            result.append(Residue(n, None, atoms["O"], True))
            continue
        toward_previous = _unit([backbone[index - 1]["C"][axis] - n[axis] for axis in range(3)])
        toward_alpha = _unit([atoms["CA"][axis] - n[axis] for axis in range(3)])
        bisector = _unit([-(toward_previous[axis] + toward_alpha[axis]) for axis in range(3)])
        hydrogen = (n[0] + N_H_DISTANCE_A * bisector[0], n[1] + N_H_DISTANCE_A * bisector[1],
                    n[2] + N_H_DISTANCE_A * bisector[2])
        letter = gemmi.find_tabulated_residue(residues[index].name).one_letter_code.upper()
        result.append(Residue(n, hydrogen, atoms["O"], (donors or {}).get(index, letter != "P")))
    return result


def structure_backbone_hbonds(structure_path: Any, sequence: str, chain_id: str,
                              cyclic: bool = True, donors: Optional[Dict[int, bool]] = None) -> Optional[Dict[str, Any]]:
    """Backbone hydrogen bonds of the peptide chain of a predicted structure, or None when it is absent."""
    import gemmi

    wanted = str(sequence or "").upper()
    chain_id = str(chain_id or "").strip()
    if not wanted or not chain_id:
        return None
    structure = gemmi.read_structure(str(structure_path))
    structure.setup_entities()
    for model in structure:
        chain = model.find_chain(chain_id)
        if chain is None:
            continue
        residues = list(chain.get_polymer())
        if len(residues) != len(wanted):
            return None
        geometry = residues_from_chain(residues, cyclic, donors)
        return backbone_hbonds(geometry, cyclic) if geometry else None
    return None


def permeability_score(composition: dict, version: int = PERMEABILITY_VERSION) -> float:
    if version == 1:
        return _carbon_fraction_score(composition)
    if version != 2:
        raise ValueError("Unsupported permeability version")
    polar = composition["balance"]["polar_atoms"]
    heavy = composition["heavy_atoms"]
    rings = composition["ring_count"]
    logp = composition["clogp"]
    if not 0 < polar <= heavy or not 0 <= rings <= heavy or not math.isfinite(logp):
        raise ValueError("Invalid peptide descriptors for permeability scoring")
    window = min(logp - rings / 2, 5 - logp)
    value = 0.5 + (window - polar / 4) / heavy
    return round(max(0.0, min(1.0, value)), 6)


def _carbon_fraction_score(composition: dict) -> float:
    balance = composition["balance"]
    polar = balance["polar_atoms"]
    carbon = balance["other_carbons"]
    rings = composition["aromatic_rings"]
    if polar <= 0 or carbon <= 0 or rings < 0:
        raise ValueError("Invalid peptide composition for permeability scoring")
    effective_carbon = min(carbon, polar * (1 - POLAR_FLOOR) / POLAR_FLOOR)
    return round(effective_carbon / (effective_carbon + polar + rings), 6)


def score(length: int, bonds: Dict[str, Any]) -> float:
    """Oral suitability of a designed macrocycle from its internal hydrogen bonds."""
    donors = bonds["donor_count"]
    satisfaction = (donors - len(bonds["unsatisfied"])) / donors if donors else 1.0
    hbond_floor = min(1.0, len(bonds["bonds"]) / min_backbone_hbonds(length))
    size = (MAX_LENGTH - length) / (MAX_LENGTH - MIN_LENGTH)
    return round(SCORE_WEIGHTS["nh_satisfaction"] * satisfaction
                 + SCORE_WEIGHTS["hbond_floor"] * hbond_floor
                 + SCORE_WEIGHTS["size"] * size, 4)


def candidate_report(sequence: str, structure_path: Any = None, *, chain_id: str = "",
                     cyclic: bool = True, donors: Optional[Dict[int, bool]] = None) -> Optional[Dict[str, Any]]:
    """Permeability report of a scored candidate, or None when the sequence leaves the profile."""
    assessment = assess(sequence, cyclic)
    if not assessment.compliant:
        return None
    report: Dict[str, Any] = {
        "mean_hydropathy": assessment.mean_hydropathy,
        "aromatic_count": assessment.aromatic_count,
        "min_backbone_hbonds": min_backbone_hbonds(len(sequence)),
        "score": 0.0,
    }
    if donors:
        report["sequence_scope"] = "base_sequence"
    bonds = structure_backbone_hbonds(structure_path, sequence, chain_id, cyclic, **({"donors": donors} if donors else {})) if structure_path else None
    if bonds is not None:
        report.update(backbone_hbonds=len(bonds["bonds"]), unsatisfied_nh=len(bonds["unsatisfied"]))
        report["score"] = score(len(sequence), bonds)
    return report
