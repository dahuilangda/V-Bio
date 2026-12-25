from __future__ import annotations

from pathlib import Path

import gemmi
import pytest

from backend.runtime import rfd4_adapter as rb
from backend.runtime import bicyclic_linkers as bcl
from backend.runtime.run_single_prediction import (
    BICYCLIC_LINKER_ATOM_MAP,
    linker_ccd_mmcif_bundle,
)


class TestLinkerRegistry:
    def test_atom_map_matches_registry(self):
        assert BICYCLIC_LINKER_ATOM_MAP == bcl.atom_map()

    def test_arms_exist_in_ccd_bundle(self):
        import gemmi
        for code, linker in bcl.LINKERS.items():
            blk = gemmi.cif.read(
                str(rb.Path(rb.__file__).parent / "linker_ccd" / f"{code}.cif")
            ).sole_block()
            atoms = {r[0] for r in blk.find("_chem_comp_atom.", ["atom_id"])}
            bonded = set()
            for r in blk.find("_chem_comp_bond.", ["atom_id_1", "atom_id_2"]):
                bonded.update((r[0], r[1]))
            for arm in linker.arm_atoms:
                assert arm in atoms, f"{code} arm {arm} missing from atom table"
                assert arm in bonded, f"{code} arm {arm} has no bond entry"

    @pytest.mark.parametrize("proposer, default", [
        ("", "SEZ"), ("esm3", "SEZ"), ("rfd4", "ZBR"), ("RFD4", "ZBR"), ("unknown", "SEZ"),
    ])
    def test_the_default_linker_follows_the_proposer(self, proposer, default):
        assert bcl.default_linker(proposer) == default

    @pytest.mark.parametrize("options, proposer, expected", [
        ({}, "rfd4", "ZBR"),
        ({}, "esm3", "SEZ"),
        ({"peptideBicyclicLinkerCcd": "29N"}, "rfd4", "29N"),
        ({"peptideBicyclicLinkerCcd": " sez "}, "esm3", "SEZ"),
        ({"peptide_bicyclic_linker_ccd": "ZBR"}, "esm3", "ZBR"),
        ({"peptideBicyclicLinkerCcd": " "}, "rfd4", "ZBR"),
    ])
    def test_the_linker_of_a_request_is_the_one_it_names_or_the_proposer_default(self, options, proposer, expected):
        assert bcl.linker_for(options, proposer, "peptideBicyclicLinkerCcd", "peptide_bicyclic_linker_ccd") == expected

    def test_rfd4_generation_closes_with_the_linker_it_resolves(self, tmp_path, monkeypatch):
        from backend.runtime import rfd4_adapter, rfd4_strategy

        loaded = []
        def load(runtime_dir, ccd):
            loaded.append(ccd)
            return {}, []

        monkeypatch.setattr(rfd4_adapter, "load_anchor_skeleton", load)
        template = [{"file_name": "target.cif", "format": "cif", "content_base64": "dGFyZ2V0"}]
        common = dict(design_mode="bicyclic", target_sequence="T" * 20, pocket_author_contacts=[("A", 41)],
                      template_inputs=template, spec=None, generation=1, num_designs=2)
        seed = {"peptideSequenceMask": "AARFKVWW", "peptideLengthMin": 16, "peptideLengthMax": 16}

        for linker, expected in ((None, "ZBR"), ("ZBR", "ZBR")):
            with pytest.raises(ValueError):
                rfd4_strategy.generation_jobs(
                    temp_dir=str(tmp_path / str(linker)), options=dict(seed, **({"peptideBicyclicLinkerCcd": linker} if linker else {})),
                    **common)
            assert loaded[-1] == expected

    def test_every_proposer_default_can_be_used_by_its_proposer_and_by_protenix(self):
        for proposer, ccd in bcl.PROPOSER_LINKER.items():
            assert bcl.supported_by(ccd, proposer)
            assert bcl.supported_by(ccd, "protenix") and bcl.supported_by(ccd, "protenix2dock")

    def test_support_is_read_from_the_registry(self):
        assert bcl.supported_by("ZBR", "rfd4")
        assert not bcl.supported_by("SEZ", "rfd4")
        assert not bcl.supported_by("ZBR", "esm3")
        assert not bcl.supported_by("BS3", "protenix")

    def test_every_linker_rfd4_can_close_has_a_skeleton_asset(self):
        assets = {path.stem.replace("bicyc_anchor_", "") for path in
                  (Path(rb.__file__).parent / "rfd4_assets").glob("bicyc_anchor_*.cif")}
        usable = {ccd for ccd in bcl.LINKERS if bcl.supported_by(ccd, "rfd4")}
        assert usable == assets

    def test_unknown_linker_rejected(self):
        with pytest.raises(ValueError, match="未知双环"):
            bcl.get_linker("NOPE")

    def test_bs3_not_registered(self):
        with pytest.raises(ValueError, match="BS3"):
            bcl.get_linker("BS3")

    def test_engine_mismatch_rejected(self):
        assert "mol1" not in bcl.get_linker("SEZ").engines
        assert "mol1" in bcl.get_linker("ZBR").engines
        assert list(bcl.get_linker("ZBR").arm_atoms) == ["C7", "C8", "C9"]


