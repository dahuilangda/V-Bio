"""ESM3 proposal engine: each request is a Celery task on the ESM3 capability."""
from __future__ import annotations

import random
import time

from backend.core.config import ESM3_SS_PROFILE, ESM3_PEPTIDE_FIRST, ESM3_TASK_TIMEOUT_SECONDS
from backend.scheduling.capability_router import build_capability_queue
from backend.scheduling.dispatch import dispatch_task
from backend.worker.task_support import mark_task_cancelled
from backend.worker.esm3_task import ESM3_TASK_NAME

from gpu_manager import get_redis_client
from peplm import sequence_quality
from peplm.integrate.ss_modes import normalize_mode
from peplm.paths import esm3_adapter_dir

_RETRY_ATTEMPTS = 2
_RETRY_DELAY_S = 3
_POLL_INTERVAL_SECONDS = 2.0


def _weighted_sample(items: list, probs: list, k: int, rng: random.Random) -> list:
    """Weighted sampling without replacement (no numpy dependency)."""
    items = list(items)
    probs = list(probs)
    chosen = []
    for _ in range(min(k, len(items))):
        r = rng.random() * sum(probs)
        cum = 0.0
        for idx in range(len(items)):
            cum += probs[idx]
            if r <= cum:
                chosen.append(items.pop(idx))
                probs.pop(idx)
                break
        else:
            chosen.append(items.pop())
            probs.pop()
    return chosen


def await_result(result, *, timeout: float) -> dict:
    """The payload of a finished task; RuntimeError when it failed, TimeoutError when it did not finish in time."""
    deadline = time.monotonic() + timeout
    while True:
        state = str(result.state)
        if state == "SUCCESS":
            return result.result
        if state in ("FAILURE", "REVOKED"):
            raise RuntimeError(f"ESM3 task {result.id} ended as {state}: {result.result}")
        if time.monotonic() >= deadline:
            mark_task_cancelled(get_redis_client(), str(result.id))
            raise TimeoutError(f"ESM3 task {result.id} did not finish within {int(timeout)}s")
        time.sleep(_POLL_INTERVAL_SECONDS)


