from __future__ import annotations

import pytest

from backend.runtime import design_strategy, peptide_design_backend, peptide_oral
from backend.runtime.peptide_design_backend import run_peptide_design_backend

TARGET_YAML = "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: NLYIQWLKDGGPSSGRPPPS\n"
TARGET_STRUCTURE = [{"file_name": "target.pdb", "format": "pdb", "content_base64": "dGFyZ2V0"}]
ORAL = {"peptideOralDelivery": True, "peptideDesignMode": "cyclic"}
BICYCLIC = {**ORAL, "peptideDesignMode": "bicyclic"}
RFD4 = {"peptideProposerBackend": "rfd4"}


class ReachedStrategyConstruction(Exception):
    pass


@pytest.fixture
def strategy_arguments(monkeypatch):
    built = {}

    def build(*args, **kwargs):
        built.update(kwargs)
        raise ReachedStrategyConstruction()

    monkeypatch.setattr(peptide_design_backend, "_build_esm3_strategy", build)
    return built


def dispatch(tmp_path, template_inputs=None, **options):
    return run_peptide_design_backend(
        temp_dir=str(tmp_path), yaml_content=TARGET_YAML, output_archive_path=str(tmp_path / "out.zip"),
        backend="protenix2dock", predict_args={}, model_name=None, seed=1, options=options,
        target_chain_id="A", progress_path=None, custom_ccd_molecules=[], template_inputs=template_inputs)


def test_an_oral_run_is_a_cyclic_macrocycle_sampled_from_the_profile_alphabet(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **ORAL, peptideLengthMin=8, peptideLengthMax=25, peptideExcludedAAs=["F"])
    built = strategy_arguments
    assert (built["design_mode"], built["peptide_chirality"], built["allowed_aas"]) == ("cyclic", "l", "AVLIP")
    assert (built["length_lo"], built["length_hi"], built["binder_length"]) == (8, 12, 12)
    assert "".join(sorted(built["excluded_aas"])) == "CDEFGHKMNQRSTWY"


def test_an_oral_run_without_a_length_window_spans_the_whole_profile_range(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **ORAL)
    assert (strategy_arguments["length_lo"], strategy_arguments["length_hi"]) == (6, 12)


def test_a_fixed_oral_length_stays_inside_the_profile(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **ORAL, peptideBinderLength=9)
    assert (strategy_arguments["length_lo"], strategy_arguments["binder_length"]) == (None, 9)


def test_an_oral_bicyclic_run_keeps_its_topology_and_spans_eight_to_twelve(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **BICYCLIC, peptideLengthMin=8, peptideLengthMax=12)
    assert (strategy_arguments["design_mode"], strategy_arguments["allowed_aas"]) == ("bicyclic", "AVLFIP")
    assert (strategy_arguments["length_lo"], strategy_arguments["length_hi"], strategy_arguments["binder_length"]) == (8, 12, 12)


def test_an_oral_bicyclic_window_is_lifted_to_the_bicyclic_floor(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **BICYCLIC, peptideLengthMin=6, peptideLengthMax=9)
    assert (strategy_arguments["length_lo"], strategy_arguments["length_hi"]) == (8, 9)


@pytest.mark.parametrize("options, message", [
    ({"peptideOralDelivery": True, "peptideDesignMode": "linear"}, "不支持直链肽"),
    ({"peptideOralDelivery": "true", "peptideDesignMode": "cyclic", "peptideChirality": "d"}, "L 型肽"),
    ({**ORAL, "peptideUseInitialSequence": True, "peptideInitialSequence": ""}, "参考序列"),
    ({**ORAL, "peptideUseInitialSequence": True, "peptideInitialSequence": "AX"}, "参考序列"),
    ({**ORAL, "peptideLengthMin": 20, "peptideLengthMax": 25}, "有交集"),
    ({**BICYCLIC, "peptideLengthMin": 6, "peptideLengthMax": 7}, "8–12"),
    ({**ORAL, "peptideBinderLength": 15}, "须在 6–12"),
    ({**ORAL, "peptideExcludedAAs": list("AVLFIP")}, "可用残基为空"),
])
def test_requests_the_profile_cannot_honor_are_refused_up_front(
        tmp_path, strategy_arguments, options, message):
    with pytest.raises(ValueError, match=message):
        dispatch(tmp_path, **options)
    assert strategy_arguments == {}


def test_a_run_without_the_option_keeps_the_generic_proposer(tmp_path, strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, peptideDesignMode="cyclic")
    assert (strategy_arguments["allowed_aas"], strategy_arguments["length_lo"]) == (None, None)


@pytest.fixture
def rfd4_strategy_arguments(monkeypatch):
    built = {}

    def build(*args, **kwargs):
        built.update(kwargs)
        raise ReachedStrategyConstruction()

    monkeypatch.setattr(design_strategy.Rfd4Strategy, "__init__", build)
    return built


