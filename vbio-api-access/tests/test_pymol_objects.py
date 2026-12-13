from __future__ import annotations

import unittest

from pymol_support import FakeCmd, atom
from pymol_ops import atoms, edit, object_action, select, states

RESIDUES = [
    atom(index=1, chain="A", resn="GLY", resi="16", name="N", coord=(0.0, 0.0, 0.0)),
    atom(index=2, chain="A", resn="GLY", resi="16", name="CA", coord=(1.0, 0.0, 0.0)),
    atom(index=3, chain="B", resn="LIG", resi="1", name="C1", symbol="C", model="lig"),
    atom(index=1, chain="B", resn="LIG", resi="1", name="C1", symbol="C", model="lig"),
]


class SelectTests(unittest.TestCase):
    def test_a_new_selection_reports_what_it_matches(self) -> None:
        cmd = FakeCmd(objects=("t", "lig"), atoms={"byres polymer": RESIDUES[:2], "pocket": RESIDUES[:2]})
        result = select(cmd, "pocket", "byres polymer")
        self.assertEqual(result, {"name": "pocket", "expression": "byres polymer", "replaced": False, "atoms": 2, "residues": 1,
                                  "chains": ["A"], "objects": ["obj"], "sample": ["A/GLY16"]})
        self.assertEqual(cmd.named("select"), [("pocket", "byres polymer")])

    def test_an_empty_selection_is_refused_before_pymol_creates_it(self) -> None:
        cmd = FakeCmd(counts={"resn ZZZ": 0})
        with self.assertRaisesRegex(ValueError, "Selection 'resn ZZZ' matched 0 atoms.*'inspect'"):
            select(cmd, "nothing", "resn ZZZ")
        self.assertEqual(cmd.named("select"), [])

    def test_names_must_be_usable_and_not_belong_to_objects(self) -> None:
        cmd = FakeCmd(objects=("t",), selections=("pocket",))
        with self.assertRaisesRegex(ValueError, "'t' is an object"):
            select(cmd, "t", "polymer")
        with self.assertRaisesRegex(ValueError, "not a usable name"):
            select(cmd, "all", "polymer")
        with self.assertRaisesRegex(ValueError, "not a usable name"):
            select(cmd, "has space", "polymer")

    def test_selections_can_be_listed_read_and_deleted(self) -> None:
        cmd = FakeCmd(selections=("pocket", "lig"), atoms={"pocket": RESIDUES[:2], "lig": RESIDUES[2:]})
        cmd.returns["delete"] = lambda cmd, name: cmd.types.pop(name)
        self.assertEqual(select(cmd), {"selections": [{"name": "lig", "atoms": 2}, {"name": "pocket", "atoms": 2}]})
        self.assertEqual(select(cmd, "pocket")["atoms"], 2)
        with self.assertRaisesRegex(ValueError, "No selection named 'missing'. Selections: lig, pocket"):
            select(cmd, "missing")
        self.assertEqual(select(cmd, "pocket", delete=True), {"deleted": "pocket", "selections": ["lig"]})
        with self.assertRaisesRegex(ValueError, "No selection named 'missing'"):
            select(cmd, "missing", delete=True)


class AtomListingTests(unittest.TestCase):
    def test_rows_are_paged_and_report_whether_more_follow(self) -> None:
        rows = [atom(index=index, chain="A", resn="GLY", resi=str(index), name="CA", coord=(float(index), 0.0, 0.0)) for index in range(1, 6)]
        cmd = FakeCmd(atoms={"polymer": rows})
        page = atoms(cmd, "polymer", limit=2, offset=1)
        self.assertEqual((page["total"], page["offset"], page["count"], page["has_more"]), (5, 1, 2, True))
        self.assertEqual(page["atoms"][0], {"object": "obj", "index": 2, "chain": "A", "resn": "GLY", "resi": "2", "name": "CA",
                                            "elem": "C", "b": 20.0, "q": 1.0, "coord": [2.0, 0.0, 0.0]})
        self.assertFalse(atoms(cmd, "polymer", limit=0)["has_more"])


class ObjectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cmd = FakeCmd(objects=("t", "shifted"), selections=("pocket",), atoms={"resn LIG": RESIDUES[2:], "t": RESIDUES[:2], "pocket": RESIDUES[:2]},
                           returns={"count_states": lambda cmd, selection: 1})

    def test_list_shows_every_object_with_its_type(self) -> None:
        self.cmd.types["density"] = "object:map"
        listing = object_action(self.cmd, "list")
        self.assertEqual(listing["objects"][0], {"name": "t", "type": "molecule", "atoms": 2, "states": 1})
        self.assertIn({"name": "density", "type": "map"}, listing["objects"])
        self.assertEqual(listing["selections"], [{"name": "pocket", "atoms": 2}])

    def test_create_and_extract_report_the_new_object_and_emptied_sources(self) -> None:
        result = object_action(self.cmd, "create", ["ligand", "resn LIG"])
        self.assertEqual((result["create"], result["from"], result["source_objects"], result["emptied_objects"]), ("ligand", "resn LIG", ["lig"], []))
        self.assertEqual(self.cmd.named("create"), [("ligand", "resn LIG")])
        result = object_action(self.cmd, "extract", ["ligand", "resn LIG"])
        self.assertEqual((result["extract"], self.cmd.named("extract")), ("ligand", [("ligand", "resn LIG")]))

    def test_new_objects_need_a_free_usable_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "already exists"):
            object_action(self.cmd, "copy", ["shifted", "t"])
        with self.assertRaisesRegex(ValueError, "no letters or digits"):
            object_action(self.cmd, "copy", ["离子", "t"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            object_action(self.cmd, "rename", ["shifted", "shifted"])

    def test_rename_never_overwrites_an_existing_object(self) -> None:
        with self.assertRaisesRegex(ValueError, "already exists"):
            object_action(self.cmd, "rename", ["t", "shifted"])
        self.assertEqual(self.cmd.named("set_name"), [])
        self.assertEqual(object_action(self.cmd, "rename", ["t", "protein"]), {"rename": "t", "to": "protein"})

    def test_copy_needs_a_loaded_source_and_delete_a_known_name(self) -> None:
        with self.assertRaisesRegex(ValueError, "Object 'ghost' is not loaded. Loaded objects: t, shifted."):
            object_action(self.cmd, "copy", ["copy1", "ghost"])
        with self.assertRaisesRegex(ValueError, "Nothing named 'ghost' is loaded"):
            object_action(self.cmd, "delete", ["t", "ghost"])
        self.assertEqual(self.cmd.named("delete"), [])
        self.assertEqual(object_action(self.cmd, "delete", ["pocket"])["delete"], ["pocket"])

    def test_split_creates_one_object_per_chain_and_keeps_the_source(self) -> None:
        single = FakeCmd(objects=("one",), atoms={"one": RESIDUES[:2]})
        with self.assertRaisesRegex(ValueError, "has one chain"):
            object_action(single, "split", ["one"])
        self.cmd.returns["get_chains"] = lambda cmd, selection: ["A", "B"]
        result = object_action(self.cmd, "split", ["t"])
        self.assertEqual(result, {"split": "t", "created": ["t_A", "t_B"], "source_kept": True})
        self.assertEqual(self.cmd.named("create"), [("t_A", "(t) and chain 'A'"), ("t_B", "(t) and chain 'B'")])

    def test_unknown_actions_and_wrong_argument_counts_are_named(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unknown object action 'merge'.*list, create, extract, copy, rename, delete, split"):
            object_action(self.cmd, "merge", [])
        for action, args in (("copy", ["only"]), ("rename", ["a"]), ("create", ["a", "b", "c"]), ("split", []), ("list", ["x"])):
            with self.subTest(action=action, args=args), self.assertRaisesRegex(ValueError, f"object {action} (takes|lists)"):
                object_action(self.cmd, action, args)


class StatesTests(unittest.TestCase):
    def test_split_needs_several_states_and_reports_the_new_objects(self) -> None:
        cmd = FakeCmd(objects=("m",), returns={"count_states": 1})
        with self.assertRaisesRegex(ValueError, "has one state"):
            states(cmd, "split", ["m"])
        cmd.returns["count_states"] = 3
        self.assertEqual(states(cmd, "split", ["m"]), {"split": "m", "created": ["m_state0001", "m_state0002", "m_state0003"], "source_kept": True})
        self.assertEqual(cmd.named("split_states"), [("m", 1, 0, "m_state")])

    def test_join_combines_objects_into_one_multi_state_object(self) -> None:
        cmd = FakeCmd(objects=("a", "b", "c"), returns={"count_states": 2})
        self.assertEqual(states(cmd, "join", ["joined", "a", "b"]), {"join": "joined", "from": ["a", "b"], "states": 2})
        self.assertEqual(cmd.named("join_states"), [("joined", "object a or object b")])
        with self.assertRaisesRegex(ValueError, "states join takes"):
            states(cmd, "join", ["joined", "a"])
        with self.assertRaisesRegex(ValueError, "Choose split or join"):
            states(cmd, "swap", [])


class EditTests(unittest.TestCase):
    def test_hydrogens_are_added_and_removed_by_count(self) -> None:
        counts = iter([0, 1599, 1599])
        cmd = FakeCmd(returns={"count_atoms": lambda cmd, selection: next(counts)})
        self.assertEqual(edit(cmd, "add-hydrogens", []), {"add-hydrogens": "all", "hydrogens_before": 0, "hydrogens_after": 1599})
        self.assertEqual(cmd.named("h_add"), [("all",)])
        self.assertEqual(edit(cmd, "remove-hydrogens", ["t"]), {"remove-hydrogens": "t", "removed": 1599})
        self.assertEqual(cmd.named("remove"), [("(t) and hydro",)])

    def test_waters_are_removed_from_the_given_scope_only(self) -> None:
        cmd = FakeCmd(counts={"(t) and solvent": 62})
        self.assertEqual(edit(cmd, "remove-waters", ["t"]), {"remove-waters": "t", "removed": 62})
        with self.assertRaisesRegex(ValueError, "at most one selection"):
            edit(cmd, "remove-waters", ["t", "u"])

    def test_remove_refuses_to_empty_every_object_and_reports_emptied_ones(self) -> None:
        water = [atom(model="t", chain="D", resn="HOH", resi="9", name="O", symbol="O")]
        cmd = FakeCmd(atoms={"t and resn HOH": water}, counts={"t": 0, "ghost": 0})
        with self.assertRaisesRegex(ValueError, "'remove all' would empty every object"):
            edit(cmd, "remove", ["all"])
        self.assertEqual(edit(cmd, "remove", ["t and resn HOH"]), {"remove": "t and resn HOH", "removed": 1, "emptied_objects": ["t"]})
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            edit(cmd, "remove", ["ghost"])

    def test_rename_chain_alters_the_selection_and_sorts_the_objects(self) -> None:
        cmd = FakeCmd(atoms={"resn LIG": RESIDUES[2:]})
        self.assertEqual(edit(cmd, "rename-chain", ["resn LIG", "L"]), {"rename-chain": "resn LIG", "chain": "L", "objects": ["lig"]})
        self.assertEqual(cmd.named("alter"), [("resn LIG", "chain='L'")])
        self.assertEqual(cmd.named("sort"), [("lig",)])
        for args in (["resn LIG"], ["resn LIG", "L M"], ["resn LIG", "toolong"]):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "one to four letters or digits"):
                edit(cmd, "rename-chain", args)

    def test_renumber_numbers_residues_in_order_and_sorts(self) -> None:
        rows = [atom(index=1, resi="16"), atom(index=2, resi="100"), atom(index=3, resi="17"), atom(index=4, resi="18")]
        cmd = FakeCmd(atoms={"t and name CA": rows})
        self.assertEqual(edit(cmd, "renumber", ["t and name CA", "5", "2"]),
                         {"renumber": "t and name CA", "residues": 4, "first": 5, "last": 11})
        self.assertEqual([args[1] for args in cmd.named("alter")], ["resi='5'", "resi='7'", "resi='9'", "resi='11'"])
        self.assertEqual([args[0] for args in cmd.named("alter")],
                         ["object obj and index 1", "object obj and index 3", "object obj and index 4", "object obj and index 2"])
        self.assertEqual(cmd.named("sort"), [("obj",)])
        for args in (["t"], ["t", "x"], ["t", "1", "y"]):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "integer residue numbers|renumber takes"):
                edit(cmd, "renumber", args)

    def test_secondary_structure_is_recomputed_and_counted(self) -> None:
        cmd = FakeCmd(counts={"(t) and ss H": 10, "(t) and ss S": 20})
        self.assertEqual(edit(cmd, "recompute-ss", ["t"]), {"recompute-ss": "t", "helix_atoms": 10, "sheet_atoms": 20})
        self.assertEqual(cmd.named("dss"), [("t",)])
        with self.assertRaisesRegex(ValueError, "Unknown edit action 'mutate'"):
            edit(cmd, "mutate", ["t"])


if __name__ == "__main__":
    unittest.main()
