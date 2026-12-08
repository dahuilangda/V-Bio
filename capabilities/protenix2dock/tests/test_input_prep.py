"""CPU tests for the strict MSA resolution and SMILES canonicalization.

Run: <protenix venv> -m pytest tests/ -q
"""

from __future__ import annotations
import inspect

import json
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
    """A cached a3m whose first sequence disagrees with the query is data
    corruption and must fail loudly, not be silently reused (only checked
    when a cache dir is supplied)."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.input_prep import resolve_msa

    cache = tmp_path / "cache"
    cache.mkdir()
    bad = ">x\nMKTAYIAKQR\n"
    from core.input_prep import _md5

    (cache / f"msa_{_md5('MKT')}.a3m").write_text(bad)
    with pytest.raises(ValueError, match="does not match"):
        # explicit env tier: its cache name (msa_<h>.a3m) is the one written above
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


def test_canonicalize_smiles_strips_cx_annotations():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from generate_structure_shards import canonicalize_smiles

    assert canonicalize_smiles("CCO") == "CCO"
    assert canonicalize_smiles("CCO |w:11.11|") == "CCO"
    with pytest.raises(ValueError):
        canonicalize_smiles("!!not smiles!!")


def _mini_staged_pdb(tmp_path: Path) -> Path:
    """3-residue receptor (A) + 2-residue peptide (B), ideal-ish geometry."""
    lines = ["HEADER    MINI"]
    # chain A: ALA-ALA-ALA stacked along +z (bonds ~1.5 A)
    atoms_a = [
        ("N", 1, (0.0, 0.0, 0.0), "N"),
        ("CA", 1, (1.5, 0.0, 0.0), "C"),
        ("C", 1, (1.5, 1.5, 0.0), "C"),
        ("N", 2, (1.5, 2.6, 0.0), "N"),
        ("CA", 2, (1.5, 4.1, 0.0), "C"),
        ("C", 2, (1.5, 5.6, 0.0), "C"),
        ("N", 3, (1.5, 6.7, 0.0), "N"),
        ("CA", 3, (1.5, 8.2, 0.0), "C"),
    ]
    # chain B: SER-TYR peptide 6 A off chain A in x; TYR OH 1.4 A from A:CA1 (hard clash)
    ox = 7.0
    atoms_b = [
        ("N", 1, (ox, 0.0, 0.0), "N"),
        ("CA", 1, (ox + 1.5, 0.0, 0.0), "C"),
        ("C", 1, (ox + 1.5, 1.5, 0.0), "C"),
        ("CB", 1, (ox + 2.9, -0.4, 0.0), "C"),
        ("OG", 1, (ox + 4.0, 0.3, 0.0), "O"),
        ("N", 2, (ox + 1.5, 2.6, 0.0), "N"),
        ("CA", 2, (ox + 1.5, 4.1, 0.0), "C"),
        ("C", 2, (ox + 1.5, 5.6, 0.0), "C"),
        ("CZ", 2, (ox + 0.1, 4.1, 0.0), "C"),
        ("OH", 2, (ox - 1.2, 4.1, 0.0), "O"),  # 1.3 A from A:CA2 at x=1.5
    ]
    serial = 1
    for chain, residues in (("A", atoms_a), ("B", atoms_b)):
        for name, resi, (x, y, z), elem in residues:
            lines.append(
                f"ATOM  {serial:5d} {name:>4s} {'ALA' if chain == 'A' else ('SER' if resi == 1 else 'TYR'):>3s} {chain}{resi:4d}    "
                f"{x:8.3f}{y:8.3f}{z:8.3f}  1.00 50.00          {elem:>2s}")
            serial += 1
        lines.append("TER")
    lines.append("END")
    path = tmp_path / "mini.pdb"
    path.write_text("\n".join(lines) + "\n")
    return path


def _mini_table():
    """Assembled table (info, coords, mask) matching align_complex_init_coords.

    Chain A (entity 0): 3 residues x backbone; chain B (entity 1): SER-TYR
    with full side chains; the TYR OH sits 1.3 A from A:CA2 (hard clash).
    """
    import numpy as np

    asym = [1] * 8 + [2] * 10
    res_id = [1, 1, 1, 2, 2, 2, 3, 3] + [1, 1, 1, 1, 1, 2, 2, 2, 2, 2]
    atom_names = (
        ["N", "CA", "C", "N", "CA", "C", "N", "CA"]
        + ["N", "CA", "C", "CB", "OG", "N", "CA", "C", "CZ", "OH"]
    )
    elements = ["N", "C", "C", "N", "C", "C", "N", "C"] + [
        "N", "C", "C", "C", "O", "N", "C", "C", "C", "O"]
    xyz = (
        [(0.0, 0.0, 0.0), (1.5, 0.0, 0.0), (1.5, 1.5, 0.0),
         (1.5, 2.6, 0.0), (1.5, 4.1, 0.0), (1.5, 5.6, 0.0),
         (1.5, 6.7, 0.0), (1.5, 8.2, 0.0)]
        + [(7.0, 0.0, 0.0), (8.5, 0.0, 0.0), (8.5, 1.5, 0.0),
           (9.9, -0.4, 0.0), (11.0, 0.3, 0.0), (8.5, 2.6, 0.0),
           (8.5, 4.1, 0.0), (8.5, 5.6, 0.0), (7.1, 4.1, 0.0), (5.8, 4.1, 0.0)]
    )
    comps = (["ALA"] * 3 + ["ALA"] * 0) + ["ALA"] * 0  # chain A all ALA
    comps = ["ALA", "ALA", "ALA", "ALA", "ALA", "ALA", "ALA", "ALA",
             "SER", "SER", "SER", "SER", "SER", "TYR", "TYR", "TYR", "TYR", "TYR"]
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




def test_ligand_covalent_bands_from_rdkit_graph(tmp_path):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from core.input_prep import compute_ligand_covalent_bands

    mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    AllChem.EmbedMolecule(mol, randomSeed=7)
    mol = Chem.RemoveHs(mol)
    rows = np.arange(10, 13)  # assembled rows arbitrary
    out = compute_ligand_covalent_bands(rows, mol)
    assert out is not None
    idx, up, lo = out
    assert len(idx) == 2  # C-C + C-O
    assert np.isin(idx, rows).all()
    assert lo.min() >= 0.5
    assert compute_ligand_covalent_bands(np.array([]), mol) is None



def test_ligand_bands_strip_hydrogens_before_graph():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from core.input_prep import compute_ligand_covalent_bands

    mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    AllChem.EmbedMolecule(mol, randomSeed=7)
    heavy = Chem.RemoveHs(mol)
    rows = np.arange(10, 10 + heavy.GetNumAtoms())
    out = compute_ligand_covalent_bands(rows, mol)  # H-carrying input
    assert out is not None
    idx, up, lo = out
    assert len(idx) == 2 and np.isin(idx, rows).all()
    # a molecule whose heavy count mismatches the rows is rejected
    assert compute_ligand_covalent_bands(rows[:-1], mol) is None



def _mini_table():
    """Assembled table (info, coords, mask) matching align_complex_init_coords.

    Chain A (entity 0): 3 residues x backbone; chain B (entity 1): SER-TYR
    with full side chains; the TYR OH sits 1.3 A from A:CA2 (hard clash).
    """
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
    assert idx.shape[0] == 2  # [2, M]

    pairs = {frozenset((int(idx[0, k]), int(idx[1, k])))
             for k in range(idx.shape[1])}
    bonds = {frozenset((int(idx[0, k]), int(idx[1, k])))
             for k in range(idx.shape[1])
             if out["pairwise_distance_is_bond"][k] == 1}
    angles = {frozenset((int(idx[0, k]), int(idx[1, k])))
              for k in range(idx.shape[1])
              if out["pairwise_distance_is_angle"][k] == 1}

    expected_bonds = {
        frozenset((8, 9)), frozenset((9, 10)),      # SER N-CA, CA-C
        frozenset((9, 11)), frozenset((11, 12)),    # SER CA-CB, CB-OG
        frozenset((13, 14)), frozenset((14, 15)),   # TYR N-CA, CA-C
        frozenset((16, 17)),                         # TYR CZ-OH
        frozenset((10, 13)),                         # peptide C-N
    }
    assert expected_bonds <= bonds, f"missing bonds: {expected_bonds - bonds}"
    assert angles, "no angle constraints derived"
    assert bonds | angles == pairs  # every pair is bond or angle


def test_geometry_bands_cover_disulfide_crosslink():
    """S-S (2.05 A) between non-consecutive residues must be a bond."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from core.input_prep import compute_free_chain_tfg_constraints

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
    coords = np.asarray([xyz[k] for k in keys], dtype=np.float32)
    mask = np.ones(len(keys), dtype=np.float32)
    out = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    idx = out["pairwise_distance_index"]
    sg1 = keys.index(("B", 1, "SG"))
    sg3 = keys.index(("B", 3, "SG"))
    found = next(k for k in range(idx.shape[1])
                 if {int(idx[0, k]), int(idx[1, k])} == {sg1, sg3})
    assert out["pairwise_distance_is_bond"][found] == 1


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


