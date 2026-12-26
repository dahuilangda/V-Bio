from __future__ import annotations

import base64
import json
from pathlib import Path

import gemmi
import numpy as np
import yaml
import pytest

from backend.runtime import rfd4_adapter as rb
from backend.runtime import rfd4_strategy

RUNTIME_DIR = Path(rb.__file__).resolve().parent
SEED = "AARFKVWW"
CHA1 = {"ccd": "CHA1", "smiles": "N[C@@H](CC1CCCCC1)C(=O)O", "baseResidue": "L", "kind": "residue"}

CIF_TAGS = ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id",
            "label_comp_id", "label_asym_id", "label_entity_id", "label_seq_id",
            "pdbx_PDB_ins_code", "Cartn_x", "Cartn_y", "Cartn_z", "occupancy",
            "B_iso_or_equiv", "auth_seq_id", "auth_comp_id", "auth_asym_id",
            "auth_atom_id", "pdbx_PDB_model_num"]


def cif_atom(aid, sym, atom, comp, asym, seq, x, y, z):
    return (f"ATOM {aid} {sym} {atom} . {comp} {asym} 1 {seq} ? "
            f"{x:.3f} {y:.3f} {z:.3f} 1.00 20.00 {seq} {comp} {asym} {atom} 1")


def write_cif(path, rows):
    lines = ["data_x", "#", "loop_"] + [f"_atom_site.{t}" for t in CIF_TAGS] + rows
    path.write_text("\n".join(lines) + "\n")


def generated_cif(residues):
    rows = []
    for index, name in enumerate(residues, start=1):
        for atom_name, symbol in (("N", "N"), ("CA", "C"), ("C", "C"), ("O", "O")):
            rows.append(cif_atom(len(rows) + 1, symbol, atom_name, name, "B", index, 0.0, 0.0, index))
    return "\n".join(["data_g", "#", "loop_"] + [f"_atom_site.{t}" for t in CIF_TAGS] + rows) + "\n"


_SKELETON_CACHE = {}


def molecules(*codes):
    return rfd4_strategy.residue_definitions(codes, [CHA1])


def build(seed=SEED, ncaa="NLE", length=15, fixed=None):
    """Memoized skeleton build: closures cost ~100 s each."""
    key = (seed, ncaa, length, tuple(sorted((fixed or {}).items())))
    if key not in _SKELETON_CACHE:
        anchors, sez = rb.load_anchor_skeleton(RUNTIME_DIR, "ZBR")
        residues = rb.build_seed_residues(molecules(*[*(fixed or {}).values(), *([ncaa] if ncaa else [])]))
        _SKELETON_CACHE[key] = rb.build_bicyclic_skeleton(
            seed, {position: residues[code] for position, code in (fixed or {}).items()},
            residues[ncaa] if ncaa else None, length, anchors, sez)
    return _SKELETON_CACHE[key]


def _bond_violations(residues, limit=4.0):
    pairs = (("N", "CA"), ("CA", "C"), ("CA", "CB"), ("CB", "SG"), ("C", "O"))
    out = []
    for comp, atoms in residues:
        for a, b in pairs:
            if a in atoms and b in atoms:
                d = float(np.linalg.norm(atoms[a] - atoms[b]))
                if d > limit:
                    out.append((comp, a, b, round(d, 2)))
    return out


class TestChirality:
    def test_bridge_residues_are_l_form(self):
        import numpy as np
        anchors, sez = rb.load_anchor_skeleton(RUNTIME_DIR, "ZBR")
        residues, _sez, _letters, bonds = build()
        signs = []
        for comp, atoms in residues:
            if comp in ("CYS",) and "SG" in atoms:
                continue
            if not {"N", "CA", "C", "CB"} <= set(atoms):
                continue
            signs.append(round(float(np.dot(
                np.cross(atoms["N"] - atoms["CA"], atoms["C"] - atoms["CA"]),
                atoms["CB"] - atoms["CA"])), 2))
        assert signs and all(s > 0.5 for s in signs), signs

    def test_too_wide_span_rejected_fast(self):
        anchors, sez = rb.load_anchor_skeleton(RUNTIME_DIR, "ZBR")
        stretched = {1: dict(anchors[1]), 2: dict(anchors[2]), 3: dict(anchors[3])}
        stretched[1]["C"] = anchors[1]["C"] + np.array([40.0, 0.0, 0.0])
        with pytest.raises(ValueError, match="unreachable"):
            rb.build_bicyclic_skeleton(SEED, {}, rb.build_seed_residues(molecules("NLE"))["NLE"], 15, stretched, sez)


