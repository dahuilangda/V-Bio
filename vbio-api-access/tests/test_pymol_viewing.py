from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pymol_support import FakeCmd, atom
from pymol_ops import viewing
from pymol_ops.viewing import color, get_setting, hide, label, set_setting, setting, show, spectrum, unset_setting

CA_ATOMS = [atom(index=1, chain="A", resn="GLY", resi="16", name="CA"), atom(index=2, chain="B", resn="LIG", resi="1", name="C1", symbol="C")]
LIGAND_ATOMS = [atom(index=1, chain="B", resn="LIG", resi="1", name="C1", symbol="C"), atom(index=2, chain="B", resn="LIG", resi="1", name="N1", symbol="N")]


def colors_of(cmd: FakeCmd) -> list[tuple]:
    return [(args[0], args[1]) for args in cmd.named("color")]


class RepresentationTests(unittest.TestCase):
    def test_show_reports_how_many_atoms_carry_the_representation(self) -> None:
        cmd = FakeCmd(atoms={"ligand": LIGAND_ATOMS}, counts={"(ligand) and rep sticks": 2})
        self.assertEqual(show(cmd, "sticks", "ligand"), {"representation": "sticks", "selection": "ligand", "only": False, "atoms": 2})
        self.assertEqual(cmd.named("show"), [("sticks", "ligand")])
        show(cmd, "sticks", "ligand", only=True)
        self.assertEqual(cmd.named("show_as"), [("sticks", "ligand")])
        self.assertEqual(hide(cmd, selection="ligand"), {"representation": "everything", "selection": "ligand", "atoms": 2})
        self.assertEqual(cmd.named("hide"), [("everything", "ligand")])

    def test_unknown_representations_and_empty_selections_are_refused(self) -> None:
        cmd = FakeCmd(counts={"ghost": 0})
        with self.assertRaisesRegex(ValueError, "Unknown representation 'sticks2'.*lines, spheres, sticks"):
            show(cmd, "sticks2", "ligand")
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            hide(cmd, "sticks", "ghost")
        self.assertEqual(cmd.named("hide"), [])


class ColorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cmd = FakeCmd(atoms={"polymer": CA_ATOMS}, returns={"get_color_tuple": lambda cmd, name: {"marine": (0.0, 0.5, 1.0), "0x36495E": (0.2, 0.3, 0.4)}.get(name)})

    def test_one_color_is_checked_before_pymol_applies_it(self) -> None:
        self.assertEqual(color(self.cmd, "marine", "polymer")["colors"], {})
        self.assertEqual(colors_of(self.cmd), [("marine", "polymer")])
        color(self.cmd, "#36495E", "polymer")
        self.assertEqual(colors_of(self.cmd)[-1], ("0x36495E", "polymer"))
        with self.assertRaisesRegex(ValueError, "Unknown color 'no_such_color'.*0xRRGGBB"):
            color(self.cmd, "no_such_color", "polymer")
        self.assertEqual(len(colors_of(self.cmd)), 2)

    def test_by_chain_uses_the_palette_in_chain_order(self) -> None:
        result = color(self.cmd, "by-chain", "polymer", palette="npg")
        self.assertEqual(result["colors"], {"A": "0x3C5488", "B": "0x00A087"})
        self.assertEqual(colors_of(self.cmd), [("npg_chain_1", "(polymer) and chain 'A'"), ("npg_chain_2", "(polymer) and chain 'B'")])
        self.assertIn(("npg_chain_1", [round(0x3C / 255, 4), round(0x54 / 255, 4), round(0x88 / 255, 4)]), self.cmd.named("set_color"))
        self.assertEqual(color(self.cmd, "by-chain", "polymer")["colors"], {"A": "0x83B8CB", "B": "0xBACA85"})

    def test_by_secondary_structure_and_by_element(self) -> None:
        self.assertEqual(color(self.cmd, "by-ss", "polymer")["colors"],
                         {"helix": "atlas_binder", "sheet": "atlas_pocket", "loop": "atlas_surface"})
        self.assertEqual([args[1] for args in colors_of(self.cmd)], ["(polymer) and ss H", "(polymer) and ss S", "(polymer) and polymer.protein and not ss H+S"])
        self.assertEqual(color(self.cmd, "by-element", "polymer", carbon="marine")["colors"]["carbon"], "marine")
        self.assertEqual(colors_of(self.cmd)[3:5], [("marine", "(polymer) and elem C"), ("element_n", "(polymer) and elem N")])


