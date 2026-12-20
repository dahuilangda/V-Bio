from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import gemmi
import pytest

from backend.core import celery_app as celery_module
from backend.runtime import peptide_design_backend, peptide_oral
from backend.runtime.backends import structure_backend
from backend.runtime.ccd import CcdCatalog
from backend.runtime.peptide_design_backend import run_peptide_design_backend

REPO_ROOT = Path(__file__).resolve().parents[2]
for path in (REPO_ROOT, REPO_ROOT / "capabilities" / "peptide_lm"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from peplm.integrate.esm3_proposer import ESM3Proposer  # noqa: E402
from peplm.loop.constraints import choose_bicyclic_anchors  # noqa: E402

TARGET_YAML = "version: 1\nsequences:\n  - protein:\n      id: A\n      sequence: " + "NLYIQWLKDGGPSSGRPPPS" * 3 + "\n"
BINDER_LENGTH = 8
ALPHABET = ["A", "F", "I", "L", "P", "V"]
UNRANKED = (0.30, 9.0, 0)
SATISFIED_NH = {
    "AVLFIPAV": (0.90, 1.0, 5),
    "VAFLIIPV": (0.70, 2.0, 6),
    "LAPLAPLA": (0.60, 3.0, 6),
    "AAAAIIAA": (0.50, 9.0, 0),
    "AAVVPPLA": (0.40, 3.5, 3),
}
ANCHORS = choose_bicyclic_anchors(BINDER_LENGTH)


def with_anchors(sequence: str) -> str:
    return "".join("C" if index in ANCHORS else letter for index, letter in enumerate(sequence))


OUTCOMES = {**SATISFIED_NH, **{with_anchors(item): outcome for item, outcome in SATISFIED_NH.items()}}
REFILLS = ["AVLFIPAV", "LAPLAPLA", "VAFLIIPV", "IIIIIIII", "AAAAIIAA"]
DENOVO = ["AVLIP", "AVLGFLIP", "AAVVPPLA"]
FRONT = ["AVLFIPAV", "VAFLIIPV", "LAPLAPLA"]
DOMINATED = ["AAAAIIAA", "AAVVPPLA"]


class StubCatalog(CcdCatalog):
    def __init__(self, codes) -> None:
        super().__init__()
        self._codes = frozenset(codes)

    def read(self) -> frozenset:
        return self._codes


def bond_table(sequence: str) -> dict:
    satisfied = OUTCOMES.get(sequence, UNRANKED)[2]
    donors = [index for index, letter in enumerate(sequence) if letter != "P"]
    bonds = [(donor, (donor + 3) % len(sequence)) for donor in donors[:satisfied]]
    return {"residue_count": len(sequence), "donor_count": len(donors), "bonds": bonds,
            "unsatisfied": donors[satisfied:]}


def write_candidate_archive(target: Path, sequence: str) -> None:
    structure = gemmi.Structure()
    model = gemmi.Model("1")
    receptor = gemmi.Chain("A")
    for index in range(60):
        residue = gemmi.Residue()
        residue.name, residue.seqid, residue.subchain = "ALA", gemmi.SeqId(str(index + 1), " "), "A"
        for offset, name in enumerate(("N", "CA", "C", "O")):
            atom = gemmi.Atom()
            atom.name, atom.element = name, gemmi.Element(name[0])
            atom.pos = gemmi.Position(-20.0 + index * 0.7 + offset * 0.3, 10.0, 0.0)
            residue.add_atom(atom)
        receptor.add_residue(residue)
    binder = gemmi.Chain("B")
    for index, letter in enumerate(sequence):
        residue = gemmi.Residue()
        residue.name, residue.seqid, residue.subchain = gemmi.expand_one_letter(letter, gemmi.ResidueKind.AA), gemmi.SeqId(str(index + 1), " "), "B"
        for name, point in (("N", (0.0, 0.0, 1.2)), ("CA", (0.0, 0.0, 0.0)), ("C", (1.2, 0.0, -0.8)),
                            ("O", (2.2, 0.0, -0.2))):
            atom = gemmi.Atom()
            atom.name, atom.element = name, gemmi.Element(name[0])
            atom.pos, atom.b_iso = gemmi.Position(index * 4.3 + point[0], point[1], point[2]), 90.0
            residue.add_atom(atom)
        binder.add_residue(residue)
    model.add_chain(receptor)
    model.add_chain(binder)
    structure.add_model(model)
    target.parent.mkdir(parents=True, exist_ok=True)
    structure_cif = target.parent / "sample_0.cif"
    structure.make_mmcif_document().write_file(str(structure_cif))
    with zipfile.ZipFile(target, "w") as archive:
        archive.write(structure_cif, "protenix/output/sample_0.cif")
        archive.writestr("protenix/output/summary_confidence_sample_0.json", json.dumps({
            "iptm": OUTCOMES.get(sequence, UNRANKED)[0], "ptm": 0.8, "ranking_score": 0.7, "complex_plddt": 88.0,
        }))


def refine_in_place(stage_contexts, parent_task_id, finalize_context, poll_interval=2.0):
    for context in stage_contexts:
        context.update(route=None, dispatch=None)
        finalize_context(context)


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(structure_backend("protenix"), "_catalog", StubCatalog({"NLE", "SEZ"}))
    monkeypatch.setenv("PEPTIDE_CANDIDATE_DISPATCH_WINDOW", "4")
    monkeypatch.setitem(peptide_design_backend.MSA_CACHE_CONFIG, "enable_cache", False)
    monkeypatch.setattr(peptide_design_backend, "_prefetch_generation_binder_msas", lambda *args, **kwargs: {})
    monkeypatch.setattr(peptide_design_backend, "_run_dpeptide_refine_stage", refine_in_place)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def service(monkeypatch):
    state = SimpleNamespace(esm3=[], dispatched=[])

    def post(self, payload, retries=2):
        state.esm3.append(payload)
        mode = payload["mode"]
        if mode == "refill":
            served = len([item for item in state.esm3 if item["mode"] == "refill"])
            return {"ok": True, "sequence": REFILLS[(served - 1) % len(REFILLS)]}
        if mode == "propose":
            return {"sequences": [{"sequence": item} for item in DENOVO[:payload["n_keep"]]]}
        if mode == "perplexity":
            return {"perplexity": OUTCOMES.get(payload["peptide_sequence"], UNRANKED)[1]}
        return {"ok": True}

    def send_task(name, args=None, kwargs=None, **options):
        payload = args[0]
        state.dispatched.append(payload)
        write_candidate_archive(Path(payload["archive_path"]), payload["sequence"])
        return SimpleNamespace(
            id=f"candidate-{len(state.dispatched)}", state="SUCCESS",
            result={"archive_path": payload["archive_path"], "candidate_dir": payload["candidate_dir"]})

    def hbonds(structure_path, sequence, chain_id, cyclic=True, donors=None):
        state.donors = donors
        return bond_table(sequence) if sequence in OUTCOMES else None

    monkeypatch.setattr(ESM3Proposer, "_post", post)
    monkeypatch.setattr(celery_module.celery_app, "send_task", send_task)
    monkeypatch.setattr(peptide_oral, "structure_backbone_hbonds", hbonds)
    return state


def run(tmp_path, design_mode, custom=None, **options):
    run_peptide_design_backend(
        temp_dir=str(tmp_path), yaml_content=TARGET_YAML, output_archive_path=str(tmp_path / "out.zip"),
        backend="protenix", predict_args={}, model_name=None, seed=1,
        options={"peptideOralDelivery": True, "peptideDesignMode": design_mode, "peptideBinderLength": BINDER_LENGTH,
                 "peptideIterations": 2, "peptidePopulationSize": 4, "peptideEliteSize": 2, **options},
        target_chain_id="A", progress_path=str(tmp_path / "progress.json"),
        subtask_queue="cap.protenix.default", custom_ccd_molecules=custom or [])
    with zipfile.ZipFile(tmp_path / "out.zip") as archive:
        summary = json.loads(archive.read("results_summary.json"))
        structures = sorted(name for name in archive.namelist() if name.startswith("structures/"))
    return summary, structures


@pytest.mark.parametrize("design_mode, present", [
    ("cyclic", lambda sequence: sequence), ("bicyclic", with_anchors)])
def test_an_oral_run_keeps_every_candidate_in_the_profile_and_exports_a_binding_oral_front(
        tmp_path, service, capsys, design_mode, present):
    head_to_tail = design_mode == "cyclic"
    summary, structures = run(tmp_path, design_mode)
    top = summary["top_results"]
    sequences = [row["sequence"] for row in top]

    assert (summary["summary"]["oral_delivery"], summary["peptide_design"]["oral_delivery"]) == (True, True)
    expected = FRONT + DOMINATED
    assert sequences == [present(item) for item in expected]
    assert all(row["composition"]["polar_density"] > 0 for row in top)
    assert [row["pareto_rank"] for row in top] == ([1, 1, 2, 3, 3] if head_to_tail else [1, 1, 2, 2, 2])
    assert all(row["permeability_version"] == 2 for row in top)
    assert all(row["permeability_score"] == row["oral_score"] == peptide_oral.permeability_score(row["composition"]) for row in top)
    assert [row["oral_profile"]["geometry_score"] for row in top] == [peptide_oral.score(BINDER_LENGTH, bond_table(item)) for item in sequences]
    assert all(peptide_oral.assess(item, head_to_tail).compliant for item in sequences)
    assert all(row["oral_profile"]["backbone_hbonds"] == OUTCOMES[item][2] for row, item in zip(top, sequences))
    rewards = {row["sequence"]: row["composite_score"] for row in top}
    updates = [item for item in service.esm3 if item["mode"] == "learn"]
    assert updates and all(item["adapter_key"].endswith(f"-permeability-{design_mode}") for item in updates)
    learned = [row for item in updates for row in item["rollouts"] if row["sequence"] in rewards]
    assert learned and all(row["reward"] == pytest.approx(rewards[row["sequence"]]) for row in learned)
    assert all(row["binder_avg_plddt"] == 90.0 for row in top)
    assert structures == [f"structures/rank_{index:02d}.cif" for index in range(1, len(sequences) + 1)]
    assert sorted({item["sequence"] for item in service.dispatched}) == sorted(sequences)
    assert all(("cyclic: true" in item["candidate_yaml"]) == head_to_tail for item in service.dispatched)
    assert all(item["sequence"].count("C") == (0 if head_to_tail else len(ANCHORS)) for item in service.dispatched)
    sampled = [item for item in service.esm3 if item["mode"] in ("propose", "refill")]
    assert sampled and all(
        (item["allowed_aas"], item["min_entropy"]) == (ALPHABET, peptide_oral.MIN_ENTROPY) for item in sampled)
    assert "generation 1: 1 proposals left the profile" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["cyclic", "bicyclic"])
