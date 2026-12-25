"""Engine capability matrix loader."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

MATRIX_PATH = Path(__file__).resolve().parents[2] / "configs" / "engine_capabilities.json"


def _load() -> dict:
    if not MATRIX_PATH.is_file():
        raise FileNotFoundError(
            f"引擎能力矩阵缺失: {MATRIX_PATH} — 部署不完整，拒绝启动")
    data = json.loads(MATRIX_PATH.read_text())
    engines = data.get("engines")
    if not engines:
        raise ValueError(f"引擎能力矩阵为空: {MATRIX_PATH}")
    return engines


ENGINES = _load()


def get_engine(backend: str, workflow: str | None = None) -> dict | None:
    engine = ENGINES.get(str(backend or "").strip().lower())
    if engine is None:
        return None
    override = (engine.get("workflow_overrides") or {}).get(workflow or "") or {}
    return {**engine, **override} if override else engine


def active_engine_ids() -> list[str]:
    return sorted(k for k, v in ENGINES.items() if v.get("status") == "active")


def engine_constraints(backend: str, workflow: str | None = None) -> frozenset[str]:
    engine = get_engine(backend, workflow)
    return frozenset(engine.get("constraints") or []) if engine else frozenset()


def engine_constraint_quality(backend: str, constraint: str, workflow: str | None = None) -> str | None:
    engine = get_engine(backend, workflow)
    if not engine:
        return None
    return (engine.get("constraints") or {}).get(constraint)


def engine_chirality(backend: str, workflow: str | None = None) -> frozenset[str]:
    engine = get_engine(backend, workflow)
    return frozenset(engine.get("chirality") or []) if engine else frozenset()


def engine_supports_chirality(backend: str, chirality: str, workflow: str | None = None) -> bool:
    return chirality in engine_chirality(backend, workflow)


def engine_features(backend: str, workflow: str | None = None) -> dict:
    return (get_engine(backend, workflow) or {}).get("features") or {}


def engine_supports_feature(backend: str, feature: str, workflow: str | None = None) -> bool:
    value = engine_features(backend, workflow).get(feature)
    if isinstance(value, str):
        return bool(value.strip()) and value.strip().lower() != "none"
    return bool(value)


def engine_modification_support(backend: str, workflow: str | None = None) -> dict:
    support = (get_engine(backend, workflow) or {}).get("modification_support") or {}
    return {
        "standard_ccd": bool(support.get("standard_ccd")),
        "custom_residue_upload": bool(support.get("custom_residue_upload")),
    }


def engine_features_by_workflow(backend: str) -> dict[str, dict]:
    engine = get_engine(backend) or {}
    return {workflow: engine_features(backend, workflow) for workflow in engine.get("workflows") or []}


def engine_constraints_by_workflow(backend: str) -> dict[str, dict]:
    engine = get_engine(backend) or {}
    return {workflow: get_engine(backend, workflow).get("constraints") or {}
            for workflow in engine.get("workflows") or []}


def engines_for_workflow(workflow: str) -> list[str]:
    return sorted(
        name for name, engine in ENGINES.items()
        if engine.get("status") == "active" and workflow in (engine.get("workflows") or []))


def engines_with_affinity(mode: str) -> list[str]:
    return [
        name for name in engines_for_workflow("lead_optimization")
        if engine_features(name, "lead_optimization").get("affinity") == mode
    ]


DESIGN_REQUIREMENTS = ("target_structure", "seed", "pocket", "length_window")
DESIGN_OBJECTIVES = ("shape", "rank")


def engine_design_requirements(backend: str, design_mode: str) -> tuple[str, ...]:
    engine = get_engine(backend, "peptide_design") or {}
    return tuple((engine.get("design_requirements") or {}).get(design_mode) or ())


def engine_design_objectives(backend: str) -> Optional[str]:
    return (get_engine(backend, "peptide_design") or {}).get("design_objectives")


DESIGN_ENGINES = ("protenix", "protenix2dock", "mol1", "alphafold3", "esmfold2", "esm3", "rfd4")
SCORER_ALIASES = {"protenix-2-dock": "protenix2dock", "mol-1": "mol1", "esm-fold-2": "esmfold2"}


def canonical_scorer(backend: str) -> str:
    name = str(backend or "").strip().lower()
    return SCORER_ALIASES.get(name, name)


def scoring_engines_for(design_mode: str) -> list[str]:
    return [
        name for name in DESIGN_ENGINES
        if design_mode in ((get_engine(name, "peptide_design") or {}).get("design_modes") or [])
        and "score" in ((get_engine(name, "peptide_design") or {}).get("peptide_roles") or [])
    ]


def design_mode_error(backend: str, design_mode: str) -> Optional[str]:
    if canonical_scorer(backend) in scoring_engines_for(design_mode):
        return None
    supported = ", ".join(scoring_engines_for(design_mode))
    return (f"{backend} does not score {design_mode} peptides; use one of: {supported}. "
            "Closing a ring needs the Protenix hard covalent constraint.")


def target_structure_error(backend: str, design_mode: str, template_inputs) -> Optional[str]:
    if "target_structure" not in engine_design_requirements(backend, design_mode) or template_inputs:
        return None
    return (f"{backend} design needs the target structure: upload it with template_files as PDB or mmCIF, "
            "or predict the target first and use that structure.")
