"""Engine capability matrix loader.

Single source of truth: configs/engine_capabilities.json at the repo root.
Frontend imports the same file; this module is the backend reader. The file
must exist — a missing matrix is a deployment error, not a fallback case.
"""
from __future__ import annotations

import json
from pathlib import Path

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


def get_engine(backend: str) -> dict | None:
    return ENGINES.get(str(backend or "").strip().lower())


def active_engine_ids() -> list[str]:
    return sorted(k for k, v in ENGINES.items() if v.get("status") == "active")


def engine_constraints(backend: str) -> frozenset[str]:
    engine = get_engine(backend)
    return frozenset(engine.get("constraints") or []) if engine else frozenset()


def engine_constraint_quality(backend: str, constraint: str) -> str | None:
    engine = get_engine(backend)
    if not engine:
        return None
    return (engine.get("constraints") or {}).get(constraint)


def engine_chirality(backend: str) -> frozenset[str]:
    engine = get_engine(backend)
    return frozenset(engine.get("chirality") or []) if engine else frozenset()


def engine_supports_chirality(backend: str, chirality: str) -> bool:
    return chirality in engine_chirality(backend)


def engine_features(backend: str) -> dict:
    return (get_engine(backend) or {}).get("features") or {}


def engine_supports_feature(backend: str, feature: str) -> bool:
    return bool(engine_features(backend).get(feature))


def engine_modification_support(backend: str) -> dict:
    engine = get_engine(backend)
    support = (engine or {}).get("modification_support") or {}
    return {
        "standard_ccd": bool(support.get("standard_ccd")),
        "custom_residue_upload": bool(support.get("custom_residue_upload")),
    }


def engines_for_workflow(workflow: str) -> list[str]:
    return sorted(
        name for name, engine in ENGINES.items()
        if engine.get("status") == "active" and workflow in (engine.get("workflows") or []))


def engines_with_affinity(mode: str) -> list[str]:
    return [name for name in engines_for_workflow("lead_optimization") if engine_features(name)["affinity"] == mode]