def test_a_reference_sequence_seeds_the_first_generation_in_the_profile_alphabet(tmp_path, service, mode):
    _summary, _structures = run(tmp_path, mode, peptideUseInitialSequence=True, peptideInitialSequence="KLKK")

    first = next(item for item in service.esm3 if item["mode"] == "refill")
    assert first["parent_sequence"] == "LLLLAAAA"
    assert peptide_oral.assess(first["parent_sequence"]).compliant

@pytest.mark.parametrize("mode", ["cyclic", "bicyclic"])
def test_custom_oral_modifications_reach_the_product(tmp_path, service, mode):
    custom = [{"ccd": "XAA", "kind": "residue", "smiles": "CN[C@@H](CC)C(=O)O", "base_residue": "A"}]
    summary, _ = run(tmp_path, mode, custom=custom, peptideSolubility=True,
                     peptideFixedModifications=[{"position": 2, "ccd": "XAA"}],
                     peptideResiduePool=[{"kind": "preset", "code": "NLE"}],
                     peptideNonNaturalMin=1, peptideNonNaturalMax=1)
    assert summary["top_results"]
    assert service.donors[1] is False
    for row in summary["top_results"]:
        assert row["pareto_objectives"] == ["binding", "permeability", "solubility"]
        assert row["solubility_basis"] == "carbon_polar_ratio"
        balance = row["composition"]["balance"]
        assert row["solubility_value"] == balance["other_carbons"] / balance["polar_atoms"]
        mods = row["modifications"]
        assert len(mods) == 2
        assert {item["ccd"] for item in mods} == {"NLE", "XAA"}
        assert next(item["position"] for item in mods if item["ccd"] == "XAA") == 2
        assert len({item["position"] for item in mods}) == 2
        assert all(row["sequence"][item["position"] - 1] != "C" for item in mods)
        assert row["composition"]["balance"]["non_donor_amide_n"] >= 1