class TestSkeleton:
    def test_load_anchor_skeleton(self):
        anchors, sez = rb.load_anchor_skeleton(RUNTIME_DIR, "ZBR")
        assert sorted(anchors) == [1, 2, 3]
        for atoms in anchors.values():
            assert {"N", "CA", "C", "O", "CB", "SG"} <= set(atoms)
        assert len(sez) >= 3

    def test_closure_and_layout(self):
        residues, sez_out, letters, bonds = build()
        assert len(residues) == 15
        assert all(abs(b - rb.B_C_N) <= rb.CLOSURE_TOL for b in bonds)
        assert letters.startswith("C" + SEED + "CL")
        assert letters.endswith("C")
        assert letters.count("C") == 3
        assert _bond_violations(residues) == []
        ncaa_atoms = next(atoms for comp, atoms in residues if comp == "XNLE")
        assert {"N", "CA", "C", "O"} <= set(ncaa_atoms) and len(ncaa_atoms) == 8

    def test_no_ncaa(self):
        residues, _sez, letters, _bonds = build(ncaa=None)
        assert letters == "C" + SEED + "CXXXXC"

    def test_aib_sidechain_atoms(self):
        residues, _sez, _letters, _bonds = build(ncaa="AIB")
        atoms = next(a for comp, a in residues if comp == "XAIB")
        assert {"N", "CA", "C", "O"} <= set(atoms) and len(atoms) == 6
        assert all(1.4 < np.linalg.norm(p - atoms["CA"]) < 1.7
                   for name, p in atoms.items() if name not in ("N", "CA", "C", "O"))

    def test_fixed_residues_join_the_rings_with_their_real_atoms(self):
        residues, _sez, letters, _bonds = build(ncaa="CHA1", fixed={3: "AIB", 12: "MSE"})
        assert letters == "CAARFKVWWCLMXXC"
        assert [comp for comp, _atoms in residues if comp in ("XAIB", "CHA1", "XMSE")] == ["XAIB", "CHA1", "XMSE"]
        selenomethionine = next(atoms for comp, atoms in residues if comp == "XMSE")
        assert {"N", "CA", "C", "O", "C2", "C3", "SE1", "C4"} <= set(selenomethionine)
        assert 2.5 < np.linalg.norm(selenomethionine["SE1"] - selenomethionine["CA"]) < 5.0
        assert 1.4 < np.linalg.norm(selenomethionine["C2"] - selenomethionine["CA"]) < 1.7

    def test_too_short_rejected(self):
        with pytest.raises(ValueError, match="length too short"):
            build(length=13)

    def test_closure_gate_rejected(self, monkeypatch):
        import numpy as np

        def stalled(*_args, **_kwargs):
            return [{"N": np.zeros(3), "CA": np.zeros(3), "C": np.zeros(3),
                     "O": np.zeros(3), "CB": np.zeros(3)}], 3.56

        monkeypatch.setattr(rb, "_closure_segment", stalled)
        _SKELETON_CACHE.clear()
        try:
            with pytest.raises(ValueError, match="closure failed"):
                build()
        finally:
            _SKELETON_CACHE.clear()