class SpectrumTests(unittest.TestCase):
    def test_a_gradient_reports_its_range_and_putty_draws_a_thickened_cartoon(self) -> None:
        cmd = FakeCmd(atoms={"polymer": CA_ATOMS}, returns={"spectrum": lambda cmd, *args, **kwargs: (4.13, 31.09)})
        result = spectrum(cmd, "b", "polymer", minimum=10, maximum=60)
        self.assertEqual(result, {"expression": "b", "palette": "gray90 marine", "selection": "polymer", "range": [4.13, 31.09],
                                  "putty": False, "residue_wise": True})
        self.assertEqual(cmd.named("spectrum"), [("b", "gray90 marine", "polymer", 10, 60)])
        self.assertEqual(cmd.named("cartoon"), [])
        result = spectrum(cmd, "b", "polymer", putty=True)
        self.assertTrue(result["putty"])
        self.assertEqual(cmd.named("show"), [("cartoon", "(polymer) and (name CA or name P) and present")])
        self.assertEqual(cmd.named("cartoon"), [("putty", "(polymer) and (name CA or name P) and present")])
        self.assertEqual(cmd.named("set"), [("cartoon_flat_sheets", 0, "polymer")])
        with self.assertRaisesRegex(ValueError, "Unknown spectrum expression 'plddt'.*b, q, count, pc"):
            spectrum(cmd, "plddt", "polymer")


class LabelTests(unittest.TestCase):
    def test_residues_are_labelled_on_ca_by_default_and_atoms_on_request(self) -> None:
        cmd = FakeCmd(atoms={"pocket": CA_ATOMS, "(pocket) and name CA": CA_ATOMS[:1]},
                      counts={"(ligand) and name CA and elem C and q > 0": 0})
        result = label(cmd, "pocket")
        self.assertTrue(result["per_residue"])
        self.assertEqual(result["layers"], ["obj_labels"])
        self.assertEqual(cmd.named("label")[0][0], "obj_labels")
        result = label(cmd, "pocket", text="name", every_atom=True)
        self.assertEqual((result["per_residue"], cmd.named("label")[-1]), (False, ("pocket", "name")))
        label(cmd, "ligand", text="name")
        self.assertEqual(cmd.named("label")[-1], ("ligand", "name"))

        def failing(cmd, selection, expression, **kwargs):
            raise NameError("name 'no_such_var' is not defined")
        with self.assertRaisesRegex(ValueError, "Invalid label text 'no_such_var'"):
            label(FakeCmd(returns={"label": failing}), "pocket", text="no_such_var", every_atom=True)

    def test_label_settings_are_applied_only_when_given(self) -> None:
        cmd = FakeCmd(atoms={"pocket": CA_ATOMS}, returns={"get_color_tuple": lambda cmd, name: (1.0, 1.0, 1.0)})
        label(cmd, "pocket", text="resn", every_atom=True, size=-0.5, color="black", outline="white", position=(0, 0, 1.5))
        self.assertEqual(cmd.named("set"), [("label_color", "black", "pocket"), ("label_size", -0.5, "pocket"),
                                            ("label_outline_color", "white", "pocket"),
                                            ("label_position", [0.0, 0.0, 1.5], "pocket")])
        with self.assertRaisesRegex(ValueError, "three numbers"):
            label(cmd, "pocket", position=(1.0, 2.0))
        self.assertEqual(label(cmd, "pocket", clear=True), {"selection": "pocket", "cleared": True})
        self.assertEqual(cmd.named("hide"), [("labels", "pocket")])


class SettingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cmd = FakeCmd(objects=("t",), atoms={"t and polymer": CA_ATOMS}, counts={"ghost": 0},
                           returns={"get_setting_tuple": lambda cmd, name, scope="": ((1, (1,)) if name == "orthoscopic" else (3, (0.25,))),
                                                                                           "get_setting_text": lambda cmd, name, scope="": "0.25000"})

    def test_missing_setting_reports_the_name(self) -> None:
        self.cmd.returns["get_setting_tuple"] = mock.Mock(side_effect=KeyError(None))
        with self.assertRaisesRegex(ValueError, "unknown Setting: 'missing_setting'"):
            set_setting(self.cmd, "missing_setting", 1)
        self.assertFalse(self.cmd.named("set"))

    def test_values_are_coerced_to_the_type_of_the_setting(self) -> None:
        self.assertEqual(viewing._coerce(1, "on"), 1)
        self.assertEqual(viewing._coerce(1, "false"), 0)
        self.assertEqual(viewing._coerce(2, "3"), 3)
        self.assertEqual(viewing._coerce(3, "0.5"), 0.5)
        self.assertEqual(viewing._coerce(4, "0,0,1.5"), [0.0, 0.0, 1.5])
        self.assertEqual(viewing._coerce(6, "white"), "white")
        with self.assertRaisesRegex(ValueError, "three numbers"):
            viewing._coerce(4, "a b")

    def test_set_reports_the_previous_value_and_accepts_a_selection(self) -> None:
        self.assertEqual(set_setting(self.cmd, "stick_radius", "0.3", "t"), {"setting": "stick_radius", "selection": "t", "previous": "0.25000", "value": "0.25000"})
        self.assertEqual(self.cmd.named("set"), [("stick_radius", 0.3, "t")])
        self.assertEqual(set_setting(self.cmd, "stick_radius", "0.3", "t and polymer"), {"setting": "stick_radius", "selection": "t and polymer", "atoms": 2})
        self.assertEqual(self.cmd.named("set")[-1], ("stick_radius", 0.3, "t and polymer"))
        self.assertEqual(get_setting(self.cmd, "orthoscopic"), {"setting": "orthoscopic", "selection": None, "type": "boolean", "value": 1, "text": "0.25000"})
        self.assertEqual(unset_setting(self.cmd, "stick_radius", "t"), {"setting": "stick_radius", "selection": "t", "unset": True})
        self.assertEqual(self.cmd.named("unset"), [("stick_radius", "t")])

    def test_settings_are_read_globally_or_for_one_object_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "Per-atom values cannot be read back"):
            get_setting(self.cmd, "stick_radius", "t and polymer")
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            set_setting(self.cmd, "stick_radius", "0.3", "ghost")

    def test_setting_descriptions_come_from_the_pymol_reference(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "setting_help.csv"
            path.write_text('"ray_trace_mode","controls the ray tracer","int","0"\n"ray_trace_color","outline color","color","-1"\n"comment",,,\n', encoding="utf-8")
            with mock.patch.object(viewing, "setting_help_path", return_value=path):
                entry = {"name": "ray_trace_mode", "description": "controls the ray tracer", "type": "int", "default": "0"}
                self.assertEqual(setting(None, "ray_trace_mode")["settings"], [entry])
                self.assertEqual(setting(None, prefix="ray_trace")["count"], 2)
                self.assertEqual(setting(None, prefix="ray_trace", limit=1), {"count": 2, "settings": [entry], "truncated": True})
                with self.assertRaisesRegex(ValueError, "No setting named 'nosuch_setting'"):
                    setting(None, "nosuch_setting")
        with self.assertRaisesRegex(ValueError, "Give a setting name, or --prefix"):
            setting(None)


if __name__ == "__main__":
    unittest.main()