def test_an_rfd4_run_ranks_for_permeability_without_shaping_its_proposals(
        tmp_path, monkeypatch, rfd4_strategy_arguments):
    def shaped(*args, **kwargs):
        raise AssertionError("the permeability profile shaped an RFD4 proposal")

    for name in ("resolve_length", "seed_sequences", "allowed_residues", "assess"):
        monkeypatch.setattr(peptide_oral, name, shaped)
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **RFD4, **ORAL, peptideExcludedAAs=list("AVLFIP"),
                 peptideLengthMin=16, peptideLengthMax=16, template_inputs=TARGET_STRUCTURE)
    assert rfd4_strategy_arguments["design_mode"] == "cyclic"


def test_an_rfd4_run_ranks_for_solubility(tmp_path, rfd4_strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **RFD4, peptideSolubility=True, peptideOralDelivery=False,
                 peptideDesignMode="cyclic", template_inputs=TARGET_STRUCTURE)
    assert rfd4_strategy_arguments["design_mode"] == "cyclic"


def test_profile_limits_do_not_bind_a_proposer_that_only_ranks(tmp_path, rfd4_strategy_arguments):
    with pytest.raises(ReachedStrategyConstruction):
        dispatch(tmp_path, **RFD4, **BICYCLIC, peptideSequenceMask="AARFKVWW", peptideLengthMin=16,
                 peptideLengthMax=16, peptideUseInitialSequence=True, peptideInitialSequence="QMTWRFYRWWQILMGVFMF",
                 peptideExcludedAAs=list("AVLFIP"), template_inputs=TARGET_STRUCTURE)
    assert rfd4_strategy_arguments["design_mode"] == "bicyclic"


@pytest.mark.parametrize("options, message", [
    ({**RFD4, **ORAL, "peptideDesignMode": "linear"}, "不支持直链肽"),
    ({**RFD4, **ORAL, "peptideChirality": "d"}, "L 型肽"),
    ({**RFD4, "peptideSolubility": True, "peptideDesignMode": "linear"}, "cyclic or bicyclic"),
    ({**RFD4, **BICYCLIC, "peptideSequenceMask": "AARFKVWW", "peptideLengthMin": 12}, "最短长度"),
])
def test_objective_requests_no_proposer_can_honor_are_refused_up_front(
        tmp_path, rfd4_strategy_arguments, options, message):
    with pytest.raises(ValueError, match=message):
        dispatch(tmp_path, template_inputs=TARGET_STRUCTURE, **options)
    assert rfd4_strategy_arguments == {}


def test_a_strategy_follows_the_profile_when_its_engine_shapes_proposals():
    assert design_strategy.Esm3Strategy.follows_profile() is True
    assert design_strategy.Rfd4Strategy.follows_profile() is False


def test_oral_suitability_joins_the_elite_objectives_only_when_scored():
    row = {"interface_confidence": 0.5, "binder_confidence": 0.6, "pair_iptm_confidence": 0.4}
    assert len(peptide_design_backend._peptide_objectives(row)) == 4
    assert len(peptide_design_backend._peptide_objectives({**row, "oral_score": None})) == 4
    assert peptide_design_backend._peptide_objectives({**row, "composite_score": 0.6, "oral_score": 0.7}) == (0.6, 0.7)


def test_parent_selection_preserves_both_extremes_before_truncation():
    rows = [
        {"sequence": "ALALAL", "composite_score": 0.9, "oral_score": 0.2},
        {"sequence": "PAPAPA", "composite_score": 0.7, "oral_score": 0.6, "interface_confidence": 1.0},
        {"sequence": "VFVFVF", "composite_score": 0.8, "oral_score": 0.9},
    ]
    assert peptide_design_backend._select_nsga2_peptide_elites(rows, 2) == [rows[0], rows[2]]


def test_binding_and_oral_suitability_rank_a_pareto_front_ordered_by_binding():
    rows = [
        {"sequence": "AAAAAAAA", "composite_score": 0.30, "oral_score": 0.90},
        {"sequence": "CCCCCCCC", "composite_score": 0.90, "oral_score": 0.20},
        {"sequence": "DDDDDDDD", "composite_score": 0.60, "oral_score": 0.60},
        {"sequence": "EEEEEEEE", "composite_score": 0.55, "oral_score": 0.50},
    ]
    rows = peptide_design_backend._select_nsga2_peptide_elites(rows, len(rows))
    assert [(row["sequence"], row["pareto_rank"]) for row in rows] == [
        ("CCCCCCCC", 1), ("DDDDDDDD", 1), ("AAAAAAAA", 1), ("EEEEEEEE", 2)]


def test_the_hydrophobic_liability_is_not_raised_against_the_profile_composition():
    assert peptide_design_backend._peptide_sequence_liability_penalty("AVLFIPAV")["penalty"] > 0
    assert peptide_design_backend._peptide_sequence_liability_penalty(
        "AVLFIPAV", hydrophobic_penalty=False)["penalty"] == 0