class TestPocketCentroid:
    def _write_target(self, tmp_path):
        rows = []
        aid = 0
        for chain, seqs in (("A", (10, 11)), ("D", (5,))):
            for seq in seqs:
                x = 0.0 if chain == "A" else 8.0
                aid += 1
                rows.append(cif_atom(aid, "N", "N", "GLY", chain, seq, x, 0.0, 0.0))
                aid += 1
                rows.append(cif_atom(aid, "C", "CA", "GLY", chain, seq, x, 1.2, 0.0))
        out = tmp_path / "target.cif"
        write_cif(out, rows)
        return out

    def test_centroid_matches(self, tmp_path):
        cif = self._write_target(tmp_path)
        c = rb.pocket_centroid(cif, [("A", 10), ("D", 5)])
        assert np.allclose(c, [4.0, 1.2, 0.0])

    def test_missing_residue_rejected(self, tmp_path):
        cif = self._write_target(tmp_path)
        with pytest.raises(ValueError, match="not found"):
            rb.pocket_centroid(cif, [("A", 10), ("D", 999)])


class TestCombinedAndSpec:
    def test_combined_and_spec(self, tmp_path):
        residues, sez, _letters, _bonds = build()
        target = tmp_path / "t.cif"
        rows = [cif_atom(1, "N", "N", "GLY", "B", 1, 0, 0, 0)]
        rows += [cif_atom(2 + i, "N", "N", "GLY", "D", seq, 1, 1, 1)
                 for i, seq in enumerate(range(1, 82), start=0)]
        write_cif(target, rows)

        combined = tmp_path / "combined.cif"
        chains = rb.write_combined_cif(combined, "stem", residues, sez, "SEZ", target)
        assert ("A", 1) in chains and ("D", 81) in chains
        cent = rb.chain_centroids(combined)
        assert set(cent) == {"A", "B", "C", "D"}

        spec = yaml.safe_load(rb.build_spec("stem", len(SEED), True, 15, chains, cent))["stem"]
        assert spec["contig"] == "B1-15, /0, C1, /0, A1-1, /0, D1-81"
        cond = spec["conditions"]
        cseq = [c["select"] for c in cond["C_SEQ"][True]]
        assert "sel('B/*/1')" in cseq and "sel('B/*/[2-9]')" in cseq
        assert "sel('B/*/10')" in cseq and "sel('B/*/11')" in cseq
        assert "sel('B/*/15')" in cseq
        assert not any(s in cseq for s in ("sel('B/*/12')", "sel('B/*/13')", "sel('B/*/14')"))
        assert any("B/CYS/*/SG" in c["select"] for c in cond["C_CRD"][True])
        assert not any("A/*/*/[N,CA,C,O]" in c["select"] for c in cond["C_CRD"][True])
        assert any("A/*/*/[N,CA,C,O]" in c["select"] for c in cond["C_CRDGRP"][1])

    def test_spec_without_ncaa(self):
        build(ncaa=None)
        text = rb.build_spec("s", len(SEED), False, 15, [("A", 10)], {})
        assert "sel('B/*/11')" not in text

    def test_fixed_residues_of_the_closure_ring_are_pinned(self):
        text = rb.build_spec("s", len(SEED), False, 15, [("A", 10)], {}, pinned=[12, 14])
        assert "sel('B/*/12')" in text and "sel('B/*/14')" in text and "sel('B/*/13')" not in text

    def test_the_combined_structure_carries_the_definitions_of_its_residues(self, tmp_path):
        residues, sez, _letters, _bonds = build(ncaa="CHA1", fixed={12: "MSE"})
        target = tmp_path / "t.cif"
        write_cif(target, [cif_atom(1, "N", "N", "GLY", "A", 1, 0, 0, 0)])
        combined = tmp_path / "combined.cif"
        placed = list(rb.build_seed_residues(molecules("CHA1", "MSE")).values())
        rb.write_combined_cif(combined, "stem", residues, sez, "ZBR", target,
                              definitions=[rb.residue_definition(molecules("CHA1", "MSE"))],
                              elements=rb.residue_elements(placed))
        block = gemmi.cif.read_string(combined.read_text()).sole_block()
        assert set(block.get_mmcif_category("_chem_comp.")["id"]) == {"XMSE", "CHA1"}
        assert [tuple(row) for row in block.find("_atom_site.", ["label_atom_id", "type_symbol"])
                if row[0] == "SE1"] == [("SE1", "SE")]


