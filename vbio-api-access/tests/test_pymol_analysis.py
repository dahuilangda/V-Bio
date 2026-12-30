from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from pymol_support import LIG_POCKET_PAIRS, PEPTIDE_CIF, FakeCmd, atom, contact_names, side_atoms
from pymol_ops import loading
from pymol_ops.common import CHAIN_SELECTION, sanitize_object_name
from pymol_ops.measuring import align_structures, analyze_pocket, find_contacts, measure


class PairCmd(FakeCmd):
    def __init__(self, pairs: list = LIG_POCKET_PAIRS) -> None:
        super().__init__(atoms={"lig": side_atoms("lig", 1), "pocket": side_atoms("pocket", 4)}, counts={"lig": 1, "pocket": 1})
        self.pairs = pairs

    def __getattr__(self, name: str):
        if name == "find_pairs":
            def pairs(sel1, sel2, cutoff=None, **kwargs):
                self.calls.append(("find_pairs", (sel1, sel2), {"cutoff": cutoff}))
                return self.pairs
            return pairs
        return super().__getattr__(name)


class ArchiveTests(unittest.TestCase):
    def test_non_structure_files_are_excluded_and_first_sample_is_chosen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "task_results.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("protenix/custom_residues.cif", PEPTIDE_CIF)
                for index in (3, 0, 1):
                    zf.writestr(f"protenix/output/seed_42/predictions/boltz_protenix_sample_{index}.cif", PEPTIDE_CIF)
                zf.writestr("protenix/input.yaml", "sequences: []\n")
            extracted, metadata, templates = loading.extract_archive(archive, root / "out")
            self.assertEqual((extracted.name, metadata, templates), ("boltz_protenix_sample_0.cif", {}, []))

    def test_vbio_workspace_prefers_the_recorded_structure_and_extracts_templates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inner = root / "results.zip"
            with zipfile.ZipFile(inner, "w") as zf:
                zf.writestr("a/sample_0.cif", PEPTIDE_CIF)
                zf.writestr("a/sample_1.cif", PEPTIDE_CIF)
            archive = root / "job.vbio"
            manifest = {"format": "vbio.workspace", "version": 1, "workflow": "prediction",
                        "task": {"backend": "protenix", "structure_name": "sample_1.cif", "name": "Target complex"}}
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("workspace.json", json.dumps(manifest))
                zf.writestr("evidence/template_comp_1.pdb", "ATOM      1  N   ALA A   1\n")
                zf.write(inner, "results.zip")
            extracted, metadata, templates = loading.extract_archive(archive, root / "out")
            self.assertEqual((extracted.name, metadata["structure_name"], [t.name for t in templates]), ("sample_1.cif", "sample_1.cif", ["template_comp_1.pdb"]))

    def test_a_workspace_without_results_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "broken.vbio"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("workspace.json", json.dumps({"format": "vbio.workspace", "version": 1}))
            with self.assertRaisesRegex(ValueError, "missing results.zip"):
                loading.extract_archive(archive, Path(tmp) / "out")


class ObjectNameTests(unittest.TestCase):
    def test_reserved_names_are_renamed_so_pymol_never_rewrites_them(self) -> None:
        names = ("model", "b", "chain", "my-proj.v2", "1abc", "target", "离子", "")
        self.assertEqual([sanitize_object_name(name) for name in names],
                         ["model_obj", "b_obj", "chain_obj", "my_proj_v2", "1abc", "target", "obj_model", "obj_model"])


