from __future__ import annotations

import math

import gemmi
import pytest

from backend.runtime import peptide_oral

N_H = peptide_oral.N_H_DISTANCE_A


def _residue(origin, acceptor_offset=(100.0, 0.0, 0.0), donor=True, hydrogen=True):
    n = origin
    return peptide_oral.Residue(n, (n[0], n[1], n[2] + N_H) if hydrogen else None,
                                tuple(n[axis] + acceptor_offset[axis] for axis in range(3)), donor)


def _ring(length=8, proline=5):
    residues = [_residue((50.0 * index, 0.0, 0.0)) for index in range(length)]
    if proline is not None:
        residues[proline] = peptide_oral.Residue(residues[proline].n, residues[proline].h, residues[proline].o, False)
    return residues


def _paired(residues, first, second, *, distance=2.9):
    residues[first] = _residue((0.0, 0.0, 0.0), acceptor_offset=(10.0, 0.0, 2.9))
    residues[second] = _residue((10.0, 0.0, 0.0), acceptor_offset=(-10.0, 0.0, distance))
    return residues


def _aimed(residues, donor, acceptor, *, distance=2.9, tilt_deg=0.0):
    tilt = math.radians(tilt_deg)
    residues[donor] = _residue((0.0, 0.0, 0.0))
    target = (distance * math.sin(tilt), 0.0, distance * math.cos(tilt))
    residues[acceptor] = peptide_oral.Residue((40.0, 0.0, 0.0), (40.0, 0.0, N_H), target, True)
    return residues


def test_the_profile_option_accepts_booleans_and_common_text_tokens():
    assert peptide_oral.requested({"peptideOralDelivery": True})
    assert peptide_oral.requested({"peptideOralDelivery": "true"})
    assert not peptide_oral.requested({"peptideOralDelivery": "off"})
    assert not peptide_oral.requested({})


def test_the_alphabet_is_the_hydrophobic_set_narrowed_by_user_exclusions():
    assert peptide_oral.allowed_residues() == "AVLFIP"
    assert peptide_oral.allowed_residues(["P", "F"]) == "AVLI"
    assert "".join(peptide_oral.excluded_residues()) == "CDEGHKMNQRSTWY"


def test_the_length_window_is_narrowed_to_the_profile_and_must_overlap_it():
    assert peptide_oral.length_window(None, None) == (6, 12)
    assert peptide_oral.length_window(8, 25) == (8, 12)
    assert peptide_oral.length_window(3, 7) == (6, 7)
    with pytest.raises(ValueError):
        peptide_oral.length_window(20, 25)
    assert peptide_oral.fixed_length(9) == 9
    with pytest.raises(ValueError):
        peptide_oral.fixed_length(15)
    assert (peptide_oral.min_length_for("cyclic"), peptide_oral.min_length_for("bicyclic")) == (6, 8)
    assert peptide_oral.length_window(3, 30, 8) == (8, 12)
    with pytest.raises(ValueError, match="8–12"):
        peptide_oral.length_window(6, 7, 8)


def test_the_hydrogen_bond_floor_grows_with_the_ring():
    assert [peptide_oral.min_backbone_hbonds(length) for length in range(6, 13)] == [1, 1, 2, 2, 3, 3, 3]
    assert (peptide_oral.ring_separation(0, 3, 6), peptide_oral.ring_separation(0, 2, 6),
            peptide_oral.ring_separation(0, 4, 7)) == (3, 2, 3)


def test_sequences_are_checked_against_length_alphabet_and_hydrophilicity():
    good = peptide_oral.assess("VLPLVLPL")
    assert (good.compliant, good.donor_count, good.aromatic_count, good.mean_hydropathy) == (True, 6, 0, 2.55)
    assert peptide_oral.assess("IIIIIIII").reasons == ("too_hydrophobic",)
    assert peptide_oral.assess("AVLF").reasons == ("length_out_of_range",)
    assert peptide_oral.assess("AVLGFLIP").reasons == ("residues_outside_alphabet",)
    assert peptide_oral.assess("CAVLACVLAPC").reasons == ("residues_outside_alphabet",)
    bicyclic = peptide_oral.assess("CAVLACVLAPC", cyclic=False)
    assert (bicyclic.compliant, bicyclic.donor_count, bicyclic.mean_hydropathy) == (True, 10, 2.482)