def test_ligand_bands_from_rdkit_graph():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from core.input_prep import compute_ligand_covalent_bands

    mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    AllChem.EmbedMolecule(mol, randomSeed=7)
    heavy = Chem.RemoveHs(mol)
    rows = np.arange(10, 10 + heavy.GetNumAtoms())
    idx, up, lo = compute_ligand_covalent_bands(rows, mol)
    assert len(idx) == 2 and np.isin(idx, rows).all()
    assert compute_ligand_covalent_bands(np.array([]), mol) is None


def test_ligand_bands_reject_mismatched_heavy_atom_count():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    from rdkit import Chem
    from rdkit.Chem import AllChem
    from core.input_prep import compute_ligand_covalent_bands

    mol = Chem.AddHs(Chem.MolFromSmiles("CCO"))
    AllChem.EmbedMolecule(mol, randomSeed=7)
    rows = np.arange(10, 13)  # 3 rows vs 3 heavy atoms after RemoveHs -> OK
    assert compute_ligand_covalent_bands(rows, mol) is not None
    assert compute_ligand_covalent_bands(rows[:2], mol) is None  # mismatch


def test_clash_guard_pairs_full_crossproduct_and_guard_floor():
    """The per-step pin-aware clash guard covers the FULL receptor x
    free-chain pair set (blind inpainting discards the staged pose, so a
    staged-neighbourhood subset would miss the actual site) and floors at
    the 2.6 A deep-burial guard, not a 3.1 A packing shell (the packing
    band belongs to the denoiser's prior)."""
    import numpy as np
    from core.constraints import compute_ccd_bond_bands

    # 2 receptor residues + 2 free-chain residues, staged 100 A apart:
    # the old 12 A staged filter returned an empty clash set here.
    info = {
        "asym": np.array([0, 0, 1, 1]),
        "res_id": np.array([1, 1, 1, 1]),
        "atom_names": np.array(["CA", "CB", "N", "CA"]),
        "comp_ids": np.array(["ALA", "ALA", "GLY", "GLY"]),
        "elements": np.array(["C", "C", "N", "C"]),
        "asym_to_entity": {0: 0, 1: 1},
    }
    coords = np.array(
        [[0.0, 0.0, 0.0], [1.5, 0.0, 0.0],
         [100.0, 0.0, 0.0], [101.5, 0.0, 0.0]], dtype=np.float64)
    mask = np.ones(4)
    out = compute_ccd_bond_bands(info, coords, mask, free_entities={1})
    assert out is not None
    _idx, _up, _lo, clash_index, clash_lower, _rigid, _aro = out
    assert clash_index is not None and clash_lower is not None
    # full cross product: 2 receptor atoms x 2 free-chain atoms, all at
    # the inter-chain guard floor
    assert clash_index.shape == (4, 2)
    assert np.allclose(clash_lower, 2.6, atol=1e-6)

    # separate the free-chain residues: the |i-j|>=2 intra-chain pair
    # joins at the tighter 2.4 floor (deep-burial only; real turns pack
    # down to ~2.4)
    info["res_id"] = np.array([1, 3, 1, 3])
    out2 = compute_ccd_bond_bands(info, coords, mask, free_entities={1})
    idx2, floors2 = out2[3], out2[4]
    intra = [k for k, (a, b) in enumerate(idx2.tolist())
             if info["asym"][a] == info["asym"][b]]
    assert intra and all(
        np.isclose(floors2[k], 2.4, atol=1e-6) for k in intra)
    inter = [k for k in range(len(floors2)) if k not in intra]
    assert all(np.isclose(floors2[k], 2.6, atol=1e-6) for k in inter)