def test_masks_and_references_are_carried_into_the_profile_alphabet():
    assert peptide_oral.mask_from_reference("KXCP") == "LXCP"
    seeds = peptide_oral.seed_sequences("AVLFIP", [6, 12], __import__("random").Random(3))
    assert len(seeds) == 2 and all(peptide_oral.assess(seed).compliant for seed in seeds)


def _oral_row(sequence, score, fraction, measurements=()):
    return {
        "sequence": sequence, "composite_score": score, "oral_score": score,
        "composition": {
            "balance": {"polar_fraction": fraction},
            "solubility": {
                "status": "measured",
                "observations": [
                    {"document": doc, "assay": assay, "ph": ph, "um": value}
                    for doc, assay, ph, value in measurements
                ],
            },
        },
    }


def test_polar_floor_keeps_a_tradeoff_without_rewarding_excess_polarity():
    rows = [_oral_row("AAAAAA", .9, .19), _oral_row("PPPPPP", .8, .214), _oral_row("LLLLLL", .7, .4)]
    assert peptide_design_backend._select_nsga2_peptide_elites(rows, 2) == rows[:2]
    assert [row["pareto_rank"] for row in rows] == [1, 1, 2]
    assert [row["pareto_third_value"] for row in rows] == [.19, .214, .214]


def test_shared_assays_take_priority_over_composition():
    rows = [
        _oral_row("AAAAAA", .9, .3, [("d", "a", 7.4, 10), ("d", "a", 7.4, 20), ("d", "b", 7.4, 500)]),
        _oral_row("PPPPPP", .6, .2, [("d", "a", 7.4, 70), ("d", "b", 7, 5)]),
    ]
    peptide_design_backend._select_nsga2_peptide_elites(rows, 2)
    assert [row["pareto_rank"] for row in rows] == [1, 1]
    assert [row["pareto_third_value"] for row in rows] == [15, 70]
    assert all(row["pareto_third_objective"] == "solubility_um_ph74" for row in rows)


@pytest.mark.parametrize("value", [("d", "b", 7.4, 90), ("x", "a", 7.4, 90), ("d", "a", 7, 90)])
def test_unmatched_measurements_and_missing_chemistry_apply_to_the_whole_pool(value):
    rows = [_oral_row("AAAAAA", .9, .3, [("d", "a", 7.4, 10)]), _oral_row("PPPPPP", .6, .2, [value])]
    peptide_design_backend._select_nsga2_peptide_elites(rows, 2)
    assert all(row["pareto_third_objective"] == "polar_floor" for row in rows)
    rows.append(_oral_row("LLLLLL", .1, None))
    peptide_design_backend._select_nsga2_peptide_elites(rows, 2)
    assert all(row["pareto_third_objective"] == "none" and row["pareto_third_value"] is None for row in rows)


@pytest.mark.parametrize("objectives,ranks", [
    (["binding", "permeability"], [1, 1, 2]),
    (["binding", "solubility"], [1, 2, 1]),
    (["binding", "permeability", "solubility"], [1, 1, 1]),
])
def test_selected_properties_control_dominance(objectives, ranks):
    rows = []
    for sequence, binding, permeability, carbon in [
        ("AAAAAA", .9, .5, 30), ("LLLLLL", .8, .8, 40), ("GGGGGG", .7, .4, 20)
    ]:
        row = _oral_row(sequence, binding, None)
        row.update(pareto_objectives=objectives, permeability_score=permeability)
        row["composition"]["balance"] = {"other_carbons": carbon, "polar_atoms": 10}
        rows.append(row)
    peptide_design_backend._select_nsga2_peptide_elites(rows, 3)
    assert [row["pareto_rank"] for row in rows] == ranks
    if "solubility" not in objectives:
        assert all("solubility_basis" not in row for row in rows)


def test_solubility_uses_one_scale_across_the_pool():
    rows = [_oral_row("AAAAAA", .9, .2, [("x", "a", 7.4, 1)]),
            _oral_row("GGGGGG", .8, .3, [("x", "a", 7.4, 10)])]
    for row in rows:
        row.update(pareto_objectives=["binding", "solubility"], oral_score=None)
        row["composition"]["balance"].update(other_carbons=30, polar_atoms=10)
    peptide_design_backend._select_nsga2_peptide_elites(rows, 2)
    assert [row["pareto_rank"] for row in rows] == [1, 1]
    assert [row["solubility_value"] for row in rows] == [1, 10]
    rows[1]["composition"]["solubility"] = {}
    peptide_design_backend._select_nsga2_peptide_elites(rows, 2)
    assert [row["pareto_rank"] for row in rows] == [1, 2]
    assert all(row["solubility_basis"] == "carbon_polar_ratio" for row in rows)
