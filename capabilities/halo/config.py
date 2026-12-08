"""Central configuration for HALO runs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class GeneratorConfig:
    d_model: int = 256
    n_layers: int = 4
    n_heads: int = 8
    dropout: float = 0.1
    max_epochs: int = 20
    batch_size: int = 256
    lr: float = 3e-4
    val_fraction: float = 0.05
    max_smiles_len: int = 128
    rl_batch_size: int = 512
    rl_epochs_per_round: int = 4
    rl_lr: float = 3e-5
    rl_algorithm: str = "grpo"
    rl_clip_eps: float = 0.2
    rl_kl_beta: float = 0.01
    rl_ent_coef: float = 0.003
    rl_use_replay: bool = True
    sigma: float = 8.0
    alpha_init: float = 0.98
    alpha_decay: float = 0.998
    alpha_min: float = 0.60
    kl_beta: float = 0.15
    replay_size: int = 4096


@dataclass
class SurrogateConfig:
    fp_bits: int = 2048
    fp_radius: int = 2
    hidden: tuple = (1024, 512)
    ensemble_size: int = 5
    dropout: float = 0.1
    epochs: int = 60
    batch_size: int = 128
    lr: float = 1e-3
    weight_decay: float = 1e-5


@dataclass
class OracleConfig:
    gpus: tuple = (1, 2, 3)
    score_batch_size: int = 24
    recycling_steps: int = 1
    affinity_recycling_steps: int = 1
    precision: str = "bf16-mixed"
    conformers_per_ligand: int = 4
    score_timeout_s: int = 3600


@dataclass
class LoopConfig:
    n_rounds: int = 12
    n_agent_samples: int = 384
    n_mmp_samples: int = 256
    n_random_mutants: int = 64
    oracle_budget_per_round: int = 48
    acquisition_kappa: float = 1.0
    exploit_fraction: float = 0.5
    human_every_rounds: int = 4
    human_topk: int = 12
    use_surrogate: bool = True
    use_agent: bool = True
    use_dpo: bool = True
    use_rnd_diversity: bool = True
    ims_bucket: int = 25
    unified_prior: bool = False
    use_human: bool = True
    pref_lambda_max: float = 0.30
    diversity_scaffold_limit: int = 3
    seed_similarity_band: tuple = (0.2, 0.9)
    keep_fragment_smiles: str = ""
    edit_atom_indices: tuple = ()
    reference_smiles: str = ""
    scaffold_hop_ratio: float = 0.0
    conservative_kappa: float = 0.3
    use_pose_gate: bool = True
    seed_ligands: tuple = ()


PRIOR_FILES = ("prior.pt", "agent.pt", "digit_bpe_tokens.json", "safe_bpe.json", "vocab.json", "model_meta.json")


@dataclass
class HaloConfig:
    target_name: str = "cdk8"
    run_dir: str = "runs/default"
    asset_dir: str = ""
    seed: int = 0
    generator: GeneratorConfig = field(default_factory=GeneratorConfig)
    surrogate: SurrogateConfig = field(default_factory=SurrogateConfig)
    oracle: OracleConfig = field(default_factory=OracleConfig)
    loop: LoopConfig = field(default_factory=LoopConfig)

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, default=list))

    @classmethod
    def load(cls, path: Path) -> "HaloConfig":
        data = json.loads(Path(path).read_text())

        def build(dc, payload):
            flds = {f.name for f in dc.__dataclass_fields__.values()}
            return dc(**{k: v for k, v in payload.items() if k in flds})

        cfg = build(cls, data)
        for name in ("generator", "surrogate", "oracle", "loop"):
            sub = getattr(cfg, name)
            if name in data:
                setattr(cfg, name, build(type(sub), data[name]))
        return cfg