def _sequence_identity(a: str, b: str) -> float:
    """Fractional identity between two equal-length sequences."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(1 for x, y in zip(a, b) if x == y) / len(a)


def junction_pro_positions(seq_len: int) -> set[int]:
    """头尾环肽交界区的 1-based 位置（res 2、3 与 L-1）。"""
    if seq_len < 6:
        return set()
    return {2, 3, seq_len - 1}


def violates_junction_pro(seq: str, cyclic: bool) -> bool:
    """环肽 proposal 的交界区 PRO 检查（线性链不适用）。"""
    if not cyclic:
        return False
    seq = str(seq or "").upper()
    return any(seq[p - 1] == "P" for p in junction_pro_positions(len(seq)))


def _diversity_filter(
    proposals: list[tuple], threshold: float = 0.85,
    excluded_aas: frozenset[str] = frozenset(),
    fixed_prefix: str = "", fixed_suffix: str = "",
    cyclic: bool = False, profile_alphabet: bool = False,
) -> list[tuple]:
    """Reject degenerate sequences, proposals carrying a user-excluded residue in the variable region"""
    kept: list[tuple] = []
    kept_vars: list[str] = []
    for prop in proposals:
        seq = prop[0]
        if not profile_alphabet and violates_junction_pro(seq, cyclic):
            continue
        variable = seq
        if fixed_prefix and variable.startswith(fixed_prefix):
            variable = variable[len(fixed_prefix):]
        if fixed_suffix and variable.endswith(fixed_suffix):
            variable = variable[:-len(fixed_suffix)]
        if not profile_alphabet and sequence_quality.degeneracy_flags(variable):
            continue
        if any(aa in variable for aa in excluded_aas):
            continue
        if any(_sequence_identity(variable, k) > threshold for k in kept_vars):
            continue
        kept.append(prop)
        kept_vars.append(variable)
    return kept


class ESM3Proposer:
    """Receptor-conditioned proposals from ESM3 with pLDDT-guided mutation."""

    def __init__(
        self,
        receptor_sequence: str,
        peptide_length: int | None = None,
        len_range: tuple[int, int] = (10, 18),
        cyclic: bool = False,
        seed: int = 42,
        structure_mode: str = "env",
        chirality: str = "l",
        project_id: str = "",
        excluded_aas: list[str] | None = None,
        fixed_prefix: str = "",
        fixed_suffix: str = "",
        allowed_aas: list[str] | None = None,
        permeability_version: int | None = None,
        min_entropy: float | None = None,
        task_queue: str = "",
        owner: str = "",
        parent_task_id: str = "",
        log=print,
    ):
        self.receptor_sequence = receptor_sequence
        self.peptide_length = peptide_length
        self.len_range = len_range
        from peplm.shared import AA20
        self._excluded_aas = frozenset(
            a for a in (str(x).strip().upper() for x in (excluded_aas or []))
            if a in AA20)
        self._allowed_aas = frozenset(
            a for a in (str(x).strip().upper() for x in (allowed_aas or []))
            if a in AA20) or None
        self._min_entropy = min_entropy
        self._fixed_prefix = str(fixed_prefix or "")
        self._fixed_suffix = str(fixed_suffix or "")
        self._cyclic = bool(cyclic)
        self._log = log
        self._generation = 0
        self._rng = random.Random(seed)
        self._task_queue = str(task_queue or "").strip() or build_capability_queue("esm3", "default")
        self._owner = str(owner or "")
        self._parent_task_id = str(parent_task_id or "")
        import hashlib
        chir = str(chirality or "l").strip().lower()
        self._chirality = chir
        target_tag = hashlib.md5((receptor_sequence or "").encode()).hexdigest()[:8]
        self.project_id = str(project_id or "").strip() or "default"
        target_tag = f"{self.project_id}-{target_tag}"
        self.adapter_key = f"peptide-{chir}-{target_tag}"
        if self._allowed_aas is not None:
            profile = f"permeability-v{permeability_version}" if permeability_version else "oral"
            topology = "cyclic" if self._cyclic else "bicyclic"
            self.adapter_key += f"-{profile}-{topology}"
        self.adapter_dir = esm3_adapter_dir(self.project_id, self.adapter_key)
        self.structure_mode = normalize_mode(structure_mode)
        self._cond = {
            "structure_mode": self.structure_mode,
            "peptide_first": bool(ESM3_PEPTIDE_FIRST),
        }
        if self.structure_mode == "env":
            self._cond["ss_profile"] = ESM3_SS_PROFILE or None

    def _alphabet(self) -> dict:
        """Request fields that restrict engine-side sampling to a profile alphabet."""
        if self._allowed_aas is None:
            return {}
        return {"allowed_aas": sorted(self._allowed_aas),
                "min_entropy": 1.5 if self._min_entropy is None else self._min_entropy}

    def _post(self, payload: dict, retries: int = _RETRY_ATTEMPTS) -> dict:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            result = dispatch_task(
                ESM3_TASK_NAME,
                args=[{**payload, "parent_task_id": self._parent_task_id}],
                queue=self._task_queue, owner=self._owner, schedule_class="design")
            try:
                return await_result(result, timeout=ESM3_TASK_TIMEOUT_SECONDS)
            except (RuntimeError, TimeoutError) as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(_RETRY_DELAY_S * (attempt + 1))
        raise ConnectionError(
            f"ESM3 task did not complete after {retries + 1} attempts: {last_exc}")

    def propose(
        self,
        natural_pool: list[str],
        unnatural_pool: list[dict],
        elite_rows: list[dict],
        n: int,
        plddt_hint: float | None = None,
    ) -> list[tuple[str, list[dict], list[int], str]]:
        proposals: list[tuple[str, list[dict], list[int], str]] = []

        if elite_rows:
            n_mutate = max(1, n * 2 // 3)
            proposals.extend(self._mutate_from_elites(elite_rows, n_mutate))

        n_denovo = n - len(proposals)
        if n_denovo > 0:
            proposals.extend(self._denovo(n_denovo))

        proposals = _diversity_filter(
            proposals, threshold=0.85, excluded_aas=self._excluded_aas,
            fixed_prefix=self._fixed_prefix, fixed_suffix=self._fixed_suffix,
            cyclic=self._cyclic, profile_alphabet=self._allowed_aas is not None)

        self._generation += 1
        self._log(f"[esm3] gen {self._generation}: {len(proposals)} proposals "
                  f"(diversity-filtered)")
        return proposals[:n]

    def _denovo(self, n: int) -> list:
        gen = self._generation
        temperature = max(1.2 - 0.1 * gen, 0.8)
        if self.peptide_length:
            length_groups = [self.peptide_length]
        else:
            n_groups = max(1, min(4, n))
            length_groups = sorted({
                self._rng.randint(*self.len_range) for _ in range(n_groups)})
        per_group = max(1, n // len(length_groups))

        proposals: list[tuple[str, list, list, str]] = []
        for pep_len in length_groups:
            for _ in range(3):
                result = self._post({
                    "mode": "propose",
                    "receptor_sequence": self.receptor_sequence,
                    "peptide_length": pep_len,
                    "n_samples": max(per_group * 3, 48),
                    "n_keep": per_group,
                    "temperature": temperature,
                    "adapter_key": self.adapter_key,
                    "adapter_dir": str(self.adapter_dir),
                    "excluded_aas": sorted(self._excluded_aas),
                    **self._alphabet(),
                    **self._cond,
                })
                if result.get("ok") is False:
                    self._log(f"[esm3] propose rejected: {result.get('error')}")
                    break
                sequences = [
                    item for item in result.get("sequences", [])
                    if item.get("sequence") and len(item["sequence"]) >= 4
                ]
                if sequences:
                    proposals.extend(
                        (s["sequence"], [], [], f"denovo_gen{self._generation}")
                        for s in sequences)
                    break
                temperature += 0.2
        return proposals[:n]

    def _mutate_from_elites(self, elite_rows: list[dict], n: int) -> list:
        """BindCraft2 Semigreedy: p(position_to_mutate) ∝ (1 - pLDDT_i)."""
        elites = sorted(
            [e for e in elite_rows if e.get("sequence")],
            key=lambda e: -(
                e["composite_score"]
                if e.get("composite_score") is not None
                else (e.get("score") or 0)
            ),
        )
        if not elites:
            return []

        gen = self._generation
        if gen <= 2:
            k_choices, k_weights = [3, 4, 5], [0.4, 0.3, 0.3]
        elif gen <= 4:
            k_choices, k_weights = [2, 3, 4], [0.4, 0.4, 0.2]
        else:
            k_choices, k_weights = [1, 2, 3], [0.4, 0.4, 0.2]

        proposals = []
        for i in range(n):
            parent = elites[i % len(elites)]
            seq = parent.get("sequence", "")
            plddts = parent.get("plddts") or []
            if not seq or len(seq) < 4:
                continue
            pep_len = len(seq)

            if plddts and len(plddts) == pep_len:
                weights = [max(1.0 - float(p), 0.01) for p in plddts]
            else:
                weights = [1.0] * pep_len

            total = sum(weights)
            probs = [w / total for w in weights]
            k = self._rng.choices(k_choices, weights=k_weights)[0]
            k = min(k, pep_len)
            positions = sorted(_weighted_sample(range(pep_len), probs, k, self._rng))

            mutated = None
            try:
                result = self._post({
                    "mode": "refill",
                    "receptor_sequence": self.receptor_sequence,
                    "parent_sequence": seq,
                    "remask_positions": positions,
                    "temperature": 0.7 + 0.1 * self._rng.random(),
                    "adapter_key": self.adapter_key,
                    "adapter_dir": str(self.adapter_dir),
                    "excluded_aas": sorted(self._excluded_aas),
                    "fixed_prefix": self._fixed_prefix,
                    "fixed_suffix": self._fixed_suffix,
                    **self._alphabet(),
                    **self._cond,
                })
                if result.get("ok"):
                    mutated = result.get("sequence")
            except Exception as exc:
                self._log(f"[esm3] refill error: {exc}")

            variable = mutated or ""
            if self._fixed_prefix and variable.startswith(self._fixed_prefix):
                variable = variable[len(self._fixed_prefix):]
            if self._fixed_suffix and variable.endswith(self._fixed_suffix):
                variable = variable[:-len(self._fixed_suffix)]
            guarded = self._cyclic and self._allowed_aas is None
            junction = junction_pro_positions(len(seq)) if guarded else set()
            off_alphabet = (
                any(aa in variable for aa in self._excluded_aas)
                or (self._allowed_aas is not None
                    and any(aa not in self._allowed_aas for aa in variable)))
            if not mutated or off_alphabet or violates_junction_pro(mutated, guarded):
                chars = list(seq)
                AA = "".join(sorted(self._allowed_aas)) if self._allowed_aas else "ACDEFGHIKLMNPQRSTVWY"
                for pos in positions:
                    banned = set(self._excluded_aas)
                    if (pos + 1) in junction:
                        banned.add("P")
                    allowed = [a for a in AA
                               if a != chars[pos] and a not in banned]
                    if allowed:
                        chars[pos] = self._rng.choice(allowed)
                mutated = "".join(chars)

            group = f"mut_{parent.get('sequence', '')[:8]}_g{self._generation}"
            proposals.append((mutated, [], [], group))

        return proposals

    def pseudo_perplexity(self, sequence: str) -> float | None:
        try:
            result = self._post({
                "mode": "perplexity",
                "receptor_sequence": self.receptor_sequence,
                "peptide_sequence": sequence,
                **self._cond,
            })
            return float(result.get("perplexity", 10.0))
        except Exception as exc:
            self._log(f"[esm3] perplexity unavailable: {exc}")
            return None

    def learn(self, elite_rows: list[dict], all_rows: list[dict]):
        """GRPO with per-residue pLDDT credit; candidates below the chirality's pLDDT gate are damped."""
        from backend.runtime.design_constants import plddt_gate_for_chirality

        gate = plddt_gate_for_chirality(self._chirality)
        rollouts = []
        for r in all_rows:
            score = r.get("design_reward", r.get("composite_score"))
            if score is None:
                score = r.get("ipsae_dom")
            if r.get("sequence") and isinstance(score, (int, float)):
                plddts = r.get("plddts") or []
                if plddts:
                    mean_plddt = sum(plddts) / len(plddts) * 100
                    if mean_plddt < gate:
                        score = float(score) * (0.1 + 0.9 * mean_plddt / gate)
                rollouts.append({
                    "sequence": r["sequence"],
                    "reward": float(score),
                    "group": r.get("proposal_group", "default"),
                    "plddts": plddts,
                })
        if len(rollouts) < 2:
            return
        try:
            result = self._post({
                "mode": "learn",
                "receptor_sequence": self.receptor_sequence,
                "rollouts": rollouts,
                "adapter_key": self.adapter_key,
                "adapter_dir": str(self.adapter_dir),
                "new_adapter_dir": str(self.adapter_dir),
                **self._cond,
            })
            if result.get("ok"):
                self._log(f"[esm3] GRPO update → gen {self._generation}")
            else:
                self._log(f"[esm3] GRPO skipped: "
                          f"{result.get('skipped') or result.get('error') or '?'}")
        except Exception as exc:
            self._log(f"[esm3] GRPO failed (continuing): {exc}")

    def close(self):
        pass

    def __del__(self):
        self.close()