class TestBinderExtraction:
    def test_binder_and_yaml(self):
        rows = []
        aid = 0
        for i, comp in enumerate(["CYS", "ALA", "NLE", "CYS", "GLY", "CYS"], start=1):
            for atom in ("N", "CA", "C", "O", "CB"):
                aid += 1
                rows.append(cif_atom(aid, "C", atom, comp, "B", i, 0, 0, 0))
        binder, mods, cys = rb.binder_from_cif_text(
            "\n".join(["data_g", "#", "loop_"] +
                      [f"_atom_site.{t}" for t in CIF_TAGS] + rows) + "\n")
        assert binder == "CALCGC"
        assert mods == [{"position": 3, "ccd": "NLE", "baseResidue": "L"}]
        assert cys == [1, 4, 6]

    def test_engine_codes_are_reported_under_the_requested_code(self):
        cif = generated_cif(("CYS", "ALA", "XMSE", "CHA1", "CYS", "GLY", "CYS"))
        with pytest.raises(ValueError, match=r"unrecognized residues in binder chain: \[.CHA1., .XMSE.\]"):
            rb.binder_from_cif_text(cif)
        binder, mods, cys = rb.binder_from_cif_text(cif, {"XMSE": ("MSE", "M"), "CHA1": ("CHA1", "L")})
        assert binder == "CAMLCGC"
        assert mods == [{"position": 3, "ccd": "MSE", "baseResidue": "M"},
                        {"position": 4, "ccd": "CHA1", "baseResidue": "L"}]
        assert cys == [1, 5, 7]


def test_combined_template_input(tmp_path):
    cif = tmp_path / "c.cif"
    cif.write_text("data_x\n")
    entry = rb.combined_template_input(cif)
    assert entry["file_name"] == "c.cif"
    assert entry["format"] == "cif"
    assert json.dumps(entry)


def _target_structure(path, chain_name, first, count):
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    chain = structure[0].add_chain(chain_name)
    for offset in range(count):
        residue = chain.add_residue(gemmi.Residue())
        residue.name = "ALA"
        residue.seqid = gemmi.SeqId(first + offset, "?")
        residue.het_flag = "A"
        residue.add_atom(gemmi.Atom())
        residue[0].name = "CA"
        residue[0].element = gemmi.Element("C")
    structure.make_mmcif_document().write_file(str(path))
    return path


def test_default_spec_follows_the_staged_structure_numbering(tmp_path):
    target = _target_structure(tmp_path / "target.cif", "B", 17, 15)
    assert rb.target_chain_range(target, 15) == ("B", 17, 31)
    spec = yaml.safe_load(rb.default_spec(15, "", target))
    assert spec["binder"]["contig"] == "12-22, /0, B17-31"
    assert spec["binder"]["conditions"]["C_SEQ"] == {"true": [{"select": "sel('B')"}]}
    assert yaml.safe_load(rb.default_spec(15, "50-120, /0, B17-31", target))["binder"]["contig"] == "50-120, /0, B17-31"
    assert yaml.safe_load(rb.default_spec(15))["binder"]["contig"] == "12-22, /0, A1-15"


def test_default_spec_rejects_a_target_it_cannot_describe(tmp_path):
    mismatched = _target_structure(tmp_path / "short.cif", "A", 1, 12)
    with pytest.raises(ValueError, match="12 个残基"):
        rb.default_spec(15, "", mismatched)
    structure = gemmi.read_structure(str(mismatched))
    structure[0]["A"][5].seqid.num = 40
    structure.make_mmcif_document().write_file(str(tmp_path / "gap.cif"))
    with pytest.raises(ValueError, match="不连续"):
        rb.default_spec(12, "", tmp_path / "gap.cif")


