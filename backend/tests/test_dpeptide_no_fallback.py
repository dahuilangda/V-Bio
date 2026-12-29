"""D-peptide route no-fallback hardening tests (2026-09-04 incident follow-up)."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import gemmi
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

PEPLM_ROOT = REPO_ROOT / "capabilities" / "peptide_lm"
if str(PEPLM_ROOT) not in sys.path:
    sys.path.insert(0, str(PEPLM_ROOT))

P2D_ROOT = REPO_ROOT / "capabilities" / "protenix2dock"
if str(P2D_ROOT) not in sys.path:
    sys.path.insert(0, str(P2D_ROOT))

from peplm.dpeptide import chirality_violations  # noqa: E402
from peplm.dpeptide.pipeline import flip_product  # noqa: E402

rsp = importlib.import_module("backend.runtime.run_single_prediction")

FIXTURES = PEPLM_ROOT / "tests" / "fixtures"
NATIVE = FIXTURES / "3LNJ_native.pdb"
MIRROR = FIXTURES / "3LNJ_mirror.pdb"


def test_fixture_frames_are_what_we_claim():
    nat = gemmi.read_structure(str(NATIVE)); nat.setup_entities()
    assert chirality_violations(nat, "A", "L") == []
    assert chirality_violations(nat, "B", "D") == []
    mir = gemmi.read_structure(str(MIRROR)); mir.setup_entities()
    assert chirality_violations(mir, "A", "D") == []
    assert chirality_violations(mir, "B", "L") == []


def test_violations_clean_mirror_design_frame():
    st = gemmi.read_structure(str(MIRROR)); st.setup_entities()
    assert chirality_violations(st, "A", "D") == []
    assert chirality_violations(st, "B", "L") == []


def test_violations_wrong_expectation_lists_all():
    st = gemmi.read_structure(str(NATIVE)); st.setup_entities()
    wrong = chirality_violations(st, "A", "D")
    assert len(wrong) >= 50
    wrong_b = chirality_violations(st, "B", "L")
    assert len(wrong_b) == 11


def test_violations_single_inverted_residue_detected():
    st = gemmi.read_structure(str(MIRROR)); st.setup_entities()
    chain = st[0]["B"]
    residue = next(r for r in chain if "CB" in r)
    cb = residue["CB"][0]
    ca = residue["CA"][0].pos
    cb.pos = gemmi.Position(
        2 * ca.x - cb.pos.x, 2 * ca.y - cb.pos.y, 2 * ca.z - cb.pos.z)
    bad = chirality_violations(st, "B", "L")
    assert len(bad) == 1
    assert bad[0][0] == residue.seqid.num


def test_violations_ambiguous_volume_flagged():
    st = gemmi.read_structure(str(MIRROR)); st.setup_entities()
    chain = st[0]["B"]
    residue = next(r for r in chain if "CB" in r)
    ca = residue["CA"][0].pos
    residue["CB"][0].pos = gemmi.Position(ca.x, ca.y, ca.z)
    bad = chirality_violations(st, "B", "L")
    assert any(n == residue.seqid.num for n, _, _ in bad)


def test_violations_bad_expectation_raises():
    st = gemmi.read_structure(str(NATIVE)); st.setup_entities()
    with pytest.raises(ValueError):
        chirality_violations(st, "A", "X")


def _write_single_chain(src: Path, chain_id: str, dst: Path) -> Path:
    st = gemmi.read_structure(str(src)); st.setup_entities()
    out = gemmi.Structure()
    model = gemmi.Model("1")
    model.add_chain(chain_id)
    for res in st[0][chain_id]:
        model[chain_id].add_residue(res)
    out.add_model(model)
    out.setup_entities()
    out.write_pdb(str(dst))
    return dst


@pytest.fixture(scope="module")
def tmp_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("dpep")


def test_staging_without_pocket_or_reference_raises(tmp_dir):
    d_target = _write_single_chain(MIRROR, "A", tmp_dir / "d_target.pdb")
    conformer = _write_single_chain(NATIVE, "B", tmp_dir / "conformer.pdb")
    with pytest.raises(ValueError, match="口袋|pocket"):
        rsp._dpeptide_stage_conformer_in_pocket(
            d_target, conformer, tmp_dir / "staged.pdb",
            [], seed=1)


def test_staging_unknown_pocket_residues_raise(tmp_dir):
    d_target = _write_single_chain(MIRROR, "A", tmp_dir / "d_target2.pdb")
    conformer = _write_single_chain(NATIVE, "B", tmp_dir / "conformer2.pdb")
    with pytest.raises(ValueError, match="not found"):
        rsp._dpeptide_stage_conformer_in_pocket(
            d_target, conformer, tmp_dir / "staged2.pdb",
            [("A", 9999)], seed=1)


def _pmi_pocket_contacts() -> list[tuple[str, int]]:
    """PMI-contacting MDM2 residues (<5 A) in 1-based sequence order."""
    st = gemmi.read_structure(str(NATIVE)); st.setup_entities()
    A, B = st[0]["A"], st[0]["B"]
    nums = set()
    for ra in A:
        for rb in B:
            d = min((aa.pos.dist(ab.pos) for aa in ra for ab in rb), default=1e9)
            if d < 5.0:
                nums.add(ra.seqid.num)
    return [("A", n) for n in sorted(nums)]


@pytest.mark.parametrize("seed", [1, 7, 47])
def test_staging_pocket_placement_clash_free(tmp_dir, seed):
    d_target = _write_single_chain(MIRROR, "A", tmp_dir / f"dt_{seed}.pdb")
    conformer = _write_single_chain(MIRROR, "B", tmp_dir / f"cf_{seed}.pdb")
    out = tmp_dir / f"staged_{seed}.pdb"
    rsp._dpeptide_stage_conformer_in_pocket(
        d_target, conformer, out, _pmi_pocket_contacts(), seed=seed)
    st = gemmi.read_structure(str(out)); st.setup_entities()
    from scipy.spatial import cKDTree
    ra = np.array([[a.pos.x, a.pos.y, a.pos.z]
                   for r in st[0]["A"] for a in r if a.element.name != "H"])
    rb = np.array([[a.pos.x, a.pos.y, a.pos.z]
                   for r in st[0]["B"] for a in r if a.element.name != "H"])
    nb = cKDTree(ra).query(rb, k=1)[0]
    assert int((nb < 2.2).sum()) == 0
    assert (nb < 6.0).any()
    assert chirality_violations(st, "A", "D") == []
    assert chirality_violations(st, "B", "L") == []


def test_refined_gate_clean_mirror_complex_passes(tmp_dir):
    gate = rsp._assert_product_chirality(Path(MIRROR), mirrored=True)
    assert gate["peptide_violations"] == 0


def test_refined_gate_rejects_one_inversion(tmp_dir):
    st = gemmi.read_structure(str(MIRROR)); st.setup_entities()
    chain = st[0]["B"]
    residue = next(r for r in chain if "CB" in r)
    ca = residue["CA"][0].pos
    cb = residue["CB"][0]
    cb.pos = gemmi.Position(2 * ca.x - cb.pos.x, 2 * ca.y - cb.pos.y,
                            2 * ca.z - cb.pos.z)
    bad_path = tmp_dir / "bad_refined.pdb"
    st.write_pdb(str(bad_path))
    with pytest.raises(RuntimeError, match="chirality"):
        rsp._assert_product_chirality(bad_path, mirrored=True)


def test_refined_gate_mass_flip_still_rejects(tmp_dir):
    st = gemmi.read_structure(str(MIRROR)); st.setup_entities()
    chain = st[0]["B"]
    flipped = 0
    for residue in chain:
        if "CB" not in residue or "CA" not in residue:
            continue
        if flipped >= 6:
            break
        ca = residue["CA"][0].pos
        cb = residue["CB"][0]
        cb.pos = gemmi.Position(2 * ca.x - cb.pos.x, 2 * ca.y - cb.pos.y,
                                2 * ca.z - cb.pos.z)
        flipped += 1
    bad_path = tmp_dir / "mass_flip.pdb"
    st.write_pdb(str(bad_path))
    with pytest.raises(RuntimeError, match="chirality"):
        rsp._assert_product_chirality(bad_path, mirrored=True)


def test_composite_no_pocket_weights():
    r = rsp._dpeptide_composite_from_refined(
        refined_ipsae=0.9, binder_avg_plddt=80.0, developability_score=1.0,
        has_pocket=False)
    assert r["interface_confidence"] == pytest.approx(0.9)
    assert r["binder_confidence"] == pytest.approx(0.8)
    assert r["composite_score"] == pytest.approx(
        0.58 * 0.9 + 0.22 * 0.8 + 0.12 * 0.9 + 0.08 * 1.0)
    assert r["interface_metric_source"] == "d_space_refined_ipsae"
    assert r["interface_metric_label"] == "ipSAE"


def test_composite_pocket_weights_leave_room_for_pocket_term():
    r = rsp._dpeptide_composite_from_refined(
        refined_ipsae=0.9, binder_avg_plddt=80.0, developability_score=1.0,
        has_pocket=True)
    assert r["composite_score"] == pytest.approx(
        0.40 * 0.9 + 0.15 * 0.8 + 0.08 * 0.9 + 0.05 * 1.0)
    assert r["composite_score"] < 0.69


def test_composite_clamps_out_of_range_inputs():
    r = rsp._dpeptide_composite_from_refined(
        refined_ipsae=1.7, binder_avg_plddt=250.0, developability_score=-3.0,
        has_pocket=False)
    assert r["interface_confidence"] == 1.0
    assert r["binder_confidence"] == 1.0
    assert r["developability_score"] == 0.0


def test_composite_zero_plddt_zero_confidence():
    r = rsp._dpeptide_composite_from_refined(
        refined_ipsae=0.5, binder_avg_plddt=0.0, developability_score=1.0,
        has_pocket=False)
    assert r["binder_confidence"] == 0.0


def _product_from_mirror(dst: Path) -> Path:
    flip_product(Path(MIRROR), dst)
    return dst


def test_product_gate_clean_product_passes(tmp_dir):
    product = _product_from_mirror(tmp_dir / "product.pdb")
    rsp._assert_product_chirality(product, reference_structure_path=None,
                                  rmsd_limit=None)


def test_product_gate_mixed_peptide_rejects(tmp_dir):
    product = _product_from_mirror(tmp_dir / "product2.pdb")
    st = gemmi.read_structure(str(product)); st.setup_entities()
    chains = sorted(
        (c for c in st[0] if sum(1 for r in c if r.het_flag != "H") >= 3),
        key=lambda c: -sum(1 for r in c if r.het_flag != "H"))
    peptide = chains[1]
    n = sum(1 for r in peptide if r.het_flag != "H")
    max_flips = max(1, int(-(-0.31 * n // 1)))
    flipped = 0
    for residue in peptide:
        if "CB" not in residue or flipped >= max_flips:
            continue
        ca = residue["CA"][0].pos
        cb = residue["CB"][0]
        cb.pos = gemmi.Position(2 * ca.x - cb.pos.x, 2 * ca.y - cb.pos.y,
                                2 * ca.z - cb.pos.z)
        flipped += 1
    bad_path = tmp_dir / "product_bad.pdb"
    st.write_pdb(str(bad_path))
    with pytest.raises(RuntimeError, match="peptide not all-D"):
        rsp._assert_product_chirality(bad_path, reference_structure_path=None,
                                      rmsd_limit=None)


def test_blind_peptide_flag_parses_and_defaults_off():
    import capabilities.protenix2dock.protenix2dock as p2d
    args = ["--mode", "fixed", "--peptide_chain", "B", "--input", "x.pdb", "--output_dir", "out"]
    assert not p2d.parse_args(args).blind_peptide
    assert p2d.parse_args([*args, "--blind_peptide"]).blind_peptide


def test_auto_msa_mode_length_boundary():
    from core.input_prep import auto_msa_mode
    assert auto_msa_mode("ACDEFGHIKLMNPQRSTVWY") == "uniref"
    assert auto_msa_mode("A" * 49) == "uniref"
    assert auto_msa_mode("A" * 50) == "env"
    assert auto_msa_type_long_chain()


def auto_msa_type_long_chain():
    from core.input_prep import auto_msa_mode
    return auto_msa_mode("A" * 83) == "env"


def test_resolve_msa_no_server_writes_query_only(tmp_path):
    from core.input_prep import resolve_msa
    seq = "ACDEFGHIKLMNPQRSTVWY"
    path = resolve_msa(seq, "B", None, None, tmp_path / "msa", msa_mode="auto")
    text = Path(path).read_text()
    assert text.strip() == f">query\n{seq}"


def test_resolve_msa_tiered_cache_names(tmp_path, monkeypatch):
    from core import input_prep as ip
    calls = {}

    def fake_fetch(sequence, server_url, timeout, msa_mode="env"):
        calls["mode"] = msa_mode
        return f">query\n{sequence}\n>101\n{sequence}\n"

    monkeypatch.setattr(ip, "_fetch_msa_from_server", fake_fetch)
    seq20 = "ACDEFGHIKLMNPQRSTVWY"
    p1 = ip.resolve_msa(seq20, "B", tmp_path / "cache", "http://x",
                        tmp_path / "msa1", msa_mode="auto")
    assert calls["mode"] == "uniref"
    assert Path(p1).name.endswith("_uniref_msa.a3m")
    seq60 = "ACDEFGHIKLMNPQRSTVWY" * 3
    p2 = ip.resolve_msa(seq60, "A", tmp_path / "cache", "http://x",
                        tmp_path / "msa2", msa_mode="auto")
    assert calls["mode"] == "env"
    assert Path(p2).name.endswith("_env_msa.a3m")


def test_blind_staging_needs_no_pocket_and_skips_selfcheck(tmp_dir):
    """Blind linear route: pose is discarded (peptide rows re-noised), so
    staging must accept a pocket-free input and skip the clash self-check."""
    d_target = _write_single_chain(MIRROR, "A", tmp_dir / "dt_blind.pdb")
    conformer = _write_single_chain(MIRROR, "B", tmp_dir / "cf_blind.pdb")
    out = tmp_dir / "staged_blind.pdb"
    rsp._dpeptide_stage_conformer_in_pocket(
        d_target, conformer, out, [], seed=3, pose_matters=False)
    st = gemmi.read_structure(str(out)); st.setup_entities()
    assert {"A", "B"} <= {c.name for c in st[0]}


def test_blind_pose_required_still_raises_without_pocket(tmp_dir):
    d_target = _write_single_chain(MIRROR, "A", tmp_dir / "dt_b2.pdb")
    conformer = _write_single_chain(MIRROR, "B", tmp_dir / "cf_b2.pdb")
    with pytest.raises(ValueError, match="口袋|pocket"):
        rsp._dpeptide_stage_conformer_in_pocket(
            d_target, conformer, tmp_dir / "s2.pdb", [], seed=3,
            pose_matters=True)


def test_dispatch_carries_blind_flag():
    import inspect
    src = inspect.getsource(rsp._dpeptide_dispatch_refine)
    assert '"blind_peptide": bool(blind)' in src
    assert "blind: bool = False" in src


@pytest.mark.parametrize("blind", [True, False])
def test_dispatch_payload_is_accepted_by_the_worker(monkeypatch, tmp_dir, blind):
    from backend.core import celery_app as celery_module
    from backend.worker.protenix2dock_task import _validated_request

    staged = _write_single_chain(MIRROR, "A", tmp_dir / "dispatch_staged.pdb")
    sent = []
    monkeypatch.setattr(celery_module.celery_app, "send_task", lambda name, kwargs, **_: sent.append((name, kwargs["score_args"])))

    rsp._dpeptide_dispatch_refine(
        staged, 7, "protenix", blind=blind,
        peptide_chain_letter="B", receptor_chain_letters="A")

    assert [name for name, _ in sent] == ["backend.worker.tasks.protenix2dock_task"]
    assert _validated_request(sent[0][1]) == ("fixed", 7)
    assert sent[0][1]["blind_peptide"] is blind


def test_dispatch_carries_the_msa_policy(monkeypatch, tmp_dir):
    from backend.core import celery_app as celery_module

    staged = _write_single_chain(MIRROR, "A", tmp_dir / "policy_staged.pdb")
    sent = []
    monkeypatch.setattr(celery_module.celery_app, "send_task", lambda name, kwargs, **_: sent.append(kwargs["score_args"]))

    rsp._dpeptide_dispatch_refine(
        staged, 7, "protenix", msa={"use_msa_server": False, "msa_mode": "none"})
    assert (sent[0]["use_msa_server"], sent[0]["msa_mode"]) == (False, "none")

    rsp._dpeptide_dispatch_refine(staged, 7, "protenix")
    assert not {"use_msa_server", "msa_mode"} & sent[1].keys()


NORLEUCINE = {"ccd": "NLE", "smiles": "N[C@@H](CCCC)C(=O)O", "base_residue": "L", "kind": "residue"}
PHENYLGLYCINE = {"ccd": "U6B44E61", "smiles": "N[C@@H](Cc1ccccc1)C(=O)O", "base_residue": "F", "kind": "residue"}


@pytest.mark.parametrize("modifications, resolution, expected", [
    ([{"position": 12, "ccd": "NLE"}], {"molecules": [], "remap": {}},
     {"residue_codes": {"B": {"12": {"ccd": "NLE", "base": "L"}}}, "custom_ccd_molecules": []}),
    ([{"position": 2, "ccd": "NLE"}], None,
     {"residue_codes": {"B": {"2": {"ccd": "NLE", "base": "L"}}}, "custom_ccd_molecules": []}),
    ([{"position": 3, "ccd": "U6B44E61"}], {"molecules": [PHENYLGLYCINE], "remap": {}},
     {"residue_codes": {"B": {"3": {"ccd": "U6B44E61", "base": "F"}}}, "custom_ccd_molecules": [PHENYLGLYCINE]}),
    ([{"position": 4, "ccd": "NLE"}], {"molecules": [dict(NORLEUCINE, ccd="Z001")], "remap": {"NLE": "Z001"}},
     {"residue_codes": {"B": {"4": {"ccd": "Z001", "base": "L"}}},
      "custom_ccd_molecules": [dict(NORLEUCINE, ccd="Z001")]}),
    ([{"position": 1, "ccd": "NLE"}, {"position": 3, "ccd": "U6B44E61"}],
     {"molecules": [PHENYLGLYCINE], "remap": {}},
     {"residue_codes": {"B": {"1": {"ccd": "NLE", "base": "L"}, "3": {"ccd": "U6B44E61", "base": "F"}}},
      "custom_ccd_molecules": [PHENYLGLYCINE]}),
    ([], {"molecules": [NORLEUCINE], "remap": {}}, {}),
])
def test_refine_residues_name_each_modification_as_the_scoring_engine_knows_it(modifications, resolution, expected):
    assert rsp._refine_residues(modifications, "B", resolution) == expected


def test_dispatch_carries_the_residue_definitions_of_a_modified_candidate(monkeypatch, tmp_dir):
    from backend.core import celery_app as celery_module

    staged = _write_single_chain(MIRROR, "A", tmp_dir / "residue_staged.pdb")
    sent = []
    monkeypatch.setattr(celery_module.celery_app, "send_task", lambda name, kwargs, **_: sent.append(kwargs["score_args"]))
    residues = {"residue_codes": {"B": {"12": {"ccd": "U6B44E61", "base": "F"}}}, "custom_ccd_molecules": [PHENYLGLYCINE]}

    rsp._dpeptide_dispatch_refine(staged, 7, "protenix", residues=residues)

    assert {key: sent[0][key] for key in residues} == residues


@pytest.mark.parametrize("mode", ["fixed", "fit"])
@pytest.mark.parametrize("topology,bonds", [
    ("linear", ""),
    ("cyclic", "B:1:N,B:11:C"),
    ("bicyclic", "B:1:SG,L:1:CD;B:6:SG,L:1:C1;B:11:SG,L:1:C2"),
])
def test_blind_dispatch_uses_only_receptor_and_candidate_chemistry(monkeypatch, tmp_dir, mode, topology, bonds):
    from backend.runtime import peptide_design_backend as design

    source = MIRROR if mode == "fixed" else NATIVE
    staged = _write_single_chain(source, "A", tmp_dir / "receptor.pdb")
    monkeypatch.setattr(design, "_dispatch_design_subtask", lambda task, kwargs, queue: kwargs["score_args"])
    args = design._dispatch_candidate_docking(
        staged, 7, {"sequence": "CWALTCAGLLC", "modifications": [{"position": 3, "ccd": "PHG"}]},
        design_mode=topology, docking=mode, blind=True, receptor_only=True,
        pocket=[], linker_ccd="SEZ", msa={"use_msa_server": False, "msa_mode": "none"},
        ccd_resolution={"remap": {"PHG": "U6B44E61"}, "molecules": [PHENYLGLYCINE]})
    assert args["mode"] == mode and args["blind_peptide"]
    assert args["input_file_content"] == staged.read_text()
    assert [c.name for c in gemmi.read_pdb_string(args["input_file_content"])[0]] == ["A"]
    assert args["peptide_sequence"] == "CWFLTCAGLLC"
    assert args["interface_chains"] == "A,B" and args["bond_pairs"] == bonds
    assert args["msa_mode"] == "none" and not args["use_msa_server"]
    assert args["custom_ccd_molecules"] == [PHENYLGLYCINE]
    assert args["residue_codes"]["B"]["3"] == {"ccd": "U6B44E61", "base": "F"}


def test_worker_passes_blind_flag():
    import backend.worker.protenix2dock_task as w
    import inspect
    src = inspect.getsource(w)
    assert '"--blind_peptide"' in src


def test_dock_mode_has_no_hand_rolled_search():
    """The placement ensemble / steric anchor search was removed (user directive: use the engine's own capability)."""
    import capabilities.protenix2dock.protenix2dock as p2d
    import inspect
    src = inspect.getsource(p2d)
    assert "_placement_ensemble" not in src
    assert "_steric_anchor_pairs" not in src
    assert "_diverse_conformers" not in src
    assert "native blind inpainting" in src


@pytest.mark.parametrize("mode", ["fixed", "fit"])
def test_blind_peptide_flag_full_schedule_default(mode):
    from core.modes import built_in_config
    cfg = built_in_config(mode, blind=True)
    assert cfg["sigma_max"] == 160.0
    assert cfg["sampling_steps"] == 200
    assert cfg["diffusion_samples"] == 5
    assert built_in_config(mode)["sampling_steps"] == 12
