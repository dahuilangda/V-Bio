"""CPU tests for the peptide engine's input assembly and reference geometry."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.alignment import complete_reference_atoms
from core.peptide_engine import (
    _headtail_flags,
    complex_bonds,
    parse_bond_pairs,
    run_engine,
    run_platform_engine,
)

_ALANINE = {"N": (-0.522, 1.361, 0.0), "CA": (0.0, 0.0, 0.0), "C": (1.458, 0.0, 0.0),
            "O": (2.084, -1.060, 0.0), "CB": (0.536, -0.369, 1.385)}
_NAMES = list(_ALANINE)


def _chain(residues: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rows = np.arange(residues * len(_NAMES))
    ref_pos = np.tile(np.array([_ALANINE[name] for name in _NAMES]), (residues, 1))
    res_id = np.repeat(np.arange(1, residues + 1), len(_NAMES))
    return ref_pos, res_id, np.array(_NAMES * residues), rows


def _distance(first: np.ndarray, second: np.ndarray) -> float:
    return float(np.linalg.norm(first - second))


def test_bond_pairs_must_touch_the_peptide_and_split_into_linker_bonds_and_ring_seams():
    pairs = parse_bond_pairs("B:1:SG,L:1:CD;B:1:N,B:9:C;B:3:SG,A:5:SG", ["B"])
    assert pairs == [(("B", 1, "SG"), ("L", 1, "CD")), (("B", 1, "N"), ("B", 9, "C")),
                     (("B", 3, "SG"), ("A", 5, "SG"))]
    assert _headtail_flags(pairs, ["B"], 9) == [False, True, False]
    assert _headtail_flags([(("B", 9, "C"), ("B", 1, "N"))], ["B"], 9) == [True]
    assert _headtail_flags([(("B", 1, "N"), ("B", 3, "C"))], ["B"], 3) == [True]

    bonds, n_linker = complex_bonds(pairs[:2], ["B"], ["L"], 2, 3)
    assert n_linker == 1
    assert bonds[0] == {"entity1": 2, "copy1": 1, "position1": 1, "atom1": "SG",
                        "entity2": 3, "copy2": 1, "position2": 1, "atom2": "CD"}
    assert bonds[1] == {"entity1": 2, "copy1": 1, "position1": 1, "atom1": "N",
                        "entity2": 2, "copy2": 1, "position2": 9, "atom2": "C"}

    with pytest.raises(SystemExit, match="does not touch the peptide chain \\['B'\\]"):
        parse_bond_pairs("A:1:N,A:3:C", ["B"])
    with pytest.raises(SystemExit, match="malformed bond pair"):
        parse_bond_pairs("B:1:N", ["B"])
    with pytest.raises(SystemExit, match="malformed bond atom reference"):
        parse_bond_pairs("B:1:N,B", ["B"])
    with pytest.raises(SystemExit, match="or the linker"):
        complex_bonds(pairs[2:], ["B"], ["L"], 2, 3)


def _args(tmp_path: Path, **overrides) -> Namespace:
    complex_path = tmp_path / "receptor.pdb"
    lines = []
    for residue in range(3):
        for index, (name, x) in enumerate((("N", 0.0), ("CA", 1.458), ("C", 2.516), ("O", 3.640))):
            lines.append(f"ATOM{residue * 4 + index + 1:7d}  {name:<3s} ALA A{residue + 1:4d}    "
                         f"{x + residue * 3.8:8.3f}   0.000   0.000  1.00 20.00           {name[0]}\n")
    complex_path.write_text("".join(lines) + "END\n")
    job = tmp_path / "input.json"
    job.write_text(json.dumps([{"name": "job", "sequences": [
        {"proteinChain": {"sequence": "AAA", "count": 1}}, {"proteinChain": {"sequence": "LLLL", "count": 1}}]}]))
    values = dict(mode="fixed", input=str(complex_path), input_json=str(job), entity_chains="A,B", peptide_chain="B",
                  bond_pairs="", blind_peptide=True, score_only=False, seed=1)
    values.update(overrides)
    return Namespace(**values)


def test_platform_entries_are_validated_before_the_engine_runs(tmp_path):
    with pytest.raises(SystemExit, match="--entity_chains must list distinct chains"):
        run_platform_engine(_args(tmp_path, peptide_chain="Z"), tmp_path / "work")
    with pytest.raises(SystemExit, match="--entity_chains must list distinct chains"):
        run_platform_engine(_args(tmp_path, entity_chains="A,A,B"), tmp_path / "work")
    with pytest.raises(SystemExit, match="at least one receptor"):
        run_platform_engine(_args(tmp_path, entity_chains="B"), tmp_path / "work")
    with pytest.raises(SystemExit, match="--input complex file not found"):
        run_platform_engine(_args(tmp_path, input=str(tmp_path / "missing.pdb")), tmp_path / "work")
    args = _args(tmp_path)
    Path(args.input_json).write_text(json.dumps([{"name": "a"}, {"name": "b"}]))
    with pytest.raises(SystemExit, match="exactly one job"):
        run_platform_engine(args, tmp_path / "work")
    with pytest.raises(SystemExit, match="--entity_chains must list distinct chains"):
        run_engine(Namespace(input_json="x", entity_chains="A", peptide_chain="B"), tmp_path / "work")


@pytest.mark.parametrize("pocket", [None, "A:2"])
def test_blind_peptide_from_sequence_preserves_modifications(tmp_path, monkeypatch, pocket):
    import core.peptide_engine as engine

    monkeypatch.setenv("PROTENIX_POCKET_GUIDANCE", "0")

    codes = tmp_path / "codes.json"
    codes.write_text(json.dumps({"B": {"2": {"ccd": "NLE", "base": "L"}}}))
    args = _args(tmp_path, input_json=None, linker_chain="", peptide_sequence=" alg ",
                 residue_codes=str(codes), peptide_pocket=pocket, msa_cache_dir="",
                 msa_server_url=None, msa_mode="auto")
    monkeypatch.setattr(engine, "write_engine_state", lambda **state: state)
    monkeypatch.setattr(engine, "resolve_msa", lambda *args, **kwargs: None)
    work = tmp_path / "work"
    work.mkdir()
    path, state = run_engine(args, work)

    job = json.loads(path.read_text())[0]
    receptor, peptide = job["sequences"]
    if pocket:
        assert job["constraint"]["pocket"] == {
            "binder_chain": {"entity": 2, "copy": 1},
            "contact_residues": [{"entity": 1, "copy": 1, "position": 2}],
            "max_distance": 8.0,
        }
    else:
        assert "pocket" not in job.get("constraint", {})
    assert receptor["proteinChain"]["sequence"] == "AAA"
    assert peptide["proteinChain"] == {
        "sequence": "ALG", "count": 1, "modifications": [{"ptmPosition": 2, "ptmType": "CCD_NLE"}]
    }
    assert state["entity_chain_names"] == ["A", "B"]
    assert state["blind_peptide"] and state["mode"] == "fixed" and state["complete_from_reference"]


@pytest.mark.parametrize("blind,sequence", [(False, "ALG"), (True, "")])
def test_missing_peptide_requires_blind_sampling_and_sequence(tmp_path, blind, sequence):
    args = _args(tmp_path, input_json=None, linker_chain="", blind_peptide=blind, peptide_sequence=sequence)
    with pytest.raises(SystemExit, match="Receptor-only input"):
        run_engine(args, tmp_path)


@pytest.mark.parametrize("sequence,codes", [
    ("A?", {}), ("AA", {"3": {"ccd": "NLE", "base": "L"}}), ("AA", {"2": {"ccd": "NLE", "base": "L"}})
])
def test_invalid_blind_peptide_is_rejected(sequence, codes):
    from core.structure import ProteinChainData

    with pytest.raises(ValueError):
        ProteinChainData.from_sequence("B", sequence, codes)


def test_a_missing_chain_is_laid_along_trans_peptide_bonds():
    ref_pos, res_id, names, rows = _chain(4)
    coords = np.zeros((20, 3), dtype=np.float32)
    mask = np.zeros(20, dtype=np.float32)

    assert complete_reference_atoms(ref_pos, res_id, names, rows, coords, mask) == 20
    assert mask.tolist() == [1.0] * 20
    ca = [coords[index] for index, name in enumerate(names) if name == "CA"]
    assert all(3.6 < _distance(first, second) < 3.9 for first, second in zip(ca, ca[1:]))
    n = [coords[index] for index, name in enumerate(names) if name == "N"]
    assert all(1.40 < _distance(first, second) < 1.50 for first, second in zip(n, ca))
    reference_ca = np.array(_ALANINE["CA"])
    for residue in range(4):
        block = coords[rows[0] + residue * 5: rows[0] + residue * 5 + 5]
        expected = [np.linalg.norm(np.array(_ALANINE[name]) - reference_ca) for name in _NAMES]
        assert np.allclose([np.linalg.norm(atom - block[1]) for atom in block], expected, atol=1e-4)


def test_partially_matched_residues_are_completed_from_their_matched_atoms():
    ref_pos, res_id, names, rows = _chain(2)
    coords = np.zeros((10, 3), dtype=np.float32)
    mask = np.ones(10, dtype=np.float32)
    coords[5:] = ref_pos[5:] + 7.0
    coords[9] = 0.0
    mask[9] = 0.0

    assert complete_reference_atoms(ref_pos, res_id, names, rows, coords, mask) == 1
    assert mask.tolist() == [1.0] * 10
    reference_cb = np.array(_ALANINE["CB"]) + 7.0
    assert np.allclose(coords[9], reference_cb, atol=1e-4)


def test_atoms_without_an_anchor_stay_unmatched():
    ref_pos, res_id, names, rows = _chain(1)
    coords = np.zeros((5, 3), dtype=np.float32)
    mask = np.zeros(5, dtype=np.float32)

    assert complete_reference_atoms(ref_pos, res_id, names, rows, coords, mask) == 5
    assert mask.tolist() == [1.0] * 5
    assert np.allclose(coords, np.array([_ALANINE[name] for name in _NAMES]))

    coords = np.zeros((5, 3), dtype=np.float32)
    mask = np.zeros(5, dtype=np.float32)
    mask[:2] = 1.0
    assert complete_reference_atoms(ref_pos, res_id, names, rows, coords, mask) == 0
    assert mask.tolist() == [1.0, 1.0, 0.0, 0.0, 0.0]


def _state(monkeypatch, tmp_path, *, cyclic, constraints=None, flexible=False, blind=True):
    import core.peptide_engine as engine

    names = np.array(["N", "CA", "C", "O", "CB", "N", "CA", "C", "O"])
    info = {"entity_rows": {0: np.arange(5), 1: np.arange(5, 9)}, "res_id": np.array([1, 1, 1, 1, 1, 1, 1, 1, 1]),
            "elements": np.array([name[0] for name in names]), "atom_names": names, "asym": np.array([1] * 5 + [2] * 4),
            "comp_ids": np.array(["ALA"] * 5 + ["GLY"] * 4), "asym_to_entity": {1: 0, 2: 1}, "ref_pos": np.zeros((9, 3))}
    coords = np.arange(27, dtype=np.float32).reshape(9, 3)
    mask = np.ones(9, dtype=np.float32)
    monkeypatch.setattr(engine, "align_complex_init_coords", lambda *args, **kwargs: (coords, mask, info))
    monkeypatch.setattr(engine, "compute_free_chain_tfg_constraints", lambda *args, **kwargs: constraints)
    for name in ("compute_vdw_shell_constraints", "compute_stereo_peptide_bonds"):
        monkeypatch.setattr(engine, name, lambda *args, **kwargs: None)
    info["atom_to_token_idx"] = np.repeat([0, 1], [5, 4])
    for name, xyz in zip(("N", "C", "CB"), np.eye(3)):
        info["ref_pos"][np.flatnonzero(names == name)[0]] = xyz
    monkeypatch.setattr(engine, "mirrored_receptor", lambda *args: False)
    monkeypatch.setattr(engine, "receptor_template", lambda *args, **kwargs: {})
    pairs = parse_bond_pairs("B:1:N,B:1:C" if cyclic else "", ["B"])
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(tmp_path)
    state = engine.write_engine_state(
        input_json=tmp_path / "input.json", complex_path=tmp_path / "complex.pdb", entity_chain_names=["A", "B"],
        peptide_entity=1, linker_entity=None, covalent_bonds=[], staged_bond_pairs=pairs,
        blind_peptide=blind, score_only=False, mode="fit" if flexible else "fixed",
        complete_from_reference=False, work_dir=work)
    init = np.load(work / "init_coords.npz") if (work / "init_coords.npz").exists() else None
    pin = np.load(work / "pin_mask.npz") if (work / "pin_mask.npz").exists() else None
    return state, init, pin


def test_engine_state_starts_a_blind_binder_from_noise_and_pins_the_receptor(monkeypatch, tmp_path):
    import os

    bounds = {
        "pairwise_distance_index": np.array([[5], [6]]),
        "pairwise_distance_upper_bound": np.array([1.6]),
        "pairwise_distance_lower_bound": np.array([1.3]),
        "pairwise_distance_is_bond": np.array([1]),
        "pairwise_distance_is_angle": np.array([0]),
        "projected_rows": np.array([0]),
    }
    state, init, pin = _state(monkeypatch, tmp_path, cyclic=False, constraints=bounds)
    assert state["peptide_entity"] == 1 and state["linker_entity"] is None
    assert init["mask"].tolist() == [1.0] * 5 + [0.0] * 4
    assert pin["pin"].tolist() == [1.0] * 5 + [0.0] * 4
    assert np.array_equal(init["coords"][:5], state["coords"][:5])
    assert not np.any(init["coords"][5:])
    assert np.any(state["coords"][5:])
    assert os.environ["PROTENIX_INIT_COORDS_PATH"] == str(tmp_path / "work" / "init_coords.npz")
    assert os.environ["PROTENIX_PIN_MASK_PATH"] == str(tmp_path / "work" / "pin_mask.npz")


@pytest.mark.parametrize("blind", [True, False])
def test_flexible_receptor_has_no_pinned_atoms(monkeypatch, tmp_path, blind):
    import os

    monkeypatch.setenv("PROTENIX_PIN_MASK_PATH", "stale")
    monkeypatch.setenv("PROTENIX_INIT_COORDS_PATH", "stale")
    bounds = {
        "pairwise_distance_index": np.array([[5], [6]]),
        "pairwise_distance_upper_bound": np.array([1.6]),
        "pairwise_distance_lower_bound": np.array([1.2]),
        "pairwise_distance_is_bond": np.array([1]),
        "pairwise_distance_is_angle": np.array([0]),
        "projected_rows": np.array([0]),
    }
    state, init, pin = _state(monkeypatch, tmp_path, cyclic=False, constraints=bounds, flexible=True, blind=blind)
    assert pin is None and "PROTENIX_PIN_MASK_PATH" not in os.environ
    assert (init is None) == blind
    assert ("PROTENIX_INIT_COORDS_PATH" not in os.environ) == blind
    assert state["distance_bounds"] is not None
    with np.load(os.environ["PROTENIX_TFG_CONSTRAINTS_PATH"]) as graph:
        assert graph["flexible_receptor"].tolist() == [True] * 5 + [False] * 4
        assert "chi_atoms_0" not in graph


def test_engine_state_keeps_a_ring_seam_as_a_projected_bond(monkeypatch, tmp_path):
    import os

    seam = {"pairwise_distance_index": np.array([[5], [7]]),
            "pairwise_distance_upper_bound": np.array([1.4]), "pairwise_distance_lower_bound": np.array([1.2]),
            "pairwise_distance_is_bond": np.array([1]), "pairwise_distance_is_angle": np.array([0]),
            "projected_rows": np.array([0])}
    _state(monkeypatch, tmp_path, cyclic=True, constraints=seam)
    assert os.environ["PROTENIX_TFG_CONSTRAINTS_PATH"] == str(tmp_path / "work" / "tfg_constraints.npz")
    graph = np.load(os.environ["PROTENIX_TFG_CONSTRAINTS_PATH"])
    assert graph["planar_dihedral_index"].shape == (4, 0)
    assert graph["planar_dihedral_index"].dtype == np.int64
    assert set(map(frozenset, graph["bond_index"].T.tolist())) == {
        frozenset({5, 6}), frozenset({6, 7}), frozenset({7, 8}), frozenset({5, 7})}
    assert graph["bond_rotatable"].tolist() == [False] * 4
    assert graph["backbone"].tolist() == [True] * 4 + [False] + [True] * 4


def test_declared_bonds_resolve_staged_chains_and_take_element_rest_lengths():
    import core.peptide_engine as engine

    info = {"asym": np.array([1, 2, 2, 3]), "res_id": np.array([1, 1, 1, 1]),
            "atom_names": np.array(["N", "CA", "SG", "C1"]), "elements": np.array(["N", "C", "S", "C"])}
    pairs = [(("rec", 1, "N"), ("pep", 1, "CA")), (("pep", 1, "SG"), ("lnk", 1, "C1"))]

    assert engine._declared_bonds(info, pairs, ["rec", "pep", "lnk"]) == [(0, 1, 1.47), (2, 3, 1.81)]
    with pytest.raises(SystemExit, match="outside the assembled table"):
        engine._declared_bonds(info, [(("pep", 9, "SG"), ("lnk", 1, "C1"))], ["rec", "pep", "lnk"])


def test_a_cyclic_chain_keeps_its_head_to_tail_amide_plane():
    from core.constraints import compute_stereo_peptide_bonds

    info = {"asym": np.array([1] * 9), "res_id": np.repeat([1, 2, 3], 3),
            "atom_names": np.array(["N", "CA", "C"] * 3),
            "comp_ids": np.repeat(["ALA", "PRO", "GLY"], 3), "asym_to_entity": {1: 0}}

    linear = compute_stereo_peptide_bonds(info, np.ones(9))
    ring = compute_stereo_peptide_bonds(info, np.ones(9), cyclic=True)

    assert linear["stereo_bond_index"].tolist() == [[4], [5], [6], [7]]
    assert ring["stereo_bond_index"].tolist() == [[4, 7], [5, 8], [6, 0], [7, 1]]
    assert ring["stereo_bond_orientation"].tolist() == [1.0, 1.0]


def test_stock_job_bonds_resolve_to_auto_chain_letters():
    import core.peptide_engine as engine

    job = {"sequences": [{"proteinChain": {"sequence": "AAA", "count": 2}},
                         {"ligand": {"ligand": "ATP", "count": 1}},
                         {"proteinChain": {"sequence": "AAAAAA", "count": 1}}],
           "covalent_bonds": [
               {"entity1": 1, "copy1": 2, "position1": 1, "atom1": "N",
                "entity2": 3, "copy2": 1, "position2": 6, "atom2": "C"},
               {"entity1": 2, "copy1": 1, "position1": 1, "atom1": "[CZ2]",
                "entity2": 3, "copy2": 1, "position2": 3, "atom2": "SG"}]}

    assert engine._job_bond_refs(job) == [(("B", 1, "N"), ("D", 6, "C")), (("C", 1, "CZ2"), ("D", 3, "SG"))]
    assert engine._job_bond_refs(job, ["X", "Y", "Z", "P"]) == [
        (("Y", 1, "N"), ("P", 6, "C")), (("Z", 1, "CZ2"), ("P", 3, "SG"))]
    with pytest.raises(ValueError, match="unknown chain"):
        engine._job_bond_refs(job, ["X", "Y", "Z"])
    assert engine._job_bond_refs({"sequences": [{"proteinChain": {"sequence": "A"}}]}) == []


def test_complex_alignment_rebuilds_atoms_absent_from_the_source(tmp_path, monkeypatch):
    from core import alignment

    names = list(_ALANINE)
    info = {
        "entity_rows": {0: np.arange(len(names))},
        "elements": np.array(["N", "C", "C", "C", "O"]),
        "comp_ids": np.array(["ALA"] * len(names)),
        "asym": np.array([1] * len(names)),
        "res_id": np.array([1] * len(names)),
        "atom_names": np.array(names),
        "asym_to_entity": {1: 0},
        "atom_to_token_idx": np.zeros(len(names), dtype=np.int64),
        "ref_pos": np.array([_ALANINE[name] for name in names], dtype=np.float32),
    }
    monkeypatch.setattr(alignment, "assemble_atom_table", lambda job: info)
    job = tmp_path / "input.json"
    job.write_text(json.dumps([{"sequences": []}]))
    source = tmp_path / "receptor.pdb"
    source.write_text("".join(
        f"ATOM  {index + 1:5d} {name:<3}  ALA A   1    {_ALANINE[name][0]:8.3f}"
        f"{_ALANINE[name][1]:8.3f}{_ALANINE[name][2]:8.3f}  1.00  0.00           {name[0]}\n"
        for index, name in enumerate(("N", "CA", "C"))) + "END\n")

    coords, mask, table = alignment.align_complex_init_coords(job, source, ["A"])

    assert mask.tolist() == [1.0] * len(names)
    assert np.allclose(coords, info["ref_pos"], atol=1e-4)
    assert table["entity_chain_names"] == ["A"]
