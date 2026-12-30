from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

from pymol_support import FakeCmd, atom
from pymol_ops import interactions, secondary
from pymol_ops.common import residue_number


def backbone(resi: int, hand: int, ss: str = "") -> list:
    points = {"CA": (0, 0, 0), "N": (1, 0, 0), "C": (0, 1, 0), "CB": (0, 0, hand)}
    return [atom(name=name, segi="", coord=point, resi=str(resi), ss=ss) for name, point in points.items()]


class SecondaryTests(unittest.TestCase):
    def test_only_unassigned_consistently_mirrored_chains_qualify(self) -> None:
        for signs, expected in (((-1, -1, -1), {("", "A")}), ((1, 1, 1), set()),
                                ((-1, -1, 0), set()), ((-1, -1, -1, 1), set())):
            atoms = [a for i, sign in enumerate(signs) for a in backbone(i, sign)]
            cmd = FakeCmd(returns={"get_model": SimpleNamespace(atom=atoms)})
            self.assertEqual(secondary._unassigned_d_chains(cmd, "obj"), expected)

    def test_supplied_sheet_and_helix_assignments_are_preserved(self) -> None:
        for ss in ("S", "H"):
            atoms = [a for i in range(4) for a in backbone(i, -1, ss if i == 2 else "")]
            cmd = FakeCmd(returns={"get_model": SimpleNamespace(atom=atoms)})
            self.assertEqual(secondary.complete_secondary(cmd, "obj"), 0)
            self.assertFalse(cmd.named("dss"))
            self.assertFalse(cmd.named("alter"))

    def test_failure_cleans_up_only_the_temporary_structure(self) -> None:
        atoms = [a for i in range(4) for a in backbone(i, -1)]
        cmd = FakeCmd(returns={"get_model": SimpleNamespace(atom=atoms), "dss": mock.Mock(side_effect=RuntimeError)})
        with self.assertRaises(RuntimeError):
            secondary.complete_secondary(cmd, "obj")
        self.assertEqual(cmd.named("delete"), [("_mirrored",)])
        self.assertEqual(cmd.named("alter_state"), [(1, "_mirrored", "x=-x")])
        self.assertFalse(cmd.named("alter"))


class InteractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.atoms = [
            atom(index=1, segi="", chain="AB", resn="TYR", resi="35A", ins_code="A", hetatm=False),
            atom(index=7, segi="", chain="B", resn="CUSTOM", resi="5", hetatm=True),
            atom(index=8, segi="", chain="C", resn="X00", resi="5", hetatm=True, name="C1"),
        ]
        self.model = SimpleNamespace(atom=self.atoms, bond=[SimpleNamespace(index=(1, 2), order=1)])
        self.report = ET.fromstring("""
            <report><plipversion>3</plipversion><bindingsite><identifiers><chain>Z</chain>
            <members><member>X01:Z:1</member><member>X00:Z:2</member></members></identifiers>
            <interactions><hydrogen_bonds><hydrogen_bond>
            <reschain>A</reschain><resnr>1</resnr><reschain_lig>Z</reschain_lig><resnr_lig>1</resnr_lig>
            <dist_d-a>2.91</dist_d-a><don_angle>151</don_angle><protisdon>False</protisdon>
            <protcoo><x>0</x><y>0</y><z>0</z></protcoo><ligcoo><x>2.91</x><y>0</y><z>0</z></ligcoo>
            </hydrogen_bond></hydrogen_bonds></interactions></bindingsite></report>
        """)

    def test_remapping_preserves_links_long_codes_and_original_numbers(self) -> None:
        pdb, original, members = interactions._pdb(self.model, {7, 8}, True)
        self.assertEqual(members, {"X01:Z:1", "X00:Z:2"})
        self.assertIn("CONECT    2    3", pdb)
        self.assertIn("MODRES TEMP X01 Z", pdb)
        self.assertEqual(residue_number(self.atoms[0]), "35A")
        entry, = interactions._parse(self.report, original, members)
        self.assertEqual(entry["receptor"], {"chain": "AB", "resi": "35A", "resn": "TYR"})
        self.assertEqual(entry["ligand"], {"chain": "B", "resi": "5", "resn": "CUSTOM"})
        self.assertEqual((entry["donor"], entry["distance"], entry["donor_angle"]), ("ligand", 2.91, 151))

    def test_incomplete_coverage_and_unmapped_references_fail(self) -> None:
        _, original, members = interactions._pdb(self.model, {7, 8}, True)
        with self.assertRaisesRegex(ValueError, "recognized 2 of 3"):
            interactions._parse(self.report, original, members | {"MIS:Z:3"})
        with self.assertRaisesRegex(ValueError, "Unmapped"):
            interactions._parse(self.report, {}, members)
        self.report.find(".//ligcoo/x").text = "NaN"
        with self.assertRaisesRegex(ValueError, "Invalid coordinates"):
            interactions._parse(self.report, original, members)

    def test_single_altloc_is_allowed_and_mixed_conformers_fail(self) -> None:
        self.atoms[1].alt = "A"
        interactions._pdb(self.model, {7, 8}, True)
        self.atoms.append(atom(index=9, segi="", chain="B", resn="CUSTOM", resi="5", hetatm=True, alt="B"))
        with self.assertRaisesRegex(ValueError, "alternate conformation"):
            interactions._pdb(self.model, {7, 8, 9}, True)

    def test_plip_is_optional_and_never_falls_back_to_distances(self) -> None:
        cmd = FakeCmd()
        with mock.patch.object(interactions, "plip_executable", return_value=None):
            with self.assertRaisesRegex(ValueError, "PLIP_BIN"):
                interactions.plip(cmd, "host", "binder")
        self.assertFalse(cmd.calls)

    def test_profiles_draw_only_matching_interactions_on_request(self) -> None:
        cmd = FakeCmd(returns={"get_model": self.model, "get_object_list": ["obj"], "get_state": 1,
                               "index": [("obj", 7), ("obj", 8)],
                               "count_atoms": lambda cmd, sel: 0 if ") and ((" in sel else 2})
        with mock.patch.object(interactions, "plip_executable", return_value="plip"), \
                mock.patch.object(interactions, "_run", return_value=self.report) as run, \
                mock.patch.object(interactions, "_draw") as draw:
            result = interactions.plip(cmd, "host", "binder")
            self.assertEqual((result["mode"], result["counts"]), ("peptide", {"hydrogen_bond": 1}))
            self.assertIsNone(result["object"])
            self.assertEqual(run.call_args.args[2:], (True, False))
            empty = interactions.plip(cmd, "host", "binder", types=["salt_bridge"], show_name="dashes")
            self.assertIsNone(empty["object"])
            draw.assert_not_called()
            shown = interactions.plip(cmd, "host", "binder", types=["hydrogen_bond"], nohydro=True, show_name="dashes")
            self.assertEqual(shown["object"], "dashes")
            self.assertEqual(run.call_args.args[2:], (True, True))
            draw.assert_called_once_with(cmd, "dashes", result["interactions"])


if __name__ == "__main__":
    unittest.main()