def pdb_atom(record, serial, atom, comp, chain, num, x):
    return (f"{record:<6s}{serial:5d} {atom:<4s} {comp} {chain}{num:4d}    "
            f"{x:8.3f}{0.0:8.3f}{0.0:8.3f}{1.0:6.2f}{0.0:6.2f}          {atom[0]}")


def pdb_chain(count, chain="A", first=1, comps=("ALA", )):
    lines = []
    for index in range(count):
        for step, atom in enumerate(("N", "CA", "C", "O")):
            lines.append(pdb_atom("ATOM", len(lines) + 1, atom, comps[index % len(comps)], chain,
                                  first + index, index * 3.8 + step * 0.9))
    return lines


def atom_labels(cif_text):
    block = gemmi.cif.read_string(cif_text).sole_block()
    rows = [tuple(row) for row in block.find(
        "_atom_site.", ["label_asym_id", "label_seq_id", "auth_asym_id", "auth_seq_id", "label_comp_id"])]
    asyms = [tuple(row) for row in block.find("_struct_asym.", ["id", "entity_id"])]
    return rows, asyms


def test_pdb_conversion_keeps_the_author_chain_and_numbering():
    rows, asyms = atom_labels(rb.pdb_to_mmcif(("\n".join(pdb_chain(4, "A", 54, ("VAL", "LEU", "ASN", "ARG"))) + "\nEND\n").encode()))
    assert asyms == [("A", "A")]
    assert {(row[0], row[1], row[4]) for row in rows} == {
        ("A", "54", "VAL"), ("A", "55", "LEU"), ("A", "56", "ASN"), ("A", "57", "ARG")}
    assert all(row[:2] == row[2:4] for row in rows)


def test_pdb_conversion_drops_ligands_and_waters_and_keeps_each_chain():
    lines = pdb_chain(3, "A") + pdb_chain(3, "B")
    lines += [pdb_atom("HETATM", 90, "O", "HOH", "A", 80, 40.0), pdb_atom("HETATM", 91, "C1", "LIG", "A", 81, 41.0)]
    rows, asyms = atom_labels(rb.pdb_to_mmcif(("\n".join(lines) + "\nEND\n").encode()))
    assert asyms == [("A", "A"), ("B", "B")]
    assert {row[0] for row in rows} == {"A", "B"}
    assert {row[4] for row in rows} == {"ALA"}


def test_pdb_conversion_names_an_unnamed_chain_with_a_free_letter():
    rows, asyms = atom_labels(rb.pdb_to_mmcif(("\n".join(pdb_chain(3, "B") + pdb_chain(2, " ")) + "\nEND\n").encode()))
    assert sorted(name for name, _entity in asyms) == ["A", "B"]
    assert sorted({row[0] for row in rows}) == ["A", "B"]
    assert all(row[1] not in (".", "?") for row in rows)


def test_pdb_conversion_refuses_a_structure_without_polymer_atoms():
    empty = "REMARK   no atoms here\nEND\n"
    with pytest.raises(ValueError, match="没有原子记录"):
        rb.pdb_to_mmcif(empty.encode())
    waters = pdb_atom("HETATM", 1, "O", "HOH", "A", 1, 0.0) + "\nEND\n"
    with pytest.raises(ValueError, match="没有聚合物原子"):
        rb.pdb_to_mmcif(waters.encode())


def test_staged_pdb_target_is_readable_by_the_spec_builder(tmp_path):
    template = [{"file_name": "target.pdb", "format": "pdb",
                 "content_base64": base64.b64encode(("\n".join(pdb_chain(15, "A", 17)) + "\nEND\n").encode()).decode()}]
    target = rb.stage_target(tmp_path, template)
    assert rb.target_chain_range(target, 15) == ("A", 17, 31)
    assert yaml.safe_load(rb.default_spec(15, "", target))["binder"]["contig"] == "12-22, /0, A17-31"


def _atom_site_rows(path: Path) -> list[tuple[str, ...]]:
    block = gemmi.cif.read_string(path.read_text()).sole_block()
    return [tuple(row) for row in block.find(
        "_atom_site.", ["group_PDB", "id", "type_symbol", "label_comp_id", "label_asym_id", "label_seq_id"])]