class LoadTests(unittest.TestCase):
    def test_a_file_path_and_an_entry_id_are_told_apart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            structure = Path(tmp) / "model.cif"
            structure.write_text(PEPTIDE_CIF, encoding="utf-8")
            cmd = FakeCmd(atoms={"pred": side_atoms("lig", 1)}, returns={
                "count_states": 1, "get_type": lambda cmd, name: "object:molecule",
                "load": lambda cmd, *args, **kwargs: cmd.types.update(pred="object:molecule"),
            })
            result = loading.load(cmd, path=str(structure), name="pred", extract_root=Path(tmp) / "files")
            self.assertEqual((result["object"], result["kind"], result["atom_count"], result["states"]), ("pred", "molecule", 3, 1))
            self.assertEqual(cmd.named("load"), [(str(structure), "pred")])
            with self.assertRaisesRegex(ValueError, "File not found"):
                loading.load(cmd, path=str(Path(tmp) / "missing.cif"))
        with self.assertRaisesRegex(ValueError, "Give a file path or a PDB entry ID"):
            loading.load(FakeCmd())
        with self.assertRaisesRegex(ValueError, "not a PDB entry ID"):
            loading.load(FakeCmd(), fetch="3PT")
        with self.assertRaisesRegex(ValueError, "not both"):
            loading.load(FakeCmd(), fetch="3PTB", path="model.cif")
        with self.assertRaisesRegex(ValueError, "Unknown type 'xyz'"):
            loading.load(FakeCmd(), fetch="3PTB", type="xyz")

    def test_a_failed_fetch_is_an_error_and_a_good_one_reports_the_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "files"
            cmd = FakeCmd(returns={"fetch": lambda cmd, *args, **kwargs: -1})
            with self.assertRaisesRegex(ValueError, "Could not fetch '0ZZZ' from the RCSB"):
                loading.load(cmd, fetch="0ZZZ", extract_root=root)
            cmd.returns["fetch"] = lambda cmd, *args, **kwargs: args[1]
            cmd.returns["count_atoms"] = lambda cmd, selection: 1701
            cmd.returns["get_type"] = lambda cmd, name: "object:molecule"

            def fetch(cmd, code, name, **kwargs):
                (root.parent / "fetched" / "3PTB.cif").write_text("", encoding="utf-8")
                cmd.types[name] = "object:molecule"
                return name

            cmd.returns["fetch"] = fetch
            cmd.returns["get_fastastr"] = ""
            cmd.returns["count_states"] = 1
            result = loading.load(cmd, fetch="3PTB", type="cif", assembly=1, extract_root=root)
            self.assertEqual((result["object"], result["source"], result["assembly"], result["atom_count"], result["file"]),
                             ("3PTB", "rcsb:3ptb", 1, 1701, str(root.parent / "fetched" / "3PTB.cif")))
            self.assertEqual(cmd.named("fetch")[-1], ("3PTB", "3PTB"))
            self.assertEqual(cmd.kwargs("fetch")[-1], {"type": "cif", "state": 0, "multiplex": -2, "async_": 0, "path": str(root.parent / "fetched")})
            self.assertEqual((cmd.named("set")[:1], cmd.named("unset")), ([("assembly", 1)], [("assembly",)]))

    def test_a_saved_session_replaces_the_session_and_a_map_is_typed_as_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "view.pse").write_bytes(b"pse")
            (Path(tmp) / "density.ccp4").write_bytes(b"map")
            cmd = FakeCmd(objects=("old",), returns={"get_object_list": lambda cmd, selection: ["restored"],
                                                     "get_type": lambda cmd, name: "object:map" if name == "density" else "object:molecule"})
            self.assertEqual(loading.load(cmd, path=str(Path(tmp) / "view.pse")), {"loaded": ["restored"], "source": str(Path(tmp) / "view.pse"), "kind": "session"})
            result = loading.load(cmd, path=str(Path(tmp) / "density.ccp4"))
            self.assertEqual((result["object"], result["kind"], "atom_count" in result), ("density", "map", False))
            cmd.returns["get_type"] = lambda cmd, name: "object:molecule"
            with self.assertRaisesRegex(ValueError, "did not load as a map"):
                loading.load(cmd, path=str(Path(tmp) / "density.ccp4"))

    def test_saving_follows_the_file_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def save(cmd, path, selection=None, state=None):
                Path(path).write_bytes(b"file")
            cmd = FakeCmd(atoms={"ligand": side_atoms("lig", 1)}, counts={"ghost": 0}, returns={"save": save, "get_object_list": lambda cmd, selection: ["t"]})
            self.assertEqual(loading.save(cmd, str(Path(tmp) / "nested" / "lig.sdf"), "ligand", "all")["bytes"], 4)
            self.assertEqual((cmd.named("save")[-1], cmd.kwargs("save")[-1]), ((str(Path(tmp) / "nested" / "lig.sdf"), "ligand"), {"state": 0}))
            loading.save(cmd, str(Path(tmp) / "lig.pdb"), "ligand", "2")
            self.assertEqual(cmd.kwargs("save")[-1], {"state": 2})
            loading.save(cmd, str(Path(tmp) / "lig.pqr"), "ligand")
            self.assertEqual(cmd.kwargs("save")[-1], {"state": -1})
            loading.save(cmd, str(Path(tmp) / "session.pse"))
            self.assertEqual((cmd.named("save")[-1], cmd.kwargs("save")[-1]), ((str(Path(tmp) / "session.pse"),), {}))
            for out, selection, state in (("part.pse", "ligand", None), ("states.pse", "all", "all"), ("none.pdb", "ghost", None)):
                with self.subTest(out=out), self.assertRaisesRegex(ValueError, "whole session|matched 0 atoms"):
                    loading.save(cmd, str(Path(tmp) / out), selection, state)
            cmd.returns["get_object_list"] = lambda cmd, selection: []
            with self.assertRaisesRegex(ValueError, "holds no objects"):
                loading.save(cmd, str(Path(tmp) / "empty.pse"))


