"""引擎能力矩阵测试：schema 与前端引用的引擎 id 覆盖。"""
from __future__ import annotations

import pytest

from backend.core.engine_capabilities import ENGINES, active_engine_ids

REQUIRED_FEATURES = {"pocket", "custom_ccd", "msa", "ncaa", "cyclic", "template", "affinity"}
VALID_STATUSES = {"active", "deprecated"}
VALID_WORKFLOWS = {"prediction", "peptide_design", "virtual_screening", "lead_optimization"}


def test_matrix_schema():
    for engine_id, engine in ENGINES.items():
        assert engine["status"] in VALID_STATUSES, engine_id
        assert set(engine["features"]) == REQUIRED_FEATURES, engine_id
        for wf in engine["workflows"]:
            assert wf in VALID_WORKFLOWS, f"{engine_id}: 未知 workflow {wf}"
        for ch in engine["chirality"]:
            assert ch in ("l", "d"), f"{engine_id}: 非法手性 {ch}"


def test_active_engines_cover_frontend_options():
    # 前端下拉引用的引擎 id 必须都是 active（或 deprecated 但显式隐藏）
    active = set(active_engine_ids())
    for engine_id in ("protenix2dock", "mol1", "rfd4", "protenix", "boltz", "alphafold3"):
        assert engine_id in active, engine_id


def test_the_matrix_must_agree_with_the_backends(monkeypatch):
    from backend.core import engine_capabilities
    from backend.runtime.backends import _validate_matrix

    _validate_matrix()
    monkeypatch.setitem(engine_capabilities.ENGINES["mol1"]["features"], "msa", False)
    with pytest.raises(ValueError, match="mol1.msa"):
        _validate_matrix()


def test_workflow_overrides_narrow_an_engine_for_one_workflow_only(monkeypatch):
    from backend.core import engine_capabilities
    from backend.core.engine_capabilities import (
        engine_constraints,
        engine_features,
        engine_modification_support,
        engine_supports_feature,
    )

    monkeypatch.setitem(engine_capabilities.ENGINES["mol1"], "workflow_overrides", {
        "prediction": {
            "constraints": {"bond": "hard"},
            "features": {**engine_features("mol1"), "pocket": False},
            "modification_support": {"standard_ccd": False, "custom_residue_upload": False},
        }})

    assert engine_constraints("mol1", "prediction") == {"bond"}
    assert engine_constraints("mol1") == engine_constraints("mol1", "peptide_design")
    assert "pocket" in engine_constraints("mol1", "peptide_design")
    assert engine_supports_feature("mol1", "pocket", "prediction") is False
    assert engine_supports_feature("mol1", "pocket", "peptide_design") is True
    assert engine_features("mol1", "prediction")["msa"] is engine_features("mol1")["msa"]
    assert engine_modification_support("mol1", "prediction") == {"standard_ccd": False, "custom_residue_upload": False}
    assert engine_modification_support("mol1", "peptide_design")["standard_ccd"] is True
    assert engine_features("protenix", "prediction") == engine_features("protenix")
    assert engine_features("protenix2dock") == engine_features("protenix")
    assert engine_constraints("protenix2dock") == engine_constraints("protenix")


def test_affinity_none_is_not_treated_as_supported():
    from backend.core.engine_capabilities import engine_supports_feature

    assert engine_supports_feature("mol1", "affinity") is False
    assert engine_supports_feature("esmfold2", "affinity") is False
    assert engine_supports_feature("boltz", "affinity") is True
    assert engine_supports_feature("protenix", "affinity") is True


def test_protenix2dock_worker_queue_maps_to_protenix_host():
    from backend.core import config
    from backend.scheduling.capability_router import build_worker_queue_list

    queues = build_worker_queue_list(
        config_module=config,
        worker_type="gpu",
        raw_capabilities="protenix2dock",
    )
    assert queues == ["cap.protenix.high", "cap.protenix.default"]