def _two_chain_target(path: Path, chains: str = "AB") -> Path:
    structure = gemmi.Structure()
    structure.add_model(gemmi.Model("1"))
    for name in chains:
        chain = structure[0].add_chain(name)
        for index in range(6):
            residue = chain.add_residue(gemmi.Residue())
            residue.name = "ALA"
            residue.seqid = gemmi.SeqId(index + 1, " ")
            residue.het_flag = "A"
            for atom_name, element in (("N", "N"), ("CA", "C"), ("C", "C"), ("O", "O")):
                atom = residue.add_atom(gemmi.Atom())
                atom.name, atom.element = atom_name, gemmi.Element(element)
                atom.pos = gemmi.Position(index * 3.8 + (0.9 if atom_name != "N" else 0.0), 0.0, 0.0)
    return rb.pdb_to_mmcif(structure.make_pdb_string().encode())


def test_a_seed_carries_the_platform_geometry_of_its_residue():
    seeds = rb.build_seed_residues(molecules("NLE", "MSE", "CHA1"))
    assert {code: seed.alias for code, seed in seeds.items()} == {"NLE": "XNLE", "MSE": "XMSE", "CHA1": "CHA1"}
    assert {code: seed.parent for code, seed in seeds.items()} == {"NLE": "L", "MSE": "M", "CHA1": "L"}
    for seed in seeds.values():
        assert {"N", "CA", "C", "O"} <= set(seed.atoms) and "OXT" not in seed.atoms
        bonds = [np.linalg.norm(seed.atoms[a] - seed.atoms[b]) for a, b in (("N", "CA"), ("CA", "C"))]
        assert np.allclose(bonds, [1.46, 1.52], atol=0.05)
    assert seeds["MSE"].elements["SE1"] == "SE"
    assert len(seeds["CHA1"].atoms) == 11


def test_a_code_the_dictionary_uses_is_aliased_and_a_free_code_is_kept():
    known = rb.dictionary_codes()
    five_letter = sorted(code for code in known if len(code) == 5)[0]
    assert rb.seed_code("CHA1", known, {"CHA1"}) == "CHA1"
    assert rb.seed_code("NLE", known, {"NLE"}) == "XNLE"
    assert rb.seed_code("MSE", known, {"MSE", "XMSE"}) == "XXMSE"
    assert rb.seed_code(five_letter, known, {five_letter}) == "X" + five_letter
    assert rb.seed_aliases(["MSE", "XMSE", "NLE", "CHA1"], known) == {
        "MSE": "XXMSE", "XMSE": "XMSE", "NLE": "XNLE", "CHA1": "CHA1"}
    assert rb.seed_names(molecules("MSE", "CHA1")) == {"XMSE": ("MSE", "M"), "CHA1": ("CHA1", "L")}


def test_the_definitions_of_every_residue_are_merged_into_loops_of_one_block():
    block = gemmi.cif.read_string("data_x\n#\n" + rb.residue_definition(molecules("NLE", "MSE", "CHA1"))).sole_block()
    assert sorted(block.get_mmcif_category("_chem_comp.")["id"]) == ["CHA1", "XMSE", "XNLE"]
    assert sorted(block.get_mmcif_category("_chem_comp.")["mon_nstd_parent_comp_id"]) == ["L", "L", "M"]
    assert sorted(set(block.get_mmcif_category("_chem_comp_atom.")["comp_id"])) == ["CHA1", "XMSE", "XNLE"]
    assert sorted(set(block.get_mmcif_category("_chem_comp_bond.")["comp_id"])) == ["CHA1", "XMSE", "XNLE"]
    assert set(block.get_mmcif_category("_chem_comp_atom.")["type_symbol"]) == {"C", "N", "O", "SE"}
    assert rb.residue_elements(rb.build_seed_residues(molecules("NLE", "MSE")).values())[("XMSE", "SE1")] == "SE"
    assert rb.residue_elements(rb.build_seed_residues(molecules("NLE", "MSE")).values())[("XNLE", "CA")] == "C"


