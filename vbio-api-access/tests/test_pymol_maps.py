from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from pymol_support import FakeCmd, atom
from pymol_ops.maps import electrostatics, map_object, symmetry

CmdException = type("CmdException", (Exception,), {"__module__": "pymol"})


def session_cmd() -> FakeCmd:
    return FakeCmd(objects=("density", "receptor"), atoms={"density": [atom()], "receptor and polymer": [atom()]}, counts={"ghost": 0, "(receptor) and (ghost)": 0},
                   returns={"get_type": lambda cmd, name: "object:map" if name == "density" else "object:molecule",
                            "get_volume_histogram": lambda cmd, name: [-1.0, 4.9, 0.0, 1.0, 0.0]})


class MapTests(unittest.TestCase):
    def test_info_reads_the_histogram_and_names_what_is_not_a_map(self) -> None:
        cmd = session_cmd()
        self.assertEqual(map_object(cmd, "info", ["density"]), {"map": "density", "min": -1.0, "max": 4.9, "mean": 0.0, "sigma": 1.0})
        with self.assertRaisesRegex(ValueError, "'receptor' is not a map. Loaded maps: density"):
            map_object(cmd, "info", ["receptor"])
        cmd.returns["get_volume_histogram"] = mock.Mock(side_effect=CmdException("failed to get map state"))
        with self.assertRaisesRegex(ValueError, "PyMOL exposes no statistics for the map 'density'.*loaded from a file"):
            map_object(cmd, "info", ["density"])
        with self.assertRaisesRegex(ValueError, "map info takes <map>"):
            map_object(cmd, "info", [])

    def test_meshes_and_surfaces_are_contoured_around_a_selection(self) -> None:
        cmd = session_cmd()
        mesh = map_object(cmd, "mesh", ["density", "receptor and polymer"])
        self.assertEqual((mesh["mesh"], mesh["level"], mesh["buffer"], mesh["carve"]), ("density_mesh", 1.0, 5.0, 1.6))
        self.assertEqual(cmd.named("isomesh"), [("density_mesh", "density", 1.0, "receptor and polymer", 5.0)])
        self.assertEqual(cmd.kwargs("isomesh"), [{"carve": 1.6}])
        surface = map_object(cmd, "surface", ["density", "receptor and polymer"], name="skin", level=2.5, buffer=3.0, carve=1.0)
        self.assertEqual((surface["surface"], surface["level"], surface["buffer"], surface["carve"]), ("skin", 2.5, 3.0, 1.0))
        with self.assertRaisesRegex(ValueError, "already exists"):
            map_object(cmd, "mesh", ["density", "receptor and polymer"], name="receptor")
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            map_object(cmd, "mesh", ["density", "ghost"], name="second")
        with self.assertRaisesRegex(ValueError, "map mesh takes <map> <selection>"):
            map_object(cmd, "mesh", ["density"], name="third")

    def test_levels_colors_and_deletion(self) -> None:
        cmd = session_cmd()
        self.assertEqual(map_object(cmd, "level", ["receptor", "1.5"]), {"level": 1.5, "object": "receptor"})
        self.assertEqual(cmd.named("isolevel"), [("receptor", 1.5)])
        with self.assertRaisesRegex(ValueError, "not a number"):
            map_object(cmd, "level", ["receptor", "high"])
        colored = map_object(cmd, "color", ["density"], minimum=-5, maximum=5)
        self.assertEqual((colored["color"], colored["selection"], colored["range"]), ("density_ramp", "polymer", [-5.0, 5.0]))
        self.assertEqual(cmd.named("ramp_new"), [("density_ramp", "density", [-5.0, 0.0, 5.0], ["red", "white", "blue"])])
        self.assertEqual((cmd.named("set"), cmd.named("show")), ([("surface_color", "density_ramp", "polymer")], [("surface", "polymer")]))
        self.assertEqual(map_object(cmd, "delete", ["receptor"])["delete"], ["receptor"])
        with self.assertRaisesRegex(ValueError, "Unknown map action 'fetch'"):
            map_object(cmd, "fetch", ["x"])


class FieldTests(unittest.TestCase):
    def test_electrostatics_charges_a_copy_and_shows_its_surface(self) -> None:
        pymol = types.ModuleType("pymol")
        pymol.util = types.SimpleNamespace(protein_assign_charges_and_radii=mock.Mock())
        cmd = session_cmd()
        with mock.patch.dict(sys.modules, {"pymol": pymol}):
            result = electrostatics(cmd, "receptor", range=5.0)
        self.assertEqual(result, {"object": "receptor_esp", "map": "receptor_esp_map", "ramp": "receptor_esp_ramp",
                                  "range_kt_e": [-5.0, 5.0], "method": "coulomb_local"})
        pymol.util.protein_assign_charges_and_radii.assert_called_once_with("receptor_esp", _self=cmd)
        self.assertEqual(cmd.named("copy"), [("receptor_esp", "receptor")])
        self.assertEqual(cmd.named("map_new"), [("receptor_esp_map", "coulomb_local", 1.0, "(receptor_esp) and polymer")])
        self.assertEqual(cmd.named("ramp_new"), [("receptor_esp_ramp", "receptor_esp_map", [-5.0, 0.0, 5.0], ["red", "white", "blue"])])
        self.assertEqual(cmd.named("show"), [("surface", "(receptor_esp) and polymer")])
        with self.assertRaisesRegex(ValueError, "Object 'ghost' is not loaded"):
            electrostatics(session_cmd(), "ghost")

    def test_symmetry_creates_mates_named_after_the_object(self) -> None:
        def symexp(cmd, prefix, obj, selection, cutoff):
            cmd.types.update({f"{prefix}01000000": "object:molecule", f"{prefix}02000000": "object:molecule"})
        cmd = session_cmd()
        cmd.returns["symexp"] = symexp
        result = symmetry(cmd, "receptor", cutoff=6.0, around="receptor and resi 1-5", cell=True)
        self.assertEqual((result["count"], result["cell"]), (2, True))
        self.assertEqual(result["created"], ["receptor_sym01000000", "receptor_sym02000000"])
        self.assertEqual(cmd.named("symexp"), [("receptor_sym", "receptor", "(receptor) and (receptor and resi 1-5)", 6.0)])
        self.assertEqual(cmd.named("show"), [("cell", "receptor")])
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            symmetry(session_cmd(), "receptor", around="ghost")


if __name__ == "__main__":
    unittest.main()
