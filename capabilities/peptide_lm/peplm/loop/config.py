"""Closed-loop configuration (dataclass, CLI-overridable)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LoopConfig:
    n_rounds: int = 8
    n_agent: int = 32
    n_edit: int = 24
    n_mut: int = 16
    oracle_budget: int = 16
    len_range: tuple = (8, 25)
    ncaa_range: tuple = (0, 6)
    cyclic: bool = False
    dev_floor: float = 0.35
    temperature: float = 1.0
    rl_lr: float = 3e-5
    rl_epochs: int = 2
    kl_beta: float = 0.02
    use_surrogate: bool = True
    acquisition_kappa: float = 0.35
    exploit_fraction: float = 0.6
    elite_size: int = 12
    seed: int = 0
    device: str = "cuda"
    gpus: tuple = (0, 1, 2, 3)
    anchor_seed: bool = False
    design_mode: str = "linear"
    cys_positions: tuple = ()
    cys_layout: dict | None = None
    allow_extra_cys: bool = False
    linker_ccd: str = "SEZ"
    bicyclic_layout: str = "first_last"
    user_residues: tuple = ()
    ncaa_pool: tuple = ()
    fixed_residues: tuple = ()
    best_metric: str = "composite"
    ncaa_decode_bias: float = 0.5
    consistency_topk: int = 8