def test_seed_residues_missing_a_definition_are_refused():
    with pytest.raises(ValueError, match=r"\['CHA1'\]"):
        rb.build_seed_skeleton({3: "NLE", 7: "CHA1"}, molecules("NLE"), (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), "D")


def test_the_seed_chain_holds_the_fixed_residues_in_peptide_order():
    seeds = rb.build_seed_skeleton({11: "CHA1", 3: "NLE", 7: "MSE"}, molecules("NLE", "MSE", "CHA1"),
                                   (0.0, 20.0, 0.0), (1.0, 0.0, 0.0), "D")
    assert [(position, seeds[position][0], seeds[position][1], seeds[position][2].alias) for position in sorted(seeds)] == [
        (3, "D", 1, "XNLE"), (7, "D", 2, "XMSE"), (11, "D", 3, "CHA1")]
    centres = [np.mean(list(seeds[position][2].atoms.values()), axis=0) for position in sorted(seeds)]
    assert np.allclose([np.linalg.norm(centres[1] - centres[0]), np.linalg.norm(centres[2] - centres[1])],
                       [3 * rb.SEED_SPACING, 3 * rb.SEED_SPACING])
    assert np.allclose(centres[1], [0.0, 20.0, 0.0], atol=0.3)


def test_a_residue_takes_the_backbone_of_its_ring_position():
    seed = rb.build_seed_residues(molecules("MSE"))["MSE"]
    shift = np.array([5.0, 2.0, -1.0])
    backbone = {name: seed.atoms[name] + shift for name in ("N", "CA", "C", "O")}
    backbone["CB"] = np.array([30.0, 30.0, 30.0])
    placed = rb.superposed(seed, backbone)
    assert placed.keys() == seed.atoms.keys()
    for name, point in seed.atoms.items():
        assert np.allclose(placed[name], point + shift), name


def test_seed_chains_never_take_a_name_the_target_uses():
    assert rb.seed_chain_names(["A", "B", "D"], 3) == ["E", "F", "G"]
    assert rb.seed_chain_names([], 2) == ["D", "E"]
    with pytest.raises(ValueError, match="no chain name left"):
        rb.seed_chain_names([c for c in "ABCDEFGHIJKLMNO"], 12)


def test_the_contig_walks_the_peptide_through_its_seed_chain():
    centres = {"A": (0.0, 0.0, 0.0), "D": (14.0, 0.0, 0.0)}
    spec = yaml.safe_load(rb.fixed_spec(
        14, [3, 7, 11], [("D", 1), ("D", 2), ("D", 3)], "A", (1, 384), centres, template="/in.cif"))["binder"]
    assert spec["contig"] == "2, D1, 3, D2, 3, D3, 3, /0, A1-384"
    assert spec["conditions"]["C_SEQ"] == {"true": [{"select": "sel('A')"}, {"select": "sel('D')"}]}
    assert spec["conditions"]["C_CRDGRP"] == {"1": [{"select": "sel('A/*/*/[N,CA,C,O]')"}]}
    assert spec["conditions"]["C_CENTROID"] == {
        "0.000,0.000,0.000": [{"select": "sel('A')"}], "14.000,0.000,0.000": [{"select": "sel('D')"}]}
    assert spec["input"] == "/in.cif"


def test_seeds_at_both_ends_need_no_generated_stretch():
    spec = yaml.safe_load(rb.fixed_spec(4, [1, 4], [("D", 1), ("D", 2)], "A", (1, 6), {}, template="/in.cif"))["binder"]
    assert spec["contig"] == "D1, 2, D2, /0, A1-6"