def test_a_reference_sequence_is_carried_into_the_alphabet_with_hydrophobic_stand_ins():
    assert peptide_oral.from_reference("AKLVFS") == "ALLVFA"
    assert peptide_oral.from_reference("KR") == "LLAAAA"
    assert peptide_oral.from_reference("KKKKKKKK") == "AALLLLLL"
    assert peptide_oral.from_reference("A" * 20) == "A" * 12
    assert peptide_oral.from_reference("AKLVFSWW", 6) == "ALLVFA"
    assert peptide_oral.from_reference("WY") == "FFAAAA"
    assert peptide_oral.from_reference("") == "AAAAAA"
    assert peptide_oral.from_reference("KR", 10) == "LLAAAAAAAA"
    assert peptide_oral.mask_from_reference("KXCP") == "LXCP"


def test_mutual_ring_hydrogen_bonds_are_paired_without_sharing_an_acceptor():
    bonds = peptide_oral.backbone_hbonds(_paired(_ring(), 0, 3))
    assert (bonds["residue_count"], bonds["donor_count"]) == (8, 7)
    assert bonds["bonds"] == [(0, 3), (3, 0)]
    assert bonds["unsatisfied"] == [1, 2, 4, 6, 7]


def test_one_acceptor_takes_one_donor():
    residues = _paired(_ring(), 0, 3)
    residues[1] = _residue((0.0, 0.0, 0.0))
    assert peptide_oral.backbone_hbonds(residues)["unsatisfied"] == [1, 2, 4, 6, 7]


def test_partners_inside_the_sequence_neighbourhood_are_ignored():
    residues = _ring(6, proline=None)
    assert peptide_oral.backbone_hbonds(_aimed(residues, 0, 2))["bonds"] == []
    assert peptide_oral.backbone_hbonds(_aimed(residues, 0, 3))["bonds"] == [(0, 3)]


def test_a_bicyclic_chain_counts_along_the_sequence_and_takes_its_open_amine_by_distance():
    across = _aimed(_ring(6, proline=None), 0, 5)
    assert peptide_oral.backbone_hbonds(across)["bonds"] == []
    assert peptide_oral.backbone_hbonds(across, cyclic=False)["bonds"] == [(0, 5)]
    amine = _aimed(_ring(6, proline=None), 0, 2)
    amine[0] = _residue((0.0, 0.0, 0.0), hydrogen=False)
    assert peptide_oral.backbone_hbonds(amine, cyclic=False)["bonds"] == []
    assert peptide_oral.backbone_hbonds(_aimed(amine, 0, 3), cyclic=False)["bonds"] == [(0, 3)]
    tilted = _aimed(amine, 0, 3, tilt_deg=80.0)
    assert peptide_oral.backbone_hbonds(tilted, cyclic=False)["bonds"] == []
    tilted[0] = _residue((0.0, 0.0, 0.0), hydrogen=False)
    assert peptide_oral.backbone_hbonds(tilted, cyclic=False)["bonds"] == [(0, 3)]


def test_a_bond_needs_the_distance_and_the_amide_direction():
    residues = _ring(6, proline=None)
    assert peptide_oral.backbone_hbonds(_aimed(residues, 0, 3, distance=3.6))["bonds"] == []
    assert peptide_oral.backbone_hbonds(_aimed(residues, 0, 3, tilt_deg=50.0))["bonds"] == []
    assert peptide_oral.backbone_hbonds(_aimed(residues, 0, 3, tilt_deg=40.0))["bonds"] == [(0, 3)]