class InspectTests(unittest.TestCase):
    def test_classification_keeps_capped_residues_in_their_chain_and_ions_apart_from_additives(self) -> None:
        capped = [atom(index=1, resn="GLY", resi="1", name="CA", b=90.0), atom(index=2, resn="ACE", resi="0", name="C", b=0.0),
                  atom(index=3, resn="HOH", resi="5", name="O"), atom(index=4, resn="NA", resi="6", name="NA"),
                  atom(index=5, resn="GOL", resi="7", name="C1"), atom(index=6, resn="BEN", resi="1", name="C1", b=19.86)]

        def iterate(cmd, selection, expression, space=None):
            space["ids"].update({1, 2} if "polymer" in selection else {4})
            return 1
        cmd = FakeCmd(atoms={"t": capped, "t and hydro": [], "t and not alt ''": []}, counts={"(t) and hydro": 0, "(t) and not alt ''": 0},
                      returns={"iterate": iterate, "get_fastastr": ">t_A\nG\n>t_B\nK\n", "count_states": 2})
        info = loading.inspect_object(cmd, "t")
        self.assertEqual((info["chains"], info["metals"], info["additives"], info["solvent_atoms"]),
                         ([{"chain": "A", "kind": "peptide", "residue_count": 2, "non_natural": ["ACE"]}], ["NA"], ["GOL"], 1))
        self.assertEqual(([item["resn"] for item in info["ligands"]], info["states"], info["bfactor_hint"]),
                         (["BEN"], 2, "0-100 (consistent with pLDDT or crystallographic B-factors)"))
        self.assertEqual(loading.sequence(cmd)["chains"], [{"object": "t", "chain": "A", "sequence": "G", "length": 1},
                                                           {"object": "t", "chain": "B", "sequence": "K", "length": 1}])

    def test_the_session_listing_covers_every_object_type_and_names_unknown_ones(self) -> None:
        cmd = FakeCmd(objects=("t", "density", "mesh1"), atoms={"t": side_atoms("lig", 1)}, counts={"(t) and hydro": 0, "(t) and not alt ''": 0},
                      returns={"get_type": lambda cmd, name: {"t": "object:molecule", "density": "object:map"}.get(name, "object:mesh"),
                               "count_states": 3})
        listing = loading.inspect_session(cmd)
        self.assertEqual(listing["objects"][1:], [{"name": "density", "type": "map"}, {"name": "mesh1", "type": "mesh"}])
        self.assertEqual((listing["objects"][0]["states"], listing["molecules"]["t"]["atom_count"]), (3, 3))
        self.assertEqual(loading.inspect_session(cmd, "density"), {"object": "density", "type": "map"})
        with self.assertRaisesRegex(ValueError, "Object 'ghost' is not loaded. Loaded objects: t, density, mesh1"):
            loading.inspect_session(cmd, "ghost")


