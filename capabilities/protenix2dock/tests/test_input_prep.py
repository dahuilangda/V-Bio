"""CPU tests for the strict MSA resolution and SMILES canonicalization."""

from __future__ import annotations


from pathlib import Path

import pytest


def test_resolve_msa_without_server_returns_query_only(tmp_path):
    """No MSA server == the caller opted out: the official N_msa=1 contract
    (a query-only a3m), matching Protenix's optional-MSA semantics."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import resolve_msa

    out = resolve_msa("MKTLLLTLVV", "A", None, None, tmp_path)
    assert Path(out).exists()
    assert Path(out).read_text() == ">query\nMKTLLLTLVV\n"


def test_resolve_msa_length_mismatched_cache_raises(tmp_path):
    """A cached a3m whose first sequence disagrees with the query is data corruption and must fail loudly, not be silently reused"""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import resolve_msa

    cache = tmp_path / "cache"
    cache.mkdir()
    bad = ">x\nMKTAYIAKQR\n"
    from core.input_prep import _md5

    (cache / f"msa_{_md5('MKT')}.a3m").write_text(bad)
    with pytest.raises(ValueError, match="does not match"):
        resolve_msa("MKT", "A", cache, None, tmp_path / "scratch", msa_mode="env")


def test_fetch_msa_unrecognized_payload_raises(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import _fetch_msa_from_server

    class FakeRequests:
        @staticmethod
        def post(url, data=None, timeout=None):
            class R:
                status_code = 200

                def json(self):
                    return {"id": "t1"}

            return R()

        @staticmethod
        def get(url, timeout=None):
            class R:
                status_code = 200
                content = b"\x00\x01binary-garbage-not-a3m"

                def json(self):
                    return {"status": "COMPLETE"}

            return R()

    import types

    fake = types.ModuleType("requests")
    fake.post = FakeRequests.post
    fake.get = FakeRequests.get
    real = sys.modules.get("requests")
    sys.modules["requests"] = fake
    try:
        with pytest.raises(ValueError, match="not recognized"):
            _fetch_msa_from_server("MKT", "http://x", timeout=5)
    finally:
        if real is not None:
            sys.modules["requests"] = real


def _mini_table():
    """Assembled table (info, coords, mask) matching align_complex_init_coords."""
    import numpy as np

    asym = [1] * 8 + [2] * 10
    res_id = [1, 1, 1, 2, 2, 2, 3, 3] + [1, 1, 1, 1, 1, 2, 2, 2, 2, 2]
    atom_names = (
        ["N", "CA", "C", "N", "CA", "C", "N", "CA"]
        + ["N", "CA", "C", "CB", "OG", "N", "CA", "C", "CZ", "OH"]
    )
    elements = ["N", "C", "C", "N", "C", "C", "N", "C"] + [
        "N", "C", "C", "C", "O", "N", "C", "C", "C", "O"]
    comps = ["ALA"] * 8 + ["SER"] * 5 + ["TYR"] * 5
    xyz = (
        [(0.0, 0.0, 0.0), (1.5, 0.0, 0.0), (1.5, 1.5, 0.0),
         (1.5, 2.6, 0.0), (1.5, 4.1, 0.0), (1.5, 5.6, 0.0),
         (1.5, 6.7, 0.0), (1.5, 8.2, 0.0)]
        + [(7.0, 0.0, 0.0), (8.5, 0.0, 0.0), (8.5, 1.5, 0.0),
           (9.9, -0.4, 0.0), (11.0, 0.3, 0.0), (8.5, 2.6, 0.0),
           (8.5, 4.1, 0.0), (8.5, 5.6, 0.0), (7.1, 4.1, 0.0), (5.8, 4.1, 0.0)]
    )
    info = {
        "asym": np.asarray(asym),
        "res_id": np.asarray(res_id),
        "atom_names": np.asarray(atom_names),
        "elements": np.asarray(elements),
        "comp_ids": np.asarray(comps),
        "asym_to_entity": {1: 0, 2: 1},
        "entity_chain_names": ["A", "B"],
    }
    coords = np.asarray(xyz, dtype=np.float32)
    mask = np.ones(len(asym), dtype=np.float32)
    return info, coords, mask


def test_geometry_bonds_follow_the_chemical_graph():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _mini_table()
    out = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    assert out is not None
    idx = out["pairwise_distance_index"]
    assert idx.shape[0] == 2

    pairs = {frozenset((int(idx[0, k]), int(idx[1, k])))
             for k in range(idx.shape[1])}
    bonds = {frozenset((int(idx[0, k]), int(idx[1, k])))
             for k in range(idx.shape[1])
             if out["pairwise_distance_is_bond"][k] == 1}
    angles = {frozenset((int(idx[0, k]), int(idx[1, k])))
              for k in range(idx.shape[1])
              if out["pairwise_distance_is_angle"][k] == 1}

    expected_bonds = {
        frozenset((8, 9)), frozenset((9, 10)),
        frozenset((9, 11)), frozenset((11, 12)),
        frozenset((13, 14)), frozenset((14, 15)),
        frozenset((10, 13)),
    }
    assert expected_bonds <= bonds, f"missing bonds: {expected_bonds - bonds}"
    assert angles, "no angle constraints derived"
    assert pairs == bonds | angles
    assert frozenset((16, 17)) in bonds, "aromatic side chains carry their own bonds"
    chemistry = {k for k in range(idx.shape[1])
                 if out["pairwise_distance_is_bond"][k] or out["pairwise_distance_is_angle"][k]}
    assert set(map(int, out["projected_rows"])) == chemistry


def _disulfide_table():
    """CYS-GLY-CYS with the two thiols 2.05 A apart."""
    import numpy as np

    xyz = {
        ("B", 1, "N"): (0.0, 0.0, 0.0), ("B", 1, "CA"): (1.5, 0.0, 0.0),
        ("B", 1, "C"): (1.5, 1.5, 0.0), ("B", 1, "O"): (1.5, 2.6, 0.0),
        ("B", 1, "CB"): (2.9, -0.5, 0.0), ("B", 1, "SG"): (4.3, -0.6, 0.0),
        ("B", 2, "N"): (1.5, 2.6, 0.0), ("B", 2, "CA"): (1.5, 4.1, 0.0),
        ("B", 2, "C"): (1.5, 5.6, 0.0), ("B", 2, "O"): (1.5, 6.7, 0.0),
        ("B", 3, "N"): (1.5, 6.7, 0.0), ("B", 3, "CA"): (1.5, 8.2, 0.0),
        ("B", 3, "C"): (1.5, 9.7, 0.0), ("B", 3, "O"): (1.5, 10.8, 0.0),
        ("B", 3, "CB"): (2.9, 8.6, 0.0), ("B", 3, "SG"): (4.3, 1.45, 0.0),
    }
    keys = sorted(xyz)
    info = {"asym": np.asarray([2] * len(keys)),
            "res_id": np.asarray([k[1] for k in keys]),
            "atom_names": np.asarray([k[2] for k in keys]),
            "elements": np.asarray(["N", "C", "C", "O", "C", "S",
                                    "N", "C", "C", "O",
                                    "N", "C", "C", "O", "C", "S"]),
            "comp_ids": np.asarray(["CYS"] * 6 + ["GLY"] * 4 + ["CYS"] * 6),
            "asym_to_entity": {2: 1}, "entity_chain_names": ["A", "B"]}
    return info, np.asarray([xyz[k] for k in keys], dtype=np.float32), np.ones(len(keys), dtype=np.float32), keys


def _assert_disulfide_geometry(constraints, sg1, sg3, cb1, cb3):
    """Bond 2.05 A and both flanking angles at 104.5 degrees."""
    rows = _pair_rows(constraints)
    bond = rows[(sg1, sg3)]
    assert constraints["pairwise_distance_is_bond"][bond] == 1
    assert constraints["pairwise_distance_lower_bound"][bond] == pytest.approx(2.01)
    assert constraints["pairwise_distance_upper_bound"][bond] == pytest.approx(2.09)
    for pair in ((cb1, sg3), (sg1, cb3)):
        row = rows[pair]
        assert constraints["pairwise_distance_is_angle"][row] == 1
        assert constraints["pairwise_distance_lower_bound"][row] == pytest.approx(3.056 - 0.08, abs=2e-3)
        assert constraints["pairwise_distance_upper_bound"][row] == pytest.approx(3.056 + 0.08, abs=2e-3)


def test_geometry_bands_cover_disulfide_crosslink():
    """S-S (2.05 A) between non-consecutive residues must be a bond."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask, keys = _disulfide_table()
    out = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    cb1, sg1 = keys.index(("B", 1, "CB")), keys.index(("B", 1, "SG"))
    cb3, sg3 = keys.index(("B", 3, "CB")), keys.index(("B", 3, "SG"))
    _assert_disulfide_geometry(out, sg1, sg3, cb1, cb3)