def test_a_bicyclic_request_needs_room_around_its_fixed_seed_and_an_overlapping_window():
    base = {"peptideOralDelivery": True, "peptideDesignMode": "bicyclic",
            "peptideLengthMin": 8, "peptideLengthMax": 12, "peptideSequenceMask": "X" * 12}
    assert peptide_oral.request_error(base, "bicyclic", "l", "esm3") is None
    seeded = {**base, "peptideSequenceMask": "XXXXXXXXAVLF"}
    assert peptide_oral.request_error(seeded, "bicyclic", "l", "esm3") == (
        "双环渗透性设计的最短长度须不小于固定残基数 + 7（4 + 7 = 11），当前 Min=8。")
    assert peptide_oral.request_error({**seeded, "peptideLengthMin": 11}, "bicyclic", "l", "esm3") is None
    assert peptide_oral.request_error({**base, "peptideLengthMin": 6, "peptideLengthMax": 7},
                                      "bicyclic", "l", "esm3") == "渗透性模式的肽长度窗口须与 8–12 有交集，当前为 6–7。"
    assert peptide_oral.request_error(
        {"peptideOralDelivery": True, "peptideDesignMode": "linear"}, "linear", "l", "esm3") == (
        "渗透性模式支持头尾环化（cyclic）与双环（bicyclic）肽，不支持直链肽。")
    pinned = {**base, "peptideFixedModifications": [{"position": 2, "ccd": "NLE"}]}
    assert peptide_oral.request_error(pinned, "cyclic", "l", "esm3") is None
    for position in (0, 2, 9, 1.5, True):
        invalid = {**base, "peptideFixedModifications": [*pinned["peptideFixedModifications"], {"position": position, "ccd": "AIB"}]}
        assert peptide_oral.request_error(invalid, "cyclic", "l", "esm3")
    assert peptide_oral.request_error({**base, "peptideFixedModifications": []}, "cyclic", "l", "esm3") is None


def test_the_score_rewards_satisfied_amides_hydrogen_bonds_and_small_size():
    full = {"donor_count": 4, "bonds": [(0, 3), (1, 4), (2, 5), (3, 0)], "unsatisfied": []}
    empty = {"donor_count": 4, "bonds": [], "unsatisfied": [0, 1, 2, 3]}
    assert peptide_oral.score(6, full) == pytest.approx(1.0)
    assert peptide_oral.score(6, empty) == pytest.approx(0.20)
    assert peptide_oral.score(12, full) == pytest.approx(0.80)
    assert peptide_oral.score(10, {"donor_count": 4, "bonds": [(0, 3), (1, 4)], "unsatisfied": [2, 3]}) == pytest.approx(
        0.55 * 0.5 + 0.25 * 2 / 3 + 0.20 / 3, abs=1e-4)


def _write_structure(path, residues, sequence, cysteines=()):
    structure = gemmi.Structure()
    model = gemmi.Model("1")
    chain = gemmi.Chain("B")
    for index, (residue, letter) in enumerate(zip(residues, sequence), start=1):
        following = residues[index % len(residues)].n
        entry = gemmi.Residue()
        name = "CYS" if index - 1 in cysteines else "PRO" if letter == "P" else "ALA"
        entry.name, entry.seqid = name, gemmi.SeqId(str(index), " ")
        for name, point in (("N", residue.n),
                            ("CA", (residue.n[0] + 1.0, residue.n[1], residue.n[2] - 1.0)),
                            ("C", (following[0] - 1.0, following[1], following[2] - 1.0)),
                            ("O", residue.o)):
            atom = gemmi.Atom()
            atom.name, atom.element, atom.pos = name, gemmi.Element(name[0]), gemmi.Position(*point)
            entry.add_atom(atom)
        chain.add_residue(entry)
    model.add_chain(chain)
    structure.add_model(model)
    structure.make_mmcif_document().write_file(str(path))


