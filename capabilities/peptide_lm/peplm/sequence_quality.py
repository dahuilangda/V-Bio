"""Degenerate-sequence detection for the peptide design loop."""
from __future__ import annotations

from collections import Counter

_WINDOW = 8
_MIN_RUN = 4
_PERIODS = (2, 3, 4)
_PERIOD_SPAN = {2: 6, 3: 6, 4: 8}
_TOP_FRACTION = 0.75
PENALTY_PER_FLAG = 0.15
PENALTY_CAP = 0.45

DEFAULT_FIXED_PREFIX = "CREEEC"


def _max_run(seq: str) -> int:
    best = run = 0
    prev = ""
    for ch in seq:
        run = run + 1 if ch == prev else 1
        best = max(best, run)
        prev = ch
    return best


def _has_exact_period(seq: str, start: int, period: int, span: int) -> bool:
    """True when seq[start:start+span] repeats exactly with `period`."""
    if start + span > len(seq):
        return False
    return all(seq[start + i] == seq[start + i + period]
               for i in range(span - period))


def degeneracy_flags(sequence: str,
                     fixed_prefix: str = DEFAULT_FIXED_PREFIX,
                     fixed_suffix: str = "") -> list[str]:
    """Patterns marking a sequence as degenerate."""
    if not sequence:
        return []
    start = len(fixed_prefix) if (fixed_prefix
                                  and sequence.startswith(fixed_prefix)) else 0
    end = len(sequence) - len(fixed_suffix) if (fixed_suffix
                                                and sequence.endswith(fixed_suffix)) else len(sequence)
    variable = sequence[start:max(start, end)]
    flags: list[str] = []

    run = _max_run(variable)
    if run >= _MIN_RUN:
        flags.append(f"homopolymer_run_{run}")

    n = len(variable)
    for period in _PERIODS:
        span = _PERIOD_SPAN[period]
        if any(_has_exact_period(variable, start_, period, span)
               for start_ in range(n - span + 1)):
            flags.append(f"period_{period}_repeat")
            break

    win = min(_WINDOW, n)
    for pos in range(n - win + 1) if win else ():
        seg = variable[pos:pos + win]
        counts = Counter(seg)
        if len(counts) <= 2:
            flags.append(f"{len(counts)}_residue_window")
            break
        top_aa, top_n = counts.most_common(1)[0]
        if top_n / win >= _TOP_FRACTION:
            flags.append(f"single_residue_dominant_{top_aa}")
            break
    return flags


def degeneracy_penalty(flags: list[str]) -> float:
    """Composite-score deduction for the flagged patterns."""
    if not flags:
        return 0.0
    return min(PENALTY_CAP, PENALTY_PER_FLAG * len(flags))
