"""退化序列检测(peplm.sequence_quality)与提案器批次过滤。"""
from __future__ import annotations

import sys
from pathlib import Path

import gemmi
import pytest
from Bio.SeqUtils import seq3

REPO_ROOT = Path(__file__).resolve().parents[2]
PEPLM_ROOT = REPO_ROOT / "capabilities" / "peptide_lm"
for p in (str(REPO_ROOT), str(PEPLM_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from peplm import sequence_quality as sq  # noqa: E402
from peplm.integrate.esm3_proposer import _diversity_filter  # noqa: E402


class TestDegeneracyFlags:
    @pytest.mark.parametrize("seq,flag_substr", [
        ("AQAQAQAQ", "period_2"),
        ("ARVLARVL", "period_4"),
        ("AEKAAKAA", "period_3"),
        ("RKAKKKKR", "homopolymer_run_4"),
        ("LQQQQRQQ", "homopolymer_run_4"),
        ("AABBAABB", "2_residue_window"),
    ])
    def test_flagged(self, seq, flag_substr):
        flags = sq.degeneracy_flags(seq)
        assert flags, f"{seq} 应被标记"
        assert any(flag_substr in f for f in flags), (seq, flags)

    @pytest.mark.parametrize("seq", [
        "RGERARRL",
        "CREEECRGERARRLC",
        "CREEEC",
        "LAKDSSRL",
        "SYNTFLLL",
        "KYVIDDDL",
        "EVQLKKAI",
        "LMEKYLNS",
    ])
    def test_clean(self, seq):
        assert sq.degeneracy_flags(seq) == [], (seq, sq.degeneracy_flags(seq))

    def test_empty_sequence(self):
        assert sq.degeneracy_flags("") == []

    def test_short_periodic_motif_not_flagged(self):
        assert sq.degeneracy_flags("LAQAQGS") == []

    @pytest.mark.parametrize("seq", [
        "CREEECESEEFRELC",
        "CREEECAEEEFRELC",
        "CREEECLMEKYLNSC",
    ])
    def test_fixed_prefix_not_counted(self, seq):
        assert sq.degeneracy_flags(seq) == [], (seq, sq.degeneracy_flags(seq))

    def test_prefix_strip_keeps_period_detection(self):
        assert any("period_2" in f
                   for f in sq.degeneracy_flags("CREEECAQAQAQAQC"))

    def test_fixed_suffix_strip(self):
        assert sq.degeneracy_flags(
            "RGERARRLE", fixed_prefix="", fixed_suffix="E") == []

    def test_short_variable_flag_naming(self):
        assert sq.degeneracy_flags("CREEECAAA") == ["1_residue_window"]
        assert sq.degeneracy_flags("CREEECAK") == ["2_residue_window"]

    def test_user_mask_prefix_exempt(self):
        assert sq.degeneracy_flags(
            "EEEELRKRDL", fixed_prefix="EEEE") == []


class TestDegeneracyPenalty:
    def test_no_flags_no_penalty(self):
        assert sq.degeneracy_penalty([]) == 0.0

    def test_scales_per_flag(self):
        assert sq.degeneracy_penalty(["a"]) == pytest.approx(0.15)
        assert sq.degeneracy_penalty(["a", "b"]) == pytest.approx(0.30)

    def test_capped(self):
        assert sq.degeneracy_penalty(["a"] * 10) == pytest.approx(0.45)


class TestDiversityFilter:
    def _prop(self, seq, group="g"):
        return (seq, [], [], group)

    def test_drops_degenerate_keeps_clean(self):
        flagged = self._prop("CREEECAQAQAQAQC")
        clean = self._prop("CREEECRGERARRLC")
        kept = _diversity_filter([flagged, clean])
        assert [p[0] for p in kept] == ["CREEECRGERARRLC"]

    def test_drops_near_duplicates(self):
        a = self._prop("CREEECRGERARRLC")
        b = self._prop("CREEECRGERAQRLC")
        kept = _diversity_filter([a, b])
        assert len(kept) == 1

    def test_homopolymer_rejected(self):
        kept = _diversity_filter([self._prop("CREEECRRRRRRRC")])
        assert kept == []


class TestExcludedAasWiring:
    def test_proposer_normalization(self):
        from peplm.integrate.esm3_proposer import ESM3Proposer
        p = ESM3Proposer(receptor_sequence="ACDEFG",
                         excluded_aas=["c", "M", "X", "", "zz"])
        assert sorted(p._excluded_aas) == ["C", "M"]

    def test_filter_keeps_ring_anchors_and_drops_free_violation(self):
        from peplm.integrate.esm3_proposer import ESM3Proposer, _diversity_filter
        p = ESM3Proposer(receptor_sequence="ACDEFG", excluded_aas=["M"],
                         fixed_prefix="CREEEC", fixed_suffix="C")
        props = [("CREEECRGERARRLC", [], [], "a"),
                 ("CREEECMMMMAAAC", [], [], "b")]
        kept = _diversity_filter(props, excluded_aas=p._excluded_aas,
                                 fixed_prefix=p._fixed_prefix,
                                 fixed_suffix=p._fixed_suffix)
        assert [x[0] for x in kept] == ["CREEECRGERARRLC"]

    def test_normalize_rejects_invalid_letters(self):
        import backend.runtime.run_single_prediction as rsp
        assert rsp._normalize_excluded_aas(["C", "m"]) == ["C", "M"]
        assert rsp._normalize_excluded_aas("C,M") == ["C", "M"]
        assert rsp._normalize_excluded_aas("C M") == ["C", "M"]
        assert rsp._normalize_excluded_aas(None) == []
        with pytest.raises(ValueError):
            rsp._normalize_excluded_aas(["B"])


class TestAdaptiveMask:
    """长度窗口下掩码自由段伸缩(固定两端布局)。"""

    def test_adapt_mask_to_length(self):
        import backend.runtime.run_single_prediction as rsp
        mask = "CREEECXXXXXXXXC"
        assert rsp._adapt_mask_to_length(mask, 15) == mask
        assert rsp._adapt_mask_to_length(mask, 12) == "CREEECXXXXXC"
        assert rsp._adapt_mask_to_length(mask, 18) == "CREEECXXXXXXXXXXXC"
        assert rsp._adapt_mask_to_length("CREEEC", 10) is None
        assert rsp._adapt_mask_to_length("CREECXXCXXEEC", 10) is None
        assert rsp._adapt_mask_to_length("CREEECRRRC", 10) is None

    def test_apply_sequence_mask_variable_length(self):
        import backend.runtime.run_single_prediction as rsp
        mask = "CREEECXXXXXXXXC"
        out = rsp._apply_sequence_mask("cREEECaptcaek", mask)
        assert len(out) == 13
        assert out.startswith("CREEEC")
        assert out.endswith("C")
        assert "C" not in out[6:-1]
        assert rsp._apply_sequence_mask("CREEECRGERARRLC", mask) == "CREEECRGERARRLC"


class TestProposerFixes:
    """三个提案器修复的回归锁定。"""

    def test_identity_computed_on_variable_region(self):
        from peplm.integrate.esm3_proposer import _diversity_filter
        a = "CREEECRLKDAEQC"
        b = "CREEECRLKDAQEC"
        kept = _diversity_filter([(a, [], [], "g"), (b, [], [], "g")],
                                 fixed_prefix="CREEEC", fixed_suffix="C")
        assert [x[0] for x in kept] == [a, b]

    def test_single_step_mutation_near_threshold(self):
        from peplm.integrate.esm3_proposer import _diversity_filter
        a = "CREEECRLKDAEQC"
        b = "CREEECRLKDAQEC"
        c = "CREEECRLKDEEYC"
        kept = _diversity_filter([(a, [], [], "g"), (b, [], [], "g"), (c, [], [], "g")],
                                 fixed_prefix="CREEEC", fixed_suffix="C")
        assert [x[0] for x in kept] == [a, b, c]


def _write_receptor(path: Path, count: int, first: int) -> str:
    letters = "ACDEFGHIKLMNPQRSTVWY"
    sequence = (letters * (count // len(letters) + 1))[:count]
    names = seq3(sequence)
    structure = gemmi.Structure()
    model = gemmi.Model("1")
    chain = gemmi.Chain("A")
    for offset in range(count):
        residue = gemmi.Residue()
        residue.name = names[offset * 3:offset * 3 + 3].upper()
        residue.seqid = gemmi.SeqId(first + offset, " ")
        atom = gemmi.Atom()
        atom.name, atom.element, atom.pos = "CA", gemmi.Element("C"), gemmi.Position(offset * 1.5, 0.0, 0.0)
        residue.add_atom(atom)
        chain.add_residue(residue)
    model.add_chain(chain)
    structure.add_model(model)
    structure.write_pdb(str(path))
    return sequence


class TestPocketResiduesCentroid:
    """residue-list 口袋输入→质心→center 桥接(恢复前端 picker)。"""

    @pytest.fixture
    def document(self, tmp_path) -> dict:
        sequence = _write_receptor(tmp_path / "receptor.pdb", count=337, first=434)
        return {
            "version": 1,
            "sequences": [{"protein": {"id": "A", "sequence": sequence}}],
            "templates": [{"pdb": str(tmp_path / "receptor.pdb"), "chain_id": "A", "target_chain_ids": ["A"]}],
        }

    def test_author_numbering_is_translated_to_sequence_positions(self, document):
        import backend.runtime.run_single_prediction as rsp
        options = {"peptidePocketResidues": "A:618,A:532,A:550,A:718",
                   "peptidePocketBox": 10}
        author, seq_pos = rsp._pocket_contacts_for_staged_space(document, options, "A")
        assert author == [("A", 618), ("A", 532), ("A", 550), ("A", 718)]
        assert seq_pos == [("A", 185), ("A", 99), ("A", 117), ("A", 285)]

    def test_unresolvable_residue_fails_loud(self, document):
        import backend.runtime.run_single_prediction as rsp
        options = {"peptidePocketResidues": "A:618,A:99999",
                   "peptidePocketBox": 10}
        with pytest.raises(ValueError, match="A:99999"):
            rsp._pocket_contacts_for_staged_space(document, options, "A")

    def test_author_numbering_needs_a_readable_template(self, document):
        import backend.runtime.run_single_prediction as rsp
        document["templates"][0]["pdb"] = "/nonexistent/receptor.pdb"
        with pytest.raises(ValueError, match="uploaded target structure"):
            rsp._pocket_contacts_for_staged_space(document, {"peptidePocketResidues": "A:618"}, "A")