def test_the_peptide_chain_is_read_from_its_chain_in_a_structure_file(tmp_path):
    residues = _paired(_ring(), 0, 3)
    path = tmp_path / "model.cif"
    _write_structure(path, residues, "AAAAAPAA")

    assert peptide_oral.structure_backbone_hbonds(path, "AAAAAPAA", "B") == {
        "residue_count": 8, "donor_count": 7, "bonds": [(0, 3), (3, 0)], "unsatisfied": [1, 2, 4, 6, 7]}
    assert peptide_oral.structure_backbone_hbonds(path, "AAAAAPAA", "A") is None
    assert peptide_oral.structure_backbone_hbonds(path, "AAAAAPAA", "B")["bonds"] == [(0, 3), (3, 0)]
    substituted = peptide_oral.structure_backbone_hbonds(path, "AAAAAPAA", "B", donors={0: False})
    assert substituted["donor_count"] == 6
    assert substituted["bonds"] == [(3, 0)]
    report = peptide_oral.candidate_report("AAAAAPAA", path, chain_id="B")
    assert (report["backbone_hbonds"], report["unsatisfied_nh"], report["min_backbone_hbonds"]) == (2, 5, 2)
    assert report["score"] == pytest.approx(peptide_oral.score(8, {
        "donor_count": 7, "bonds": [(0, 3), (3, 0)], "unsatisfied": [1, 2, 4, 6, 7]}))


def test_the_bicyclic_chain_is_read_by_its_chain_with_its_cysteines(tmp_path):
    sequence = "CAAAACAAPC"
    path = tmp_path / "bicyclic.cif"
    _write_structure(path, _aimed(_ring(10, proline=8), 0, 8), sequence, cysteines=(0, 5, 9))

    bonds = peptide_oral.structure_backbone_hbonds(path, sequence, "B", cyclic=False)
    assert (bonds["residue_count"], bonds["donor_count"], bonds["bonds"]) == (10, 9, [(0, 8)])
    assert peptide_oral.structure_backbone_hbonds(path, sequence, "B")["bonds"] == []
    assert peptide_oral.structure_backbone_hbonds(path, sequence[:-1], "B") is None
    assert peptide_oral.candidate_report(sequence, path, chain_id="B", cyclic=False)["backbone_hbonds"] == 1
    assert peptide_oral.candidate_report(sequence, path, chain_id="B") is None


def test_candidates_outside_the_profile_have_no_report_and_structureless_reports_score_zero():
    assert peptide_oral.candidate_report("AKLVFS") is None
    report = peptide_oral.candidate_report("VLPLVLPL")
    assert (report["score"], report["mean_hydropathy"], report["min_backbone_hbonds"]) == (0.0, 2.55, 2)
    assert "backbone_hbonds" not in report


def test_permeability_uses_adjusted_counts_and_caps_carbon_credit():
    def value(carbon, rings):
        return peptide_oral.permeability_score({
            "balance": {"other_carbons": carbon, "polar_atoms": 10}, "aromatic_rings": rings,
        }, version=1)

    assert value(30, 0) == .75
    assert value(30, 1) == pytest.approx(30 / 41, abs=1e-6)
    assert value(40, 0) == value(80, 0) == .786
    assert value(40, 1) == value(80, 1) < .786
    with pytest.raises(ValueError):
        value(0, 0)


def test_permeability_window_and_descriptor_validation():
    composition = {"balance": {"polar_atoms": 12}, "heavy_atoms": 60, "ring_count": 2, "clogp": 3}
    score = peptide_oral.permeability_score
    assert score(composition) == pytest.approx(0.5 - 1 / 60, abs=1e-6)
    assert score(dict(composition, clogp=2)) == score(dict(composition, clogp=4)) < score(composition)
    assert score(dict(composition, ring_count=3)) < score(composition)
    assert score(dict(composition, balance={"polar_atoms": 13})) < score(composition)
    for invalid in ({"heavy_atoms": 0}, {"ring_count": -1}, {"clogp": float("nan")}):
        with pytest.raises(ValueError):
            score({**composition, **invalid})
    with pytest.raises(ValueError):
        score(composition, version=3)