class AlignmentTests(unittest.TestCase):
    RETURNS = {"cealign": {"RMSD": 1.25, "alignment_length": 7}, "align": (0.5, 20, 1, 0.0, 20, 1.0, 7)}

    def cmd(self, **returns) -> FakeCmd:
        return FakeCmd(atoms=returns.pop("atoms", None), counts=returns.pop("counts", None), returns={**self.RETURNS, **returns})

    def test_cealign_receives_target_then_mobile_and_align_mobile_then_target(self) -> None:
        cmd = self.cmd(count_atoms=lambda cmd, selection: 1)
        align_structures(cmd, "mob", "ref", method="cealign", selection="")
        align_structures(cmd, "mob", "ref", method="align", selection="")
        self.assertEqual((cmd.named("cealign"), cmd.named("align")), ([("ref", "mob")], [("mob", "ref")]))

    def test_rmsd_only_measures_without_moving(self) -> None:
        cmd = self.cmd(count_atoms=lambda cmd, selection: 12, rms_cur=lambda cmd, mobile, target: 3.14159)
        result = align_structures(cmd, "mob", "ref", selection="name CA", rmsd_only=True)
        self.assertEqual(result, {"method": "align", "mobile": "mob", "target": "ref", "moved": False, "rmsd_angstrom": 3.1416, "atoms": 12})
        self.assertEqual((cmd.named("rms_cur"), cmd.named("align")), ([("(mob) and (name CA)", "(ref) and (name CA)")], []))

    def test_per_residue_deviations_follow_the_pairs_pymol_reports(self) -> None:
        mobile = [atom(index=10, chain="A", resn="GLY", resi="1", name="CA", coord=(0.0, 0.0, 0.0), model="m"),
                  atom(index=11, chain="A", resn="VAL", resi="2", name="CA", coord=(0.0, 3.0, 0.0), model="m")]
        target = [atom(index=10, chain="A", resn="GLY", resi="1", name="CA", coord=(1.0, 0.0, 0.0), model="t"),
                  atom(index=11, chain="A", resn="VAL", resi="2", name="CA", coord=(0.0, 3.0, 2.0), model="t")]
        cmd = self.cmd(atoms={"(m) and (name CA)": mobile, "(t) and (name CA)": target}, count_atoms=lambda cmd, selection: 2,
                       get_raw_alignment=lambda cmd, name: [[("t", 10), ("m", 10)], [("t", 11), ("m", 11)]])
        result = align_structures(cmd, "m", "t", selection="name CA", per_residue=True, b_factor=True, limit=1)
        self.assertEqual(result["per_residue"], [{"chain": "A", "resi": "2", "resn": "VAL", "rmsd_angstrom": 2.0, "atoms": 1}])
        self.assertEqual((result["residues_aligned"], result["truncated"], result["b_factor_written"]), (2, True, True))
        self.assertEqual(cmd.kwargs("align"), [{"object": "vbio_alignment"}])
        self.assertEqual([args[1] for args in cmd.named("alter")], ["b = 2.0", "b = 1.0"])
        self.assertEqual(cmd.named("delete"), [("vbio_alignment",)])

    def test_method_rules_are_enforced_before_pymol_runs(self) -> None:
        cmd = self.cmd(count_atoms=lambda cmd, selection: 1)
        with self.assertRaisesRegex(ValueError, "Unsupported align method 'foldseek'"):
            align_structures(cmd, "mob", "ref", method="foldseek")
        with self.assertRaisesRegex(ValueError, "Per-residue deviations need align or super"):
            align_structures(cmd, "mob", "ref", method="cealign", per_residue=True)
        empty = self.cmd(counts={"(mob) and (polymer)": 0})
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            align_structures(empty, "mob", "ref")
        self.assertEqual(empty.named("align"), [])


