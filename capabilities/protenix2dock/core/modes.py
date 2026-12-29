"""protenix2dock mode configurations."""

from __future__ import annotations

SCORE_MODE = "score"
POSE_MODE = "pose"
REFINE_MODE = "refine"
INTERFACE_MODE = "interface"
DOCK_MODE = "dock"
FIXED_MODE = "fixed"
FIT_MODE = "fit"
PEPTIDE_DOCKING_MODES = (FIXED_MODE, FIT_MODE)

SUPPORTED_MODES = (SCORE_MODE, POSE_MODE, REFINE_MODE, INTERFACE_MODE, DOCK_MODE, *PEPTIDE_DOCKING_MODES)

MODE_DESCRIPTIONS = {
    SCORE_MODE: "confidence scoring of an input pose (no diffusion)",
    POSE_MODE: "refinement keeping the input pose close",
    REFINE_MODE: "general flexible refinement",
    INTERFACE_MODE: "interface-focused flexible refinement",
    DOCK_MODE: "flexible docking from SMILES (no external docking software needed)",
    FIXED_MODE: "dock a peptide with a fixed receptor",
    FIT_MODE: "dock a D-peptide with a flexible native receptor",
}

MODE_CONFIGS: dict[str, dict[str, object]] = {
    SCORE_MODE: {
        "name": "score_default",
        "sigma_max": 0.0,
        "sampling_steps": 0,
        "diffusion_samples": 1,
    },
    POSE_MODE: {
        "name": "pose_default",
        "sigma_max": 0.02,
        "sampling_steps": 8,
        "diffusion_samples": 5,
    },
    REFINE_MODE: {
        "name": "refine_default",
        "sigma_max": 0.03,
        "sampling_steps": 10,
        "diffusion_samples": 5,
    },
    INTERFACE_MODE: {
        "name": "interface_default",
        "sigma_max": 0.04,
        "sampling_steps": 12,
        "diffusion_samples": 5,
    },
    DOCK_MODE: {
        "name": "dock_default",
        "sigma_max": 160.0,
        "sampling_steps": 200,
        "diffusion_samples": 5,
    },
    **{
        mode: {
            "name": f"peptide_{mode}",
            "sigma_max": 0.05,
            "sampling_steps": 12,
            "diffusion_samples": 5,
        }
        for mode in PEPTIDE_DOCKING_MODES
    },
}

SCAFFOLD_CONFIG: dict[str, object] = {
    "name": "protenix_scaffold",
    "sigma_max": 160.0,
    "sampling_steps": 200,
    "diffusion_samples": 5,
}


def built_in_config(mode_name: str, *, blind: bool = False) -> dict[str, object]:
    if blind and mode_name in PEPTIDE_DOCKING_MODES:
        return {**MODE_CONFIGS[mode_name], "sigma_max": 160.0, "sampling_steps": 200}
    try:
        return MODE_CONFIGS[mode_name]
    except KeyError as exc:
        raise ValueError(f"Unsupported protenix2dock mode {mode_name!r}.") from exc