class TestBinderExtraction:
    def _cif(self, comps):
        rows = []
        aid = 0
        for i, comp in enumerate(comps, start=1):
            for atom in ("N", "CA", "C", "O", "CB"):
                aid += 1
                rows.append(f"ATOM {aid} C {atom} . {comp} B 1 {i} ? 0 0 0 1.00 20.00 {i} {comp} B {atom} 1")
        lines = ["data_g", "#", "loop_"] + [f"_atom_site.{t}" for t in
                                            ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id",
                                             "label_comp_id", "label_asym_id", "label_entity_id",
                                             "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x",
                                             "Cartn_y", "Cartn_z", "occupancy",
                                             "B_iso_or_equiv", "auth_seq_id", "auth_comp_id",
                                             "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"]]
        return "\n".join(lines + rows) + "\n"

    def test_unknown_residue_rejected(self):
        with pytest.raises(ValueError, match="unrecognized residues"):
            rb.binder_from_cif_text(self._cif(["CYS", "XYZ", "CYS", "GLY", "CYS", "CYS"]))

    def test_ambiguous_shortest_chain_rejected(self):
        rows = []
        aid = 0
        for chain in ("B", "C"):
            for i in range(1, 7):
                for atom in ("N", "CA", "C", "O", "CB"):
                    aid += 1
                    rows.append(f"ATOM {aid} C {atom} . CYS {chain} 1 {i} ? 0 0 0 1.00 20.00 {i} CYS {chain} {atom} 1")
        lines = ["data_g", "#", "loop_"] + [f"_atom_site.{t}" for t in
                                            ["group_PDB", "id", "type_symbol", "label_atom_id", "label_alt_id",
                                             "label_comp_id", "label_asym_id", "label_entity_id",
                                             "label_seq_id", "pdbx_PDB_ins_code", "Cartn_x",
                                             "Cartn_y", "Cartn_z", "occupancy",
                                             "B_iso_or_equiv", "auth_seq_id", "auth_comp_id",
                                             "auth_asym_id", "auth_atom_id", "pdbx_PDB_model_num"]]
        with pytest.raises(ValueError, match="ambiguous binder"):
            rb.binder_from_cif_text("\n".join(lines + rows) + "\n")


def test_linker_bundle_has_descriptor_category():
    blk = gemmi.cif.read(
        str(Path(rb.__file__).parent / "linker_ccd" / "ZBR.cif")).sole_block()
    assert blk.find_value("_chem_comp.id") == "ZBR"
    assert len(blk.find("_pdbx_chem_comp_descriptor.", ["type"])) > 0
    assert linker_ccd_mmcif_bundle(["ZBR"])