class ContactTests(unittest.TestCase):
    def test_polar_contacts_keep_only_n_or_o_on_both_sides(self) -> None:
        polar = find_contacts(PairCmd(), "lig", "pocket")
        self.assertEqual((polar["count"], contact_names(polar), polar["truncated"]), (2, ["O-O", "N-N"], False))
        everything = find_contacts(PairCmd(), "lig", "pocket", polar_only=False)
        self.assertEqual((everything["count"], len(everything["contacts"])), (6, 6))

    def test_rows_are_cut_to_the_limit_and_reported_as_truncated(self) -> None:
        result = find_contacts(PairCmd(), "lig", "pocket", polar_only=False, limit=2)
        self.assertEqual((result["count"], len(result["contacts"]), result["truncated"]), (6, 2, True))
        self.assertFalse(find_contacts(PairCmd(), "lig", "pocket", polar_only=False, limit=0)["truncated"])

    def test_drawn_dashes_match_the_listed_contacts(self) -> None:
        cmd = PairCmd()
        find_contacts(cmd, "lig", "pocket", show_name="hbonds", cutoff=3.2)
        self.assertEqual(cmd.named("distance"), [("hbonds", "(lig) and elem N+O", "(pocket) and elem N+O")])
        self.assertEqual(cmd.kwargs("distance"), [{"cutoff": 3.2}])
        cmd = PairCmd()
        find_contacts(cmd, "lig", "pocket", polar_only=False, show_name="all_contacts")
        self.assertEqual(cmd.named("distance"), [("all_contacts", "lig", "pocket")])

    def test_pocket_lists_chain_residues_by_distance(self) -> None:
        pocket = f"(byres ((({CHAIN_SELECTION}) and not (byres (resn LIG))) within 4.500 of (resn LIG))) and not hydro"
        cmd = FakeCmd(atoms={"resn LIG": side_atoms("lig", 1), pocket: side_atoms("pocket", 4)})
        result = analyze_pocket(cmd, "resn LIG", object=None, cutoff=4.5, select_name="pocket")
        self.assertEqual((result["count"], result["selection"], result["residues"][0]["resn"], result["residues"][0]["min_distance_angstrom"]),
                         (1, "pocket", "ALA", 0.2))
        self.assertEqual(cmd.named("select"), [("pocket", f"byres ((({CHAIN_SELECTION}) and not (byres (resn LIG))) within 4.500 of (resn LIG))")])
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            analyze_pocket(FakeCmd(counts={"resn ZZZ": 0}), "resn ZZZ")


class MeasureTests(unittest.TestCase):
    def test_measurements_need_single_atoms(self) -> None:
        ligand, acceptor = "resn LIG and name N", "resi 10 and name O"
        cmd = FakeCmd(atoms={ligand: [atom(chain="B", resn="LIG", resi="1", name="N", symbol="N")],
                             acceptor: [atom(resi="10", name="O", symbol="O")]},
                      counts={"resn LIG": 2, "ghost": 0},
                      returns={"get_distance": lambda cmd, a, b: 4.9647, "get_angle": lambda cmd, a, b, c: 48.77,
                               "get_dihedral": lambda cmd, *a: -110.08})
        self.assertEqual(measure(cmd, "distance", [ligand, acceptor], name="d1"),
                         {"kind": "distance", "atoms": ["obj/B/LIG1/N", "obj/A/ALA10/O"], "value": 4.965, "unit": "angstrom", "object": "d1"})
        self.assertEqual(cmd.named("distance"), [("d1", ligand, acceptor)])
        self.assertEqual(measure(cmd, "angle", [ligand] * 3)["value"], 48.77)
        self.assertEqual(measure(cmd, "dihedral", [ligand] * 4)["value"], -110.08)
        self.assertIsNone(measure(cmd, "distance", [ligand] * 2)["object"])
        with self.assertRaisesRegex(ValueError, "needs single atoms. 'resn LIG' matches 2 atoms"):
            measure(cmd, "distance", ["resn LIG", acceptor])
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            measure(cmd, "distance", ["ghost", ligand])

    def test_arity_kinds_and_whole_selection_measurements(self) -> None:
        cmd = FakeCmd(returns={"centerofmass": lambda cmd, selection: [1.0, 2.0, 3.0],
                               "get_extent": lambda cmd, selection: ([0.0, 0.0, 0.0], [2.0, 4.0, 6.0]),
                               "overlap": lambda cmd, a, b: 0.355})
        self.assertEqual(measure(cmd, "center", ["ligand"]), {"kind": "center", "selection": "ligand", "value": [1.0, 2.0, 3.0], "unit": "angstrom"})
        self.assertEqual(measure(cmd, "extent", ["ligand"])["size"], [2.0, 4.0, 6.0])
        self.assertEqual(measure(cmd, "overlap", ["ligand", "polymer"])["value"], 0.355)
        for kind, args in (("distance", ["a"]), ("angle", ["a", "b"]), ("center", []), ("overlap", ["a"]), ("torsion", ["a", "b"])):
            with self.subTest(kind=kind, args=args), self.assertRaisesRegex(ValueError, "takes|Unknown measurement"):
                measure(cmd, kind, args)


if __name__ == "__main__":
    unittest.main()