def _seed_cif(tmp_path, target_chains, modifications):
    target = tmp_path / "target.cif"
    target.write_text(_two_chain_target(target, target_chains))
    codes = sorted(set(modifications.values()))
    seeds = rb.build_seed_skeleton(modifications, molecules(*codes), (0.0, 20.0, 0.0), (1.0, 0.0, 0.0), "D")
    centres = rb.write_seed_structure(tmp_path / "seeds.cif", "seeds", seeds, target, molecules(*codes))
    return tmp_path / "seeds.cif", centres


def test_the_seed_structure_keeps_target_chain_names_and_defines_its_residues(tmp_path):
    seeds_cif, centres = _seed_cif(tmp_path, "AB", {2: "NLE", 5: "MSE"})

    rows = [tuple(row) for row in gemmi.cif.read_string(seeds_cif.read_text()).sole_block().find(
        "_atom_site.", ["group_PDB", "label_atom_id", "label_comp_id", "label_asym_id", "label_seq_id"])]
    assert sorted({row[3] for row in rows}) == ["A", "B", "D"]
    assert [(row[2], row[4]) for row in rows if row[3] == "D" and row[1] == "CA"] == [("XNLE", "1"), ("XMSE", "2")]
    assert set(centres) == {"A", "B", "D"}
    assert np.linalg.norm(np.array(centres["D"]) - np.array([0.0, 20.0, 0.0])) < 4.0
    assert np.linalg.norm(np.array(centres["D"]) - np.array(centres["A"])) > 10.0
    block = gemmi.cif.read_string(seeds_cif.read_text()).sole_block()
    assert sorted(block.get_mmcif_category("_chem_comp.")["id"]) == ["XMSE", "XNLE"]


def test_a_combined_structure_without_a_bicyclic_peptide_leaves_B_to_the_target(tmp_path):
    seeds_cif, _centres = _seed_cif(tmp_path, "BC", {1: "NLE"})
    assert sorted({row[4] for row in _atom_site_rows(seeds_cif)}) == ["B", "C", "D"]


def test_the_seed_selenium_is_written_as_selenium(tmp_path):
    seeds_cif, _centres = _seed_cif(tmp_path, "AB", {1: "MSE"})
    block = gemmi.cif.read_string(seeds_cif.read_text()).sole_block()
    assert [tuple(row) for row in block.find("_atom_site.", ["label_atom_id", "type_symbol"])
            if row[0] == "SE1"] == [("SE1", "SE")]


def test_seeds_are_placed_beside_the_surface_or_beside_the_pocket():
    grid = np.array([[x, y, z] for x in range(-10, 11, 2) for y in range(-4, 5, 2) for z in (0.0, 1.0)])
    origin, axis = rb.seed_frame(grid)
    assert np.allclose(origin, [17.0, 0.0, 0.5]) and np.allclose(axis, [0.0, -1.0, 0.0])
    origin, axis = rb.seed_frame(grid, pocket=(0.0, 4.0, 0.5))
    assert np.allclose(origin, [0.0, 11.0, 0.5]) and np.allclose(axis, [1.0, 0.0, 0.0])


class TestBicyclicPlacement:
    def test_fixed_residues_take_ring_positions_and_the_ncaa_leads_the_closure_ring(self):
        assert rb.bicyclic_placements(SEED, {3: "AIB", 12: "MSE"}, "NLE", 15) == {3: "AIB", 11: "NLE", 12: "MSE"}
        assert rb.bicyclic_placements(SEED, {}, None, 15) == {}

    @pytest.mark.parametrize("fixed, ncaa, length, message", [
        ({1: "AIB"}, None, 15, "Cys anchor"),
        ({10: "AIB"}, None, 15, "Cys anchor"),
        ({15: "AIB"}, None, 15, "Cys anchor"),
        ({16: "AIB"}, None, 15, "lies outside"),
        ({11: "AIB"}, "NLE", 15, "both take position 11"),
        ({}, None, 14, "length too short"),
    ])
    def test_a_residue_on_an_anchor_or_outside_the_peptide_is_refused(self, fixed, ncaa, length, message):
        with pytest.raises(ValueError, match=message):
            rb.bicyclic_placements(SEED, fixed, ncaa, length)
