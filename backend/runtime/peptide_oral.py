"""Oral-delivery design profile for head-to-tail cyclic peptides after Bhardwaj et al., Cell 2022."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

ORAL_OPTION = "peptideOralDelivery"
MIN_LENGTH = 6
MAX_LENGTH = 12
RESIDUES = "AVLFIP"
AMINO_ACIDS = "ACDEFGHIKLMNPQRSTVWY"
MIN_BACKBONE_HBONDS = {6: 1, 7: 1, 8: 2, 9: 2}
LONG_RING_MIN_HBONDS = 3
MIN_RING_SEPARATION = 3
MAX_AROMATICS = 2
MAX_MEAN_HYDROPATHY = 3.4
HBOND_MAX_DISTANCE_A = 3.5
HBOND_MIN_ANGLE_DEG = 120.0
N_H_DISTANCE_A = 1.0
HYDROPATHY = {"A": 1.8, "V": 4.2, "L": 3.8, "I": 4.5, "F": 2.8, "P": -1.6}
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
    h: Point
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


def fixed_length(length: int) -> int:
    """A single requested length, which the profile cannot leave."""
    if not MIN_LENGTH <= int(length) <= MAX_LENGTH:
        raise ValueError(f"口服模式的肽长度须在 {MIN_LENGTH}–{MAX_LENGTH} 之间，当前为 {int(length)}。")
    return int(length)


def length_window(low: Optional[int], high: Optional[int]) -> Tuple[int, int]:
    """The requested length window narrowed to the profile range; no window takes the whole range."""
    if low is None or high is None:
        return MIN_LENGTH, MAX_LENGTH
    window = max(MIN_LENGTH, int(low)), min(MAX_LENGTH, int(high))
    if window[0] > window[1]:
        raise ValueError(f"口服模式的肽长度窗口须与 {MIN_LENGTH}–{MAX_LENGTH} 有交集，当前为 {low}–{high}。")
    return window


def resolve_length(options: Dict[str, Any], fixed: int, low: Optional[int],
                   high: Optional[int]) -> Tuple[Optional[int], Optional[int], int]:
    """(low, high, nominal) length of an oral request, the requested window narrowed to the profile."""
    if low is None:
        if "peptideBinderLength" in options:
            return None, None, fixed_length(fixed)
        low, high = MIN_LENGTH, MAX_LENGTH
    low, high = length_window(low, high)
    return low, high, high


def _optional_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def request_error(options: Dict[str, Any], design_mode: str, chirality: str, proposer: str) -> Optional[str]:
    """Why a request cannot run under the profile, or None when it can."""
    if not requested(options):
        return None
    if design_mode != "cyclic":
        return "口服模式只支持头尾环化的环肽（cyclic）。"
    if chirality != "l":
        return "口服模式目前只支持 L 型肽。"
    if proposer != "esm3":
        return "口服模式目前只支持 ESM3 提议器。"
    window = "peptideLengthMin" in options or "peptide_length_min" in options
    try:
        resolve_length(
            options, _optional_int(options.get("peptideBinderLength")) or MAX_LENGTH,
            _optional_int(options.get("peptideLengthMin", options.get("peptide_length_min"))) if window else None,
            _optional_int(options.get("peptideLengthMax", options.get("peptide_length_max"))) if window else None)
    except ValueError as exc:
        return str(exc)
    return None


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


def assess(sequence: str) -> Assessment:
    """Sequence-level check against the permeability rules of the profile."""
    sequence = str(sequence or "").upper()
    reasons: List[str] = []
    if not MIN_LENGTH <= len(sequence) <= MAX_LENGTH:
        reasons.append("length_out_of_range")
    if set(sequence) - set(RESIDUES):
        reasons.append("residues_outside_alphabet")
    hydropathy = mean_hydropathy(sequence) if sequence else 0.0
    if hydropathy > MAX_MEAN_HYDROPATHY:
        reasons.append("too_hydrophobic")
    aromatic_count = sequence.count("F")
    return Assessment(not reasons, tuple(reasons), round(hydropathy, 3), aromatic_count,
                      sum(1 for residue in sequence if residue != "P"))


def from_reference(sequence: str) -> str:
    """The reference sequence carried into the profile alphabet by hydrophobic stand-ins."""
    letters = [REFERENCE_SUBSTITUTIONS.get(residue, residue)
               for residue in str(sequence or "").upper() if residue.isalpha()]
    letters = letters[:MAX_LENGTH]
    letters += ["A"] * max(0, MIN_LENGTH - len(letters))
    positions = [index for index, residue in enumerate(letters) if residue in "ILV"]
    while mean_hydropathy("".join(letters)) > MAX_MEAN_HYDROPATHY and positions:
        letters[positions.pop(0)] = "A"
    return "".join(letters)


def mask_from_reference(mask: Any) -> str:
    """A design mask with its fixed residues carried into the profile alphabet."""
    return "".join(REFERENCE_SUBSTITUTIONS.get(char, char) for char in str(mask or ""))


def random_sequence(alphabet: str, length: int, rng: random.Random) -> str:
    """A compliant sequence drawn from the alphabet."""
    for _ in range(DRAW_ATTEMPTS):
        sequence = "".join(rng.choice(alphabet) for _ in range(length))
        if assess(sequence).compliant:
            return sequence
    raise ValueError(f"无法从残基集合 {alphabet} 中得到符合口服模式的 {length} 肽。")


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


def backbone_hbonds(residues: Sequence[Residue]) -> Dict[str, Any]:
    """Backbone NH groups of a cyclic peptide paired with ring-internal acceptors, one donor per acceptor."""
    length = len(residues)
    candidates: Dict[int, List[int]] = {}
    for donor, residue in enumerate(residues):
        if not residue.donor:
            continue
        options = [
            acceptor for acceptor, other in enumerate(residues)
            if ring_separation(donor, acceptor, length) >= MIN_RING_SEPARATION
            and math.dist(residue.n, other.o) <= HBOND_MAX_DISTANCE_A
            and _angle(residue.n, residue.h, other.o) >= HBOND_MIN_ANGLE_DEG
        ]
        candidates[donor] = sorted(options, key=lambda acceptor: math.dist(residue.n, residues[acceptor].o))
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


def residues_from_chain(residues: Sequence[Any]) -> Optional[List[Residue]]:
    """Backbone geometry of gemmi residues with amide hydrogens placed along the ring closure."""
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
        toward_previous = _unit([backbone[index - 1]["C"][axis] - n[axis] for axis in range(3)])
        toward_alpha = _unit([atoms["CA"][axis] - n[axis] for axis in range(3)])
        bisector = _unit([-(toward_previous[axis] + toward_alpha[axis]) for axis in range(3)])
        hydrogen = (n[0] + N_H_DISTANCE_A * bisector[0], n[1] + N_H_DISTANCE_A * bisector[1],
                    n[2] + N_H_DISTANCE_A * bisector[2])
        letter = gemmi.find_tabulated_residue(residues[index].name).one_letter_code.upper()
        result.append(Residue(n, hydrogen, atoms["O"], letter != "P"))
    return result


def structure_backbone_hbonds(structure_path: Any, sequence: str) -> Optional[Dict[str, Any]]:
    """Backbone hydrogen bonds of the chain carrying the sequence in a predicted structure."""
    import gemmi

    wanted = str(sequence or "").upper()
    if not wanted:
        return None
    structure = gemmi.read_structure(str(structure_path))
    structure.setup_entities()
    for model in structure:
        for chain in model:
            for span in chain.subchains():
                residues = list(span)
                letters = "".join(
                    gemmi.find_tabulated_residue(residue.name).one_letter_code.upper()
                    for residue in residues)
                if letters != wanted:
                    continue
                geometry = residues_from_chain(residues)
                return backbone_hbonds(geometry) if geometry else None
    return None


def score(length: int, bonds: Dict[str, Any]) -> float:
    """Oral suitability of a designed macrocycle from its ring-internal hydrogen bonds."""
    donors = bonds["donor_count"]
    satisfaction = (donors - len(bonds["unsatisfied"])) / donors if donors else 1.0
    hbond_floor = min(1.0, len(bonds["bonds"]) / min_backbone_hbonds(length))
    size = (MAX_LENGTH - length) / (MAX_LENGTH - MIN_LENGTH)
    return round(SCORE_WEIGHTS["nh_satisfaction"] * satisfaction
                 + SCORE_WEIGHTS["hbond_floor"] * hbond_floor
                 + SCORE_WEIGHTS["size"] * size, 4)


def candidate_report(sequence: str, structure_path: Any = None) -> Optional[Dict[str, Any]]:
    """Permeability report of a scored candidate, or None when the sequence leaves the profile."""
    assessment = assess(sequence)
    if not assessment.compliant:
        return None
    report: Dict[str, Any] = {
        "mean_hydropathy": assessment.mean_hydropathy,
        "aromatic_count": assessment.aromatic_count,
        "min_backbone_hbonds": min_backbone_hbonds(len(sequence)),
        "score": 0.0,
    }
    bonds = structure_backbone_hbonds(structure_path, sequence) if structure_path else None
    if bonds is not None:
        report.update(backbone_hbonds=len(bonds["bonds"]), unsatisfied_nh=len(bonds["unsatisfied"]))
        report["score"] = score(len(sequence), bonds)
    return report