def test_ccd_bond_bands_carry_peptide_link_geometry():
    """跨残基肽链接的 1-3/1-4 构象几何(Engh & Huber)必须进入硬投影族:
    只有键长带时,碰撞推力与键投影交替会把链接角棘轮折叠,CA-CA 压到
    2.8 A 以下而全部键长仍在带内(生产 observed 的主链压碎形态)。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import numpy as np
    import core
    import core.constraints as _c_mod
    print("DEBUG core:", core.__file__)
    print("DEBUG constraints:", _c_mod.__file__)
    print("DEBUG res_nums pairing in file:", "res_nums = sorted" in inspect.getsource(_c_mod.compute_ccd_bond_bands))
    from core.constraints import compute_ccd_bond_bands

    # 两个相邻 GLY(残基 1→2 的肽键), 构象取标准 trans 几何:
    # N-CA 1.46 / CA-C 1.53 / C-N 1.33, CA-CA 3.80, CA-C-N 116.2°
    n1 = np.array([-1.19, 0.83, 0.0])
    ca1 = np.array([0.0, 0.0, 0.0])
    c1 = np.array([1.53, 0.0, 0.0])
    o1 = np.array([2.25, -1.05, 0.0])
    n2 = np.array([2.68, 1.19, 0.0])
    ca2 = np.array([3.80, 1.86, 0.0])
    c2 = np.array([5.33, 1.86, 0.0])
    o2 = np.array([6.05, 2.86, 0.0])
    info = {
        "asym": np.array([1] * 8),
        "res_id": np.array([1, 1, 1, 1, 2, 2, 2, 2]),
        "atom_names": np.array(["N", "CA", "C", "O", "N", "CA", "C", "O"]),
        "comp_ids": np.array(["GLY"] * 8),
        "elements": np.array(["N", "C", "C", "O", "N", "C", "C", "O"]),
        "asym_to_entity": {1: 1},
    }
    coords = np.stack([n1, ca1, c1, o1, n2, ca2, c2, o2]).astype(np.float64)
    mask = np.ones(8)
    out = compute_ccd_bond_bands(info, coords, mask, free_entities={1})
    assert out is not None
    idx, up, lo = out[0], out[1], out[2]

    def band_for(i, j):
        key = (min(i, j), max(i, j))
        for k in range(idx.shape[0]):
            a, b = int(idx[k, 0]), int(idx[k, 1])
            if (min(a, b), max(a, b)) == key:
                return float(lo[k]), float(up[k])
        return None

    # CA(1)-CA(2): trans 3.80 在带内; 带下沿 >= 2.85(门禁 2.8 之上, 并容纳 cis 2.90)
    band = band_for(1, 5)
    assert band is not None, "CA-CA link band missing"
    lo_ca, hi_ca = band
    assert 3.70 <= hi_ca <= 3.96 and lo_ca >= 2.80
    # CA(1)-N(2): 1-3 锁角带存在
    assert band_for(1, 4) is not None
    # C(1)-CA(2): 1-3 锁角带存在
    assert band_for(2, 5) is not None
    # O(1)-N(2): omega 伴随带存在
    assert band_for(3, 4) is not None
    # C(1)-N(2) 必须是酰胺 1.33(距离启发循环不得抢先注册 1.65 的采样自证值)
    amide = band_for(2, 4)
    assert amide is not None and amide[0] <= 1.37 and amide[1] <= 1.45, amide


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
    rows = list(map(int, out["closure_rows"]))
    pairs = {frozenset((int(index[0, r]), int(index[1, r]))): r for r in rows}

    seam = pairs[frozenset((19, 9))]
    assert out["pairwise_distance_is_bond"][seam] == 1
    assert float(out["pairwise_distance_lower_bound"][seam]) == pytest.approx(1.18)
    assert float(out["pairwise_distance_upper_bound"][seam]) == pytest.approx(1.48)
    for flanking in (frozenset((9, 18)), frozenset((9, 20)), frozenset((19, 10))):
        assert out["pairwise_distance_is_angle"][pairs[flanking]] == 1
    assert len(rows) == 4


def test_restrict_to_closure_keeps_only_the_seam_and_empties_a_linear_chain():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import restrict_to_closure
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _cyclic_table()
    cyclic = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, cyclic_chains=True)
    before = cyclic["pairwise_distance_index"].shape[1]
    kept = dict(cyclic)

    assert restrict_to_closure(kept) == 4
    assert kept["pairwise_distance_index"].shape == (2, 4)
    assert "closure_rows" not in kept and cyclic["pairwise_distance_index"].shape[1] == before

    linear = compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1})
    assert len(linear["closure_rows"]) == 0
    assert restrict_to_closure(linear) == 0
    assert linear["pairwise_distance_index"].shape == (2, 0)
    assert restrict_to_closure(None) == 0


def test_ring_closure_pairs_leave_the_intra_chain_clash_floor():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core.constraints import closure_pairs, compute_ccd_bond_bands
    from core.input_prep import compute_free_chain_tfg_constraints

    info, coords, mask = _cyclic_table()
    seam = closure_pairs(compute_free_chain_tfg_constraints(info, coords, mask, free_entities={1}, cyclic_chains=True))
    assert sorted(map(sorted, seam)) == [[9, 18], [9, 19], [9, 20], [10, 19]]

    def clash(bonded):
        import numpy as np
        bands = compute_ccd_bond_bands(info, coords, mask, free_entities={1}, bonded_pairs=bonded)
        index = np.asarray(bands[3])
        return {frozenset(map(int, pair)) for pair in (index.T if index.shape[0] == 2 else index)}

    guarded = clash([])
    assert frozenset((9, 19)) in guarded and frozenset((9, 18)) in guarded
    assert guarded - clash(seam) == {frozenset(pair) for pair in seam}


def _chemistry_bands(info, coords):
    import numpy as np
    from core.constraints import compute_ccd_bond_bands

    index, upper, lower, *_ = compute_ccd_bond_bands(
        info, coords, np.ones(len(info["asym"])), free_entities={1})
    return {(min(int(a), int(b)), max(int(a), int(b))): (float(lo), float(up))
            for (a, b), lo, up in zip(index, lower, upper)}


def test_distance_detection_stays_inside_a_residue():
    import numpy as np

    info = {
        "asym": np.array([1] * 7),
        "res_id": np.array([1, 1, 1, 2, 2, 2, 2]),
        "atom_names": np.array(["N", "CA", "CB", "N", "CA", "C", "O"]),
        "comp_ids": np.array(["ALA"] * 3 + ["GLY"] * 4),
        "elements": np.array(["N", "C", "C", "N", "C", "C", "O"]),
        "asym_to_entity": {1: 1},
    }
    coords = np.array([
        [0.0, 0.0, 0.0], [1.46, 0.0, 0.0], [2.50, 1.10, 0.0],
        [2.60, 1.00, 0.0], [2.30, 0.90, 0.0], [2.20, 1.20, 0.0], [2.00, 1.30, 0.0]])

    bands = _chemistry_bands(info, coords)

    assert bands and all(info["res_id"][a] == info["res_id"][b] for a, b in bands)


def test_bond_angles_take_their_rest_length_from_the_component_template():
    import numpy as np
    from core.sidechain import load_ccd_template

    names = ["N", "CA", "C", "O", "CB"]
    info = {
        "asym": np.array([1] * 5),
        "res_id": np.ones(5, dtype=int),
        "atom_names": np.array(names),
        "comp_ids": np.array(["ALA"] * 5),
        "elements": np.array([name[0] for name in names]),
        "asym_to_entity": {1: 1},
    }
    template = load_ccd_template("ALA")
    coords = np.array([template[name] for name in names])

    def span(pair, width):
        rest = float(np.linalg.norm(template[pair[0]] - template[pair[1]]))
        return pytest.approx((rest - width, rest + width))

    bands = _chemistry_bands(info, coords)

    assert bands[(0, 1)] == span(("N", "CA"), 0.04)
    assert bands[(0, 2)] == span(("N", "C"), 0.12)
    assert bands[(1, 3)] == span(("CA", "O"), 0.12)
    assert bands[(0, 4)] == span(("N", "CB"), 0.20)
    assert bands[(2, 4)] == span(("C", "CB"), 0.20)


def test_ring_pairs_keep_their_band_and_take_no_angle_band():
    import numpy as np
    from core.sidechain import load_ccd_template

    names = ["N", "CA", "CB", "CG", "CD"]
    info = {
        "asym": np.array([1] * 5),
        "res_id": np.ones(5, dtype=int),
        "atom_names": np.array(names),
        "comp_ids": np.array(["PRO"] * 5),
        "elements": np.array([name[0] for name in names]),
        "asym_to_entity": {1: 1},
    }
    template = load_ccd_template("PRO")
    coords = np.array([template[name] for name in names])

    def span(pair, width):
        rest = float(np.linalg.norm(template[pair[0]] - template[pair[1]]))
        return pytest.approx((rest - width, rest + width))

    bands = _chemistry_bands(info, coords)

    assert bands[(0, 3)] == span(("N", "CG"), 0.12)
    assert bands[(1, 4)] == span(("CA", "CD"), 0.12)
    assert bands[(0, 2)] == span(("N", "CB"), 0.12)