def test_a_declared_disulfide_brings_its_bond_and_both_flanking_angles():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import add_declared_bonds
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask, keys = _disulfide_table()
    cb1, sg1 = keys.index(("B", 1, "CB")), keys.index(("B", 1, "SG"))
    cb3, sg3 = keys.index(("B", 3, "CB")), keys.index(("B", 3, "SG"))
    base = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, detect_disulfides=False)
    assert {(cb1, sg3), (sg1, cb3)}.isdisjoint(_pair_rows(base))

    merged = add_declared_bonds(base, info, [(sg1, sg3, 2.05)])

    _assert_disulfide_geometry(merged, sg1, sg3, cb1, cb3)


def test_geometry_bands_reject_chemically_impossible_pairs():
    """A deformed input (two backbone oxygens 1.5 A apart) is not a bond."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core.input_prep import compute_free_chain_tfg_constraints

    keys = [("B", 1, "C"), ("B", 1, "O"), ("B", 2, "N"), ("B", 2, "CA"),
            ("B", 2, "OXT")]
    xyz = [(0.0, 0.0, 0.0), (1.25, 0.0, 0.0),
           (1.5, 1.33, 0.0), (1.5, 2.9, 0.0), (1.9, -0.9, 0.0)]
    info = {"asym": np.asarray([2] * len(keys)),
            "res_id": np.asarray([k[1] for k in keys]),
            "atom_names": np.asarray([k[2] for k in keys]),
            "elements": np.asarray(["C", "O", "N", "C", "O"]),
            "comp_ids": np.asarray(["ASP"] * 5),
            "asym_to_entity": {2: 1}, "entity_chain_names": ["A", "B"]}
    coords = np.asarray(xyz, dtype=np.float32)
    mask = np.ones(len(keys), dtype=np.float32)
    out = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    idx = out["pairwise_distance_index"]
    bond_pairs = {frozenset((int(idx[0, k]), int(idx[1, k])))
                  for k in range(idx.shape[1])
                  if out["pairwise_distance_is_bond"][k] == 1}
    o1 = keys.index(("B", 1, "O"))
    oxt = keys.index(("B", 2, "OXT"))
    c1 = keys.index(("B", 1, "C"))
    assert frozenset((o1, oxt)) not in bond_pairs, "O-O must not be a bond"
    assert frozenset((c1, o1)) in bond_pairs, "C=O must be a bond"


def _cyclic_table():
    """Chain A (entity 0): pinned backbone; chain B (entity 1): three ALA
    residues with N, CA, C, O each."""
    import numpy as np

    names = ["N", "CA", "C"] * 3 + ["N", "CA", "C", "O"] * 3
    asym = [1] * 9 + [2] * 12
    res_id = [1, 1, 1, 2, 2, 2, 3, 3, 3] + [r for r in (1, 2, 3) for _ in range(4)]
    xyz = [(float(i * 1.5), 0.0, 0.0) for i in range(21)]
    info = {
        "asym": np.asarray(asym),
        "res_id": np.asarray(res_id),
        "atom_names": np.asarray(names),
        "elements": np.asarray([name[0] for name in names]),
        "comp_ids": np.asarray(["ALA"] * 21),
        "asym_to_entity": {1: 0, 2: 1},
        "entity_chain_names": ["A", "B"],
    }
    return info, np.asarray(xyz, dtype=np.float32), np.ones(21, dtype=np.float32)


def test_ring_closure_is_tracked_as_a_bond_with_flanking_angles():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _cyclic_table()
    out = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, cyclic_chains=True)
    index = out["pairwise_distance_index"]
    rows = list(map(int, out["projected_rows"]))
    pairs = {frozenset((int(index[0, r]), int(index[1, r]))): r for r in rows}

    seam = pairs[frozenset((19, 9))]
    assert out["pairwise_distance_is_bond"][seam] == 1
    assert float(out["pairwise_distance_lower_bound"][seam]) == pytest.approx(1.29)
    assert float(out["pairwise_distance_upper_bound"][seam]) == pytest.approx(1.37)
    for flanking in (frozenset((9, 18)), frozenset((9, 20)), frozenset((19, 10))):
        assert out["pairwise_distance_is_angle"][pairs[flanking]] == 1
        assert pairs[flanking] in rows


def test_restrict_to_projected_keeps_the_chain_chemistry_and_the_steric_floors():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core.constraints import compute_steric_constraints, restrict_to_projected
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _cyclic_table()
    cyclic = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, cyclic_chains=True)
    steric = compute_steric_constraints(cyclic, info, range(9, 21))
    combined = {
        **cyclic,
        "pairwise_distance_index": np.concatenate([cyclic["pairwise_distance_index"], steric["pairwise_distance_index"]], axis=1),
        **{key: np.concatenate([cyclic[key], steric[key]]) for key in (
            "pairwise_distance_upper_bound", "pairwise_distance_lower_bound",
            "pairwise_distance_is_bond", "pairwise_distance_is_angle")},
    }
    kept = dict(combined)

    assert restrict_to_projected(kept) == len(cyclic["projected_rows"])
    assert kept["pairwise_distance_index"].shape == combined["pairwise_distance_index"].shape
    assert "projected_rows" not in kept
    assert restrict_to_projected(None) == 0


def test_steric_floors_follow_the_bond_graph():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import compute_steric_constraints
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _mini_table()
    chemistry = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    steric = compute_steric_constraints(chemistry, info, range(8, 18))
    related = {frozenset(map(int, pair)) for pair in chemistry["pairwise_distance_index"].T}
    lower = {frozenset(map(int, pair)): float(bound) for pair, bound in zip(
        steric["pairwise_distance_index"].T, steric["pairwise_distance_lower_bound"])}

    assert not lower.keys() & related
    assert len(lower) == 45 - len(related)
    assert {pair for pair, bound in lower.items() if bound == pytest.approx(2.4)} == {
        frozenset(pair) for pair in ((8, 13), (8, 12), (9, 14), (10, 12), (10, 15), (11, 13))}
    assert lower[frozenset((11, 14))] == pytest.approx(3.0)
    assert lower[frozenset((8, 15))] == pytest.approx(2.85)
    assert lower[frozenset((12, 15))] == pytest.approx(2.82)
    assert lower[frozenset((8, 17))] == pytest.approx(2.67)
    assert lower[frozenset((12, 17))] == pytest.approx(2.64)


def test_the_interchain_shell_keeps_each_element_pair_clear_of_its_clash_overlap():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import compute_vdw_shell_constraints
    from core.geometry_tables import vdw_radii

    info, _, _ = _mini_table()
    shell = compute_vdw_shell_constraints(info, range(8, 18))
    lower = {frozenset(map(int, pair)): float(bound) for pair, bound in zip(
        shell["pairwise_distance_index"].T, shell["pairwise_distance_lower_bound"])}

    assert len(lower) == 10 * 8
    assert lower[frozenset((8, 0))] == pytest.approx(2.70) and lower[frozenset((8, 1))] == pytest.approx(2.85)
    assert lower[frozenset((12, 0))] == pytest.approx(2.67) and lower[frozenset((11, 2))] == pytest.approx(3.0)
    assert vdw_radii(["C", "s", "BR", "X"]).tolist() == [1.70, 1.80, 1.85, 1.80]


def test_steric_floors_span_a_declared_bond_and_a_ring_closure(monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import add_declared_bonds, compute_steric_constraints
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _linker_table(monkeypatch)
    base = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    merged = add_declared_bonds(base, info, [(8, 9, 1.81)])
    steric = compute_steric_constraints(merged, info, range(3, 12))
    floors = {frozenset(map(int, pair)): float(bound) for pair, bound in zip(
        steric["pairwise_distance_index"].T, steric["pairwise_distance_lower_bound"])}
    assert {frozenset((7, 9)), frozenset((8, 10))}.isdisjoint(floors)
    assert floors[frozenset((7, 10))] == pytest.approx(2.4) and floors[frozenset((4, 9))] == pytest.approx(2.4)
    assert floors[frozenset((5, 9))] == pytest.approx(3.0) and floors[frozenset((6, 10))] == pytest.approx(2.82)
    assert floors[frozenset((3, 10))] == pytest.approx(2.85)
    assert not any(0 in pair or 1 in pair or 2 in pair for pair in floors)

    info, coords, mask = _cyclic_table()
    cyclic = add_declared_bonds(
        compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, cyclic_chains=True),
        info, [(19, 9, 1.33)])
    steric = compute_steric_constraints(cyclic, info, range(9, 21))
    floors = {frozenset(map(int, pair)): float(bound) for pair, bound in zip(
        steric["pairwise_distance_index"].T, steric["pairwise_distance_lower_bound"])}
    assert floors[frozenset((20, 10))] == pytest.approx(2.4) and floors[frozenset((18, 10))] == pytest.approx(2.4)
    assert floors[frozenset((17, 10))] == pytest.approx(2.85)


def test_the_restriction_leaves_a_non_standard_residue_to_the_featurizer(monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core.constraints import restrict_to_projected
    from core.input_prep import compute_free_chain_tfg_constraints

    from core import constraints
    from core.ccd import CcdComponent

    graph = CcdComponent("L01", bonds=[("N", "CA"), ("CA", "C"), ("C", "SD")])
    monkeypatch.setattr(constraints, "component", lambda name: graph)
    names = ["N", "CA", "C", "SD", "N", "CA", "C"]
    info = {"asym": np.asarray([2] * 7), "res_id": np.asarray([1] * 4 + [2] * 3),
            "atom_names": np.asarray(names), "elements": np.asarray([name[0] for name in names]),
            "comp_ids": np.asarray(["L01"] * 4 + ["ALA"] * 3), "asym_to_entity": {2: 1}}
    coords = np.asarray([(0.0, 0.0, 0.0), (1.45, 0.0, 0.0), (2.95, 0.0, 0.0), (4.75, 0.0, 0.0),
                         (4.42, 1.33, 0.0), (4.09, 2.79, 0.0), (2.62, 3.12, 0.0)], dtype=np.float32)
    out = compute_free_chain_tfg_constraints(info, coords, np.ones(7), free_entities={1})
    inside = {frozenset(pair) for pair in ((0, 1), (1, 2), (2, 3), (0, 2), (1, 3))}
    chemistry = (out["pairwise_distance_is_bond"] + out["pairwise_distance_is_angle"]).astype(bool)
    projected = set(map(int, out["projected_rows"]))

    assert projected == {k for k in range(chemistry.size) if chemistry[k]} - {
        k for k in range(chemistry.size) if frozenset(out["pairwise_distance_index"][:, k]) in inside}
    kept = dict(out)
    assert restrict_to_projected(kept) == len(projected)
    assert kept["pairwise_distance_index"].shape[1] == out["pairwise_distance_index"].shape[1] - len(inside)
    assert not inside & {frozenset(pair) for pair in kept["pairwise_distance_index"].T.tolist()}


def _linker_table(monkeypatch):
    """Chain A (entity 0): pinned backbone; chain B (entity 1): CYS followed
    by a three-atom linker residue."""
    import numpy as np

    from core import constraints
    from core.ccd import CcdComponent

    graph = CcdComponent("L01", bonds=[("CD", "C1"), ("C1", "C2")])
    monkeypatch.setattr(constraints, "component", lambda name: graph)
    names = ["N", "CA", "C"] + ["N", "CA", "C", "O", "CB", "SG", "CD", "C1", "C2"]
    asym = [1] * 3 + [2] * 9
    res_id = [1, 1, 1] + [1] * 6 + [2] * 3
    xyz = [(0.0, 0.0, 0.0), (1.5, 0.0, 0.0), (3.0, 0.0, 0.0)] + [
        (0.0, 5.0, 0.0), (1.5, 5.0, 0.0), (3.0, 5.0, 0.0), (3.0, 6.3, 0.0),
        (1.5, 3.7, 0.0), (2.8, 3.0, 0.0), (5.5, 3.0, 0.0), (7.0, 3.0, 0.0), (8.5, 3.0, 0.0)]
    info = {
        "asym": np.asarray(asym),
        "res_id": np.asarray(res_id),
        "atom_names": np.asarray(names),
        "elements": np.asarray([name[0] for name in names]),
        "comp_ids": np.asarray(["ALA"] * 3 + ["CYS"] * 6 + ["L01"] * 3),
        "asym_to_entity": {1: 0, 2: 1},
        "entity_chain_names": ["A", "B"],
    }
    return info, np.asarray(xyz, dtype=np.float32), np.ones(12, dtype=np.float32)


def _pair_rows(constraints):
    return {tuple(sorted(map(int, column))): position
            for position, column in enumerate(constraints["pairwise_distance_index"].T)}


def test_a_declared_bond_is_a_projected_bond_with_the_angles_it_encloses(monkeypatch):
    import numpy as np
    from core.constraints import add_declared_bonds
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _linker_table(monkeypatch)
    base = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    merged = add_declared_bonds(base, info, [(8, 9, 1.81)])
    pairs = _pair_rows(merged)
    projected = set(map(int, merged["projected_rows"]))

    bond = pairs[(8, 9)]
    assert merged["pairwise_distance_is_bond"][bond] == 1
    assert merged["pairwise_distance_lower_bound"][bond] == pytest.approx(1.77)
    assert merged["pairwise_distance_upper_bound"][bond] == pytest.approx(1.85)
    for pair in ((7, 9), (8, 10)):
        assert pair not in _pair_rows(base)
        assert merged["pairwise_distance_is_angle"][pairs[pair]] == 1
    assert merged["pairwise_distance_lower_bound"][pairs[(7, 9)]] == pytest.approx(2.773 - 0.08, abs=2e-3)
    for pair in ((8, 9), (7, 9), (8, 10), (7, 8), (9, 10), (9, 11)):
        assert pairs[pair] in projected


def test_a_closure_angle_at_a_carbon_follows_the_hybridization_of_its_template(monkeypatch):
    import numpy as np
    from rdkit import Chem
    from core import ccd
    from core.constraints import add_declared_bonds
    from core.input_prep import compute_free_chain_tfg_constraints

    arm = Chem.MolFromSmiles("CC(C)C")
    arm.atom_map = {"C1": 0, "CD": 1, "C2": 2}
    monkeypatch.setattr(ccd, "ccd_templates", lambda: {"L01": arm})
    info, coords, mask = _linker_table(monkeypatch)
    base = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})

    merged = add_declared_bonds(base, info, [(8, 9, 1.81)])

    row = _pair_rows(merged)[(8, 10)]
    assert merged["pairwise_distance_is_angle"][row] == 1
    assert merged["pairwise_distance_lower_bound"][row] == pytest.approx(2.725 - 0.08, abs=2e-3)
    assert merged["pairwise_distance_upper_bound"][row] == pytest.approx(2.725 + 0.08, abs=2e-3)


def test_declared_bonds_form_a_channel_on_their_own_and_survive_the_restriction(monkeypatch):
    import numpy as np
    from core.constraints import add_declared_bonds, restrict_to_projected
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _linker_table(monkeypatch)

    assert add_declared_bonds(None, info, []) is None
    bare = add_declared_bonds(None, info, [(8, 9, 1.81)])
    assert bare["pairwise_distance_index"].shape == (2, 1)

    base = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    merged = add_declared_bonds(base, info, [(8, 9, 1.81)])
    kept = dict(merged)
    projected = len(merged["projected_rows"])

    assert restrict_to_projected(kept) == projected > len(base["projected_rows"])
    assert kept["pairwise_distance_index"].shape == merged["pairwise_distance_index"].shape


def _topology(monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    import core.topology as topology
    from core.ccd import CcdComponent

    components = {
        "ALA": CcdComponent("ALA", bonds=[("N", "CA"), ("CA", "C"), ("C", "O"), ("CA", "CB")],
                            rotatable_bonds=frozenset({("CA", "CB")})),
        "CYS": CcdComponent("CYS", bonds=[("N", "CA"), ("CA", "C"), ("C", "O"), ("CA", "CB"), ("CB", "SG")],
                            rotatable_bonds=frozenset({("CA", "CB"), ("CB", "SG")})),
    }
    monkeypatch.setattr(topology, "component", components.get)
    names = np.array(["N", "CA", "C", "O", "CB"] * 2 + ["N", "CA", "C", "O", "CB", "SG"] * 2)
    coords = np.arange(len(names) * 3, dtype=np.float32).reshape(-1, 3).cumsum(axis=0)
    coords[15], coords[21] = (0.0, 0.0, 0.0), (2.05, 0.0, 0.0)
    info = {"asym": np.array([1] * 10 + [2] * 12),
            "res_id": np.array([1] * 5 + [2] * 5 + [1] * 6 + [2] * 6),
            "atom_names": names, "comp_ids": np.array(["ALA"] * 10 + ["CYS"] * 12),
            "elements": np.array([name[0] for name in names])}
    return info, coords, np.ones(len(names))


def test_the_bond_graph_covers_every_bond_that_touches_an_unpinned_atom(monkeypatch):
    import numpy as np
    from core.topology import free_atom_bonds

    info, coords, mask = _topology(monkeypatch)
    pin = np.array([1.0] * 5 + [0.0] * 11 + [1.0] * 6)
    graph = free_atom_bonds(info, coords, mask, pin, [(9, 20)])

    bonds = {frozenset(map(int, pair)): bool(rotates)
             for pair, rotates in zip(graph["bond_index"].T, graph["bond_rotatable"])}
    assert bonds == {frozenset({5, 6}): False, frozenset({6, 7}): False, frozenset({7, 8}): False,
                     frozenset({6, 9}): True, frozenset({2, 5}): False,
                     frozenset({10, 11}): False, frozenset({11, 12}): False, frozenset({12, 13}): False,
                     frozenset({11, 14}): True, frozenset({14, 15}): True, frozenset({12, 16}): False,
                     frozenset({15, 21}): True, frozenset({9, 20}): False}
    assert graph["backbone"].tolist() == [name in {"N", "CA", "C", "O"} for name in info["atom_names"]]


def test_the_bond_graph_is_empty_without_unpinned_atoms(monkeypatch):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.topology import free_atom_bonds

    info, coords, mask = _topology(monkeypatch)
    assert free_atom_bonds(info, coords, mask, mask, []) is None


def test_the_bismuth_thiolate_bond_has_its_own_rest_length():
    from core.geometry_tables import ideal_bond_length

    assert ideal_bond_length("BI", "S") == 2.55
    assert ideal_bond_length("S", "C") == 1.81


def _template(smiles, names):
    from rdkit import Chem

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    mol.atom_map = {name: index for index, name in enumerate(names + ["H"] * (mol.GetNumAtoms() - len(names)))}
    return mol


_PHE = ["N", "CA", "CB", "CG", "CD1", "CD2", "CE1", "CE2", "CZ"]
_TYR = ["N", "CA", "CB", "CG", "CD1", "CD2", "CE1", "CE2", "CZ", "OH"]
_ASN = ["N", "CA", "CB", "CG", "OD1", "ND2"]
_THR = ["N", "CA", "CB", "OG1", "CG2"]


def _coplanar_labels(monkeypatch, residues, free_entities=None):
    import sys

    import numpy as np

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import ccd
    from core.constraints import compute_planar_dihedrals

    monkeypatch.setattr(ccd, "ccd_templates", lambda: {
        "PHE": _template("NCCc1ccccc1", _PHE), "TYR": _template("NCCc1ccccc1O", _TYR),
        "ASN": _template("NCCC(=O)N", _ASN), "THR": _template("NCC(O)C", _THR)})
    info = {
        "asym": np.array([index + 1 for index, names in enumerate(residues.values()) for _ in names]),
        "res_id": np.ones(sum(map(len, residues.values())), dtype=int),
        "comp_ids": np.array([comp for comp, names in residues.items() for _ in names]),
        "atom_names": np.array([name for names in residues.values() for name in names]),
        "asym_to_entity": {index + 1: index for index in range(len(residues))},
    }
    rows = compute_planar_dihedrals(info, free_entities=free_entities)
    if rows is None:
        return None
    return [[str(info["atom_names"][row]) for row in quad] for quad in rows["planar_dihedral_index"].T.tolist()]


def _ring_turns(names):
    ring = names[3:9]
    return sorted(sorted(ring[(k + step) % 6] for step in range(4)) for k in range(6))


def test_coplanar_rows_cover_conjugated_rings_and_sp2_centres(monkeypatch):
    labels = _coplanar_labels(monkeypatch, {"PHE": _PHE, "TYR": _TYR, "ASN": _ASN, "THR": _THR})

    assert sorted(sorted(quad) for quad in labels[:6]) == _ring_turns(_PHE)
    assert sorted(labels[6]) == ["CB", "CD1", "CG", "CZ"]
    assert sorted(sorted(quad) for quad in labels[7:13]) == _ring_turns(_TYR)
    assert [sorted(quad) for quad in labels[13:]] == [
        ["CB", "CD1", "CG", "CZ"], ["CE2", "CG", "CZ", "OH"], ["CB", "CG", "ND2", "OD1"]]


def test_coplanar_rows_need_every_atom_and_follow_the_free_entities(monkeypatch):
    labels = _coplanar_labels(monkeypatch, {"TYR": _TYR[:-1]})
    assert sorted(sorted(quad) for quad in labels[:6]) == _ring_turns(_TYR)
    assert [sorted(quad) for quad in labels[6:]] == [["CB", "CD1", "CG", "CZ"]]
    assert len(_coplanar_labels(monkeypatch, {"PHE": _PHE, "THR": _THR}, free_entities={0})) == 7
    assert _coplanar_labels(monkeypatch, {"PHE": _PHE, "THR": _THR}, free_entities={1}) is None