def test_oral_fixed_anchor_conflict_is_rejected_before_proposals(tmp_path, service):
    with pytest.raises(ValueError, match="Cys 锚点"):
        run(tmp_path, "bicyclic", peptideFixedModifications=[{"position": 1, "ccd": "NLE"}])
    assert not service.esm3
    assert not service.dispatched


def test_oral_missing_custom_definition_is_rejected(tmp_path, service):
    with pytest.raises(ValueError, match="XAA"):
        run(tmp_path, "cyclic", peptideFixedModifications=[{"position": 3, "ccd": "XAA"}])
    assert not service.dispatched


@pytest.mark.parametrize("mode", ["cyclic", "bicyclic"])
def test_solubility_without_permeability(tmp_path, service, mode):
    summary, _ = run(tmp_path, mode, peptideOralDelivery=False, peptideSolubility=True)
    assert summary["top_results"]
    for row in summary["top_results"]:
        assert row["pareto_objectives"] == ["binding", "solubility"]
        assert row["solubility_basis"] == "carbon_polar_ratio"
        assert row["pareto_rank"] >= 1
        assert row.get("permeability_score") is None
        assert row["oral_score"] is None


@pytest.mark.parametrize("mode", ["cyclic", "bicyclic"])
@pytest.mark.parametrize("permeability,solubility", [(False, False), (True, False), (False, True), (True, True)])
def test_custom_fixed_residue_outside_sampling_pool(tmp_path, service, mode, permeability, solubility):
    custom = [{"ccd": "U123456", "kind": "residue", "smiles": "CN[C@@H](CC)C(=O)O", "base_residue": "A"}]
    summary, _ = run(tmp_path, mode, custom=custom, peptideOralDelivery=permeability,
                     peptideSolubility=solubility, peptideFixedModifications=[{"position": 2, "ccd": "U123456"}])
    assert summary["top_results"]
    for row in summary["top_results"]:
        assert [(item["position"], item["ccd"]) for item in row["modifications"]] == [(2, "U123456")]
