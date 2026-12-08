"""Per-step GRPO for masked-LM policies: per-step ratios on the recorded trajectory"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import torch
import torch.nn.functional as F


@dataclass
class MaskedGRPOConfig:
    lr: float = 5e-6
    clip_low: float = 0.2
    clip_high: float = 0.28
    beta_kl: float = 0.04
    kl_target: float = 0.02
    kl_bounds: tuple = (0.004, 0.4)
    entropy_coef: float = 0.003
    max_pep_len: int = 25
    grad_clip: float = 1.0
    inner_updates: int = 4
    micro_batch: int = 4
    event_chunk: int = 8


@dataclass
class Rollout:
    """One scored trajectory for the updater."""
    states: list = field(default_factory=list)
    revealed: list = field(default_factory=list)
    old_logprob: list = field(default_factory=list)
    temps: list = field(default_factory=list)
    rewards: tuple = (0.0,)
    group: str = ""
    credit: list = field(default_factory=list)
    pep_start: int = 0
    ss8: object = None

    def __len__(self):
        return len(self.revealed)

    def token_weight(self, pos: int) -> float:
        """Credit multiplier for the token revealed at absolute ``pos``."""
        if not len(self.credit):
            return 1.0
        j = pos - self.pep_start
        if j < 0 or j >= len(self.credit):
            raise ValueError(
                f"revealed position {pos} outside the peptide span "
                f"[{self.pep_start}, {self.pep_start + len(self.credit)}) "
                "-- credit/pep_start misalignment")
        return float(self.credit[j])


class MaskedGRPOUpdater:
    def __init__(self, policy, config: Optional[MaskedGRPOConfig] = None):
        self.policy = policy
        self.cfg = config or MaskedGRPOConfig()
        self.opt = torch.optim.AdamW(
            policy.adapter_parameters(),
            lr=self.cfg.lr, betas=(0.9, 0.99), weight_decay=0.1)
        self._beta = self.cfg.beta_kl
        self.stats: dict = {}

    def _group_advantage(self, rewards: list[float]) -> list[float]:
        """Dr.GRPO: mean-center only."""
        m = sum(rewards) / len(rewards)
        return [r - m for r in rewards]

    def _adjust_beta(self, mean_kl: float):
        """Deadband controller: x2 above 2x target, x0.5 below half."""
        if mean_kl > 2 * self.cfg.kl_target:
            self._beta = min(self._beta * 2.0, self.cfg.kl_bounds[1])
        elif mean_kl < 0.5 * self.cfg.kl_target:
            self._beta = max(self._beta * 0.5, self.cfg.kl_bounds[0])

    def update(self, rollouts: list[Rollout], log=print) -> dict:
        """One GRPO update over a generation's scored rollouts."""
        live = [r for r in rollouts if len(r.revealed) > 0
                and len(r.rewards) >= 2]
        if len(live) < 4:
            return {"skipped": "fewer than 4 scored rollouts "
                    f"(rewards with <2 dimensions carry no signal)"}

        groups: dict[str, list[int]] = {}
        for i, r in enumerate(live):
            groups.setdefault(r.group, []).append(i)
        n_dim = len(live[0].rewards)
        adv = [0.0] * len(live)
        for d in range(n_dim):
            for idxs in groups.values():
                r_d = [live[i].rewards[d] for i in idxs]
                if all(abs(x - r_d[0]) < 1e-9 for x in r_d):
                    continue
                for i, a in zip(idxs, self._group_advantage(r_d)):
                    adv[i] += a / n_dim

        stats = {"loss": 0.0, "kl": 0.0, "entropy": 0.0,
                 "clip_frac": 0.0, "beta": self._beta,
                 "groups": len(groups), "rollouts": len(live)}
        self.policy.model.train()
        norm = self.cfg.max_pep_len * max(1, self.cfg.micro_batch)
        n_backward = 0
        for _ in range(self.cfg.inner_updates):
            perm = torch.randperm(len(live)).tolist()
            for b0 in range(0, len(live), self.cfg.micro_batch):
                chunk = [live[i] for i in perm[b0:b0 + self.cfg.micro_batch]]
                chunk_adv = [adv[i] for i in perm[b0:b0 + self.cfg.micro_batch]]
                events = self._flatten_events(chunk, chunk_adv)
                if not events:
                    continue
                for ev_chunk in self._chunks(events, self.cfg.event_chunk):
                    loss, kl_sum, ent_sum, clipped, toks = self._chunk_loss(
                        ev_chunk)
                    (loss / norm).backward()
                    torch.nn.utils.clip_grad_norm_(
                        self.policy.adapter_parameters(), self.cfg.grad_clip)
                    stats["loss"] += float(loss) / norm
                    stats["kl"] += kl_sum / toks
                    stats["entropy"] += ent_sum / toks
                    stats["clip_frac"] += clipped / toks
                    n_backward += 1
                self.opt.step()
                self.opt.zero_grad(set_to_none=True)
        self.policy.model.eval()
        if n_backward:
            for k in ("loss", "kl", "entropy", "clip_frac"):
                stats[k] /= n_backward
        if n_backward:
            self._adjust_beta(stats["kl"])
        stats["beta"] = self._beta
        self.stats = stats
        log(f"[masked-grpo] {stats}")
        return stats

    @staticmethod
    def _flatten_events(chunk, advs):
        """Per-token events with credit-weighted advantage."""
        events = []
        for r, a in zip(chunk, advs):
            if abs(a) < 1e-9:
                continue
            temps = r.temps or [1.0] * len(r.revealed)
            raw = [r.token_weight(pos) for pos, _ in r.revealed]
            weights = [w if a < 0 else (1.0 - w) for w in raw]
            mean_w = sum(weights) / len(weights) if weights else 0.0
            weights = ([w / mean_w for w in weights] if mean_w > 1e-6
                       else [1.0] * len(weights))
            for state, (pos, tok), old_lp, t_s, w in zip(
                    r.states, r.revealed, r.old_logprob, temps, weights):
                events.append((state, pos, tok, old_lp, t_s, a * w, r.ss8))
        return events

    @staticmethod
    def _chunks(events, size):
        for i in range(0, len(events), size):
            yield events[i:i + size]

    def _chunk_loss(self, events: list):
        """PPO-clip surrogate + k3 KL + entropy over ONE event chunk, batched into a single policy forward and a single adapter-disabled reference forward."""
        pol = self.policy.model
        device = self.policy.device
        batch = torch.stack([ev[0].to(device) for ev in events])
        ss8_src = events[0][6]
        ss8_batch = (torch.stack([ev[6].to(device) for ev in events])
                     if ss8_src is not None else None)
        pos_t = torch.tensor([ev[1] for ev in events], device=device)
        tok_t = torch.tensor([ev[2] for ev in events], device=device)
        old_t = torch.tensor([ev[3] for ev in events], device=device,
                             dtype=torch.float32)
        temp_t = torch.tensor([ev[4] for ev in events], device=device,
                              dtype=torch.float32).clamp_min(1e-3)
        adv_t = torch.tensor([ev[5] for ev in events], device=device,
                             dtype=torch.float32)

        aa = torch.tensor(self.policy.aa_ids, device=device)

        def _tempered_gather(logits):
            """logits [E, L, V] -> per-event tempered logprob at
            (pos, token) plus the tempered AA-restricted distribution."""
            raw = logits.gather(
                1, pos_t.view(-1, 1, 1).expand(-1, 1, logits.shape[-1])
            ).squeeze(1)
            keep = torch.full_like(raw, float("-inf"))
            keep[:, aa] = raw[:, aa]
            tempered = keep / temp_t.view(-1, 1)
            lp = F.log_softmax(tempered, dim=-1)
            return lp.gather(1, tok_t.view(-1, 1)).squeeze(1), lp

        with torch.autocast("cuda", dtype=self.policy.dtype):
            out = pol(sequence_tokens=batch, ss8_tokens=ss8_batch)
        new_lp, ev_logp = _tempered_gather(out.sequence_logits.float())

        rho = torch.exp((new_lp - old_t).clamp(-8.0, 8.0))
        lo, hi = 1 - self.cfg.clip_low, 1 + self.cfg.clip_high
        surr = torch.minimum(rho * adv_t, rho.clamp(lo, hi) * adv_t)
        clipped = int(((rho < lo) | (rho > hi)).sum().item())

        kl_term = torch.zeros_like(surr)
        kl_sum = 0.0
        if self._beta > 0:
            with pol.disable_adapter(), torch.no_grad(), \
                    torch.autocast("cuda", dtype=self.policy.dtype):
                ref_out = pol(sequence_tokens=batch, ss8_tokens=ss8_batch)
            _, ref_full = _tempered_gather(ref_out.sequence_logits.float())
            ref_lp = ref_full.gather(1, tok_t.view(-1, 1)).squeeze(1)
            d = ref_lp - new_lp
            kl_term = torch.exp(d) - d - 1.0
            kl_sum = float(kl_term.sum().item())

        lp_aa = ev_logp[:, aa]
        entropy = -(lp_aa.exp() * lp_aa).sum(dim=-1)
        ent_sum = float(entropy.sum().item())

        loss = (-surr.sum() + self._beta * kl_term.sum()
                - self.cfg.entropy_coef * entropy.sum())
        return loss, kl_sum, ent_sum, clipped, len(events)
