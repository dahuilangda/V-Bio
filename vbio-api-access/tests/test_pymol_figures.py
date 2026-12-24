from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from pymol_support import FakeCmd, atom
from pymol_ops import framing, labels, palettes, series, styling
from pymol_ops.rendering import render

POLYMER = "(obj) and (byres (polymer or (neighbor polymer)))"
NON_NATURAL = "(obj) and (byres ((byres (polymer or (neighbor polymer))) and name CA and not resn " + "+".join(sorted(styling.STANDARD_AA)) + "))"
LIGAND = "(obj) and resn LIG and not polymer"
VIEW = [0.36, 0.48, -0.8, -0.8, 0.6, 0.0, 0.48, 0.64, 0.6, 0.0, 0.0, -100.0, 5.0, -2.0, 1.0, 60.0, 140.0, 20.0]
ORGANIC = ("N", "O", "S", "F", "Cl", "P")


class StructureCmd(FakeCmd):
    def __init__(self, **options: Any) -> None:
        self.polymer = {1, 2, 3, 4, 5, 6, 7, 8}
        self.metals = {11}
        self.current_view = list(VIEW)
        residues = [
            atom(index=1, chain="A", resn="ALA", resi="1", name="N", symbol="N", coord=(1.0, 0.0, 0.0)),
            atom(index=2, chain="A", resn="ALA", resi="1", name="CA", symbol="C", coord=(2.0, 0.0, 0.0)),
            atom(index=3, chain="A", resn="ALA", resi="1", name="C", symbol="C", coord=(3.0, 0.0, 0.0)),
            atom(index=4, chain="A", resn="U73", resi="2", name="N", symbol="N", coord=(4.0, 0.0, 0.0)),
            atom(index=5, chain="A", resn="U73", resi="2", name="CA", symbol="C", coord=(5.0, 0.0, 0.0)),
            atom(index=6, chain="A", resn="U73", resi="2", name="C", symbol="C", coord=(6.0, 0.0, 0.0)),
            atom(index=7, chain="B", resn="GLY", resi="3", name="N", symbol="N", coord=(20.0, 0.0, 0.0)),
            atom(index=8, chain="B", resn="GLY", resi="3", name="CA", symbol="C", coord=(21.0, 0.0, 0.0)),
            atom(index=9, chain="C", resn="LIG", resi="1", name="C1", symbol="C", coord=(10.0, 2.0, 1.0)),
            atom(index=10, chain="C", resn="LIG", resi="1", name="O1", symbol="O", coord=(11.2, 2.0, 1.0)),
            atom(index=11, chain="D", resn="ZN", resi="1", name="ZN", symbol="Zn", coord=(3.0, 4.0, 2.0)),
            atom(index=12, chain="E", resn="HOH", resi="1", name="O", symbol="O", coord=(3.0, 4.0, 3.0)),
        ]
        ligand = [entry for entry in residues if entry.resn == "LIG"]
        pocket = [entry for entry in residues if entry.index in (1, 2, 3, 4, 5, 6)]
        carbons = [entry for entry in pocket if entry.name == "CA"]
        super().__init__(objects=("obj",), selections=("obj_lig", "obj_pocket", "obj_receptor", "obj_binder", "obj_interface",
                                                       "obj_binder_interface"), atoms={
            "obj": residues, "obj_lig": ligand, "obj_pocket": pocket, "obj_receptor": pocket, "obj_binder": pocket,
            "obj_interface": pocket, "obj_binder_interface": pocket, "(obj_pocket) and name CA": carbons,
            "(obj_binder_interface) and name CA": carbons,
        }, returns={
            "get_fastastr": lambda cmd, selection: ">obj_A\nMA\n>obj_B\nGGGGGGGGGG" if selection == POLYMER else "",
            "get_extent": lambda cmd, selection: ([0.0, 0.0, 0.0], [20.0, 10.0, 10.0]),
            "get_color_tuple": lambda cmd, color: (0.1, 0.2, 0.3),
        }, **options)

    def iterate(self, selection: str, expression: str, space: dict | None = None) -> int:
        self.calls.append(("iterate", (selection, expression), {"space": space}))
        if space is not None:
            space["ids"] |= (self.polymer if "polymer" in selection else set()) | (self.metals if "metals" in selection else set())
        return 0

    def find_pairs(self, *args: Any, **kwargs: Any) -> list:
        self.calls.append(("find_pairs", args, kwargs))
        return []

    def count_atoms(self, selection: str) -> int:
        if " of (byres (obj and index " in selection:
            self.calls.append(("count_atoms", (selection,), {}))
            return 7 if "index 5))" in selection else 4
        return FakeCmd.__getattr__(self, "count_atoms")(selection)

    def get_view(self) -> list[float]:
        return list(self.current_view)

    def set_view(self, view: Any) -> int:
        self.calls.append(("set_view", (tuple(view),), {}))
        return 0


def calls(cmd: Any, name: str) -> list[tuple]:
    return [args for called, args, _ in cmd.calls if called == name]


class PaletteTests(unittest.TestCase):
    def test_codes_become_unit_rgb(self) -> None:
        self.assertEqual(palettes.rgb("8E97CC"), [round(0x8E / 255, 4), round(0x97 / 255, 4), round(0xCC / 255, 4)])
        self.assertEqual(palettes.rgb("000000"), [0.0, 0.0, 0.0])

    def test_registration_names_every_role_chain_band_and_element(self) -> None:
        cmd = FakeCmd()
        colors = palettes.register_palette(cmd, "npg")
        self.assertEqual(colors, palettes.PALETTES["npg"])
        named = [args[0] for args in calls(cmd, "set_color")]
        self.assertEqual(named[:len(palettes.ROLES)], [f"npg_{role}" for role in palettes.ROLES])
        self.assertEqual(named[len(palettes.ROLES):-10], [f"npg_chain_{index}" for index in range(1, 9)])
        self.assertEqual(named[-10:-6], ["confidence_0", "confidence_50", "confidence_70", "confidence_90"])
        self.assertEqual(named[-6:], [f"element_{element.lower()}" for element in ORGANIC])

    def test_every_palette_is_complete_and_keeps_the_ligand_off_the_element_colors(self) -> None:
        for name, entry in palettes.PALETTES.items():
            self.assertTrue(set(palettes.ROLES) <= set(entry) and len(entry["chains"]) >= 6, name)
            self.assertEqual(len(set(entry["chains"])), len(entry["chains"]), name)
        self.assertEqual({entry["ligand"] for entry in palettes.PALETTES.values()} & set(palettes.ELEMENTS.values()), set())
        with self.assertRaisesRegex(ValueError, "Unknown palette 'lab'.*atlas"):
            palettes.register_palette(FakeCmd(), "lab")


class SeriesTests(unittest.TestCase):
    def test_a_series_sets_its_background_its_settings_and_screen_labels(self) -> None:
        cmd = FakeCmd()
        look = series.apply_series(cmd, "slides")
        self.assertEqual((look["series"], look["palette"], look["context_transparency"], look["label_size"], look["screen_label_size"]),
                         ("slides", "tableau", 0.55, 18, 26))
        self.assertEqual(calls(cmd, "bg_color"), [("0x14181D",)])
        settings = dict(calls(cmd, "set"))
        self.assertEqual((settings["label_color"], settings["ray_opaque_background"], settings["label_size"]), ("0x14181D", 1, 26))
        self.assertEqual(calls(cmd, "unset"), [("label_outline_color",)])
        self.assertEqual((settings["orthoscopic"], settings["ray_trace_mode"], settings["ambient_occlusion_mode"]), (1, 0, 2))
        self.assertIn(("set_color", ("tableau_hotspot", palettes.rgb("E15759")), {}), cmd.calls)

    def test_the_default_series_uses_shaded_ribbons_on_white(self) -> None:
        cmd = FakeCmd()
        look = series.apply_series(cmd, "atlas", transparent=True)
        settings = dict(calls(cmd, "set"))
        self.assertEqual((settings["ray_trace_mode"], settings["ambient_occlusion_mode"], look["label_size"]), (1, 2, 15))
        self.assertEqual((calls(cmd, "bg_color"), settings["ray_opaque_background"]), ([("white",)], 0))

    def test_detail_geometry_and_stick_sizes_follow_the_series(self) -> None:
        cmd = FakeCmd()
        series.apply_series(cmd, "atlas", detail=True)
        detail = dict(calls(cmd, "set"))
        self.assertEqual((detail["cartoon_side_chain_helper"], detail["cartoon_flat_sheets"], detail["valence"]), (0, 0, 0))
        self.assertGreater(series.stick_radius(cmd, "ligand"), series.stick_radius(cmd, "interface"))
        series.apply_series(cmd, "atlas")
        overview = dict(calls(cmd, "set"))
        self.assertEqual((overview["cartoon_side_chain_helper"], overview["cartoon_flat_sheets"]), (0, 1))
        series.apply_series(cmd, "journal")
        journal = dict(calls(cmd, "set"))
        self.assertEqual((journal["valence"], journal["stick_ball"], series.stick_radius(cmd, "ligand")), (1, 0, 0.2))

    def test_the_active_look_is_the_default_until_a_series_is_applied(self) -> None:
        cmd = FakeCmd()
        self.assertEqual(series.active(cmd)["series"], "atlas")
        look = series.apply_series(cmd, "journal", palette="okabe-ito")
        self.assertEqual((series.active(cmd)["palette"], look["palette"], look["outline"], look["leader"]),
                         ("okabe-ito", "okabe-ito", "white", "okabe-ito_contact"))
        self.assertIn(("set_color", ("okabe-ito_binder", palettes.rgb("0072B2")), {}), cmd.calls)
        with self.assertRaisesRegex(ValueError, "Unknown series 'poster'.*atlas.*journal.*slides.*mono"):
            series.apply_series(FakeCmd(), "poster")

    def test_every_series_carries_the_look_a_motif_needs(self) -> None:
        for name, entry in series.SERIES.items():
            self.assertIn(entry["palette"], palettes.PALETTES, name)
            self.assertEqual(set(series.look(name)), {"series", "palette", "transparent", "context_transparency", "label_color",
                                                      "outline", "leader", "label_size", "screen_label_size"}, name)
            self.assertEqual((series.look(name)["leader"], series.look(name)["outline"]),
                             (entry["leader"] or f"{entry['palette']}_contact", entry["outline"]), name)
            self.assertGreaterEqual(entry["screen_label_size"], entry["label_size"], name)
            self.assertNotIn("label_size", entry["settings"], name)
        self.assertEqual(series.look("atlas", "npg"), {**series.look("atlas"), "palette": "npg", "leader": "npg_contact"})


class FramingTests(unittest.TestCase):
    def test_camera_and_model_points_are_inverse(self) -> None:
        point = [3.0, -4.0, 7.5]
        camera = framing.camera_point(VIEW, point)
        self.assertEqual([round(value, 9) for value in framing.model_point(VIEW, camera)], point)
        self.assertEqual(framing.camera_point(VIEW, VIEW[framing.ORIGIN:framing.ORIGIN + 3]), [0.0, 0.0, 0.0])
        self.assertAlmostEqual(framing.half_height(StructureCmd(), VIEW), 100.0 * math.tan(math.radians(10)), places=9)

    def test_the_turn_is_a_rotation_that_sends_a_direction_behind_the_scene(self) -> None:
        for degrees in (1, 20, 90, 150, 179):
            for heading in (0, 40, 210, 300):
                direction = [math.sin(math.radians(degrees)) * math.cos(math.radians(heading)),
                             math.sin(math.radians(degrees)) * math.sin(math.radians(heading)), -math.cos(math.radians(degrees))]
                turn = framing._turn_away(direction)
                moved = [sum(turn[row][column] * direction[column] for column in range(3)) for row in range(3)]
                self.assertAlmostEqual(max(abs(value - target) for value, target in zip(moved, [0, 0, -1])), 0.0, places=9)
                for first in range(3):
                    for second in range(3):
                        dot = sum(turn[row][first] * turn[row][second] for row in range(3))
                        self.assertAlmostEqual(dot, 1.0 if first == second else 0.0, places=9)
        self.assertEqual(framing._turn_away([0, 0, -1]), [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])
        self.assertEqual(framing._turn_away([0, 0, 1]), [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]])

    def test_face_puts_the_focus_in_front_of_the_context_with_a_unit_rotation(self) -> None:
        cmd = StructureCmd()
        cmd.atoms["focus"] = [atom(index=1, coord=(0.0, 0.0, 0.0))]
        cmd.atoms["around"] = [atom(index=2, coord=(30.0, 5.0, -2.0)), atom(index=3, coord=(20.0, -5.0, 8.0))]
        view = framing.face(cmd, "focus", "around")
        self.assertEqual(calls(cmd, "set_view"), [(tuple(view),)])
        focus, context = (framing.camera_point(view, list(cmd.atoms[name][0].coord)) for name in ("focus", "around"))
        self.assertGreater(focus[2], context[2])
        self.assertEqual(view[11], VIEW[11])
        for column in range(3):
            self.assertAlmostEqual(math.sqrt(sum(view[3 * column + row] ** 2 for row in range(3))), 1.0, places=9)

    def test_face_keeps_the_view_when_the_two_centres_coincide(self) -> None:
        cmd = StructureCmd()
        cmd.atoms["focus"] = [atom(index=1, coord=(0.0, 0.0, 0.0))]
        self.assertEqual(framing.face(cmd, "focus", "focus"), VIEW)
        self.assertEqual(calls(cmd, "set_view"), [])
        with self.assertRaisesRegex(ValueError, "Selection 'ghost' matched 0 atoms"):
            framing.face(cmd, "ghost", "focus")

    def test_labels_are_brought_in_front_only_in_an_orthoscopic_view(self) -> None:
        cmd = StructureCmd()
        self.assertIsNone(framing.bring_to_front(cmd, list(VIEW[:17]) + [-20.0]))
        self.assertEqual(calls(cmd, "set_view"), [])
        front = framing.bring_to_front(cmd, list(VIEW))
        self.assertGreater(front, 0.0)
        widened = calls(cmd, "set_view")[0][0]
        self.assertEqual(widened[15], -VIEW[11] - front - 1.0)
        self.assertEqual(widened[:15], tuple(VIEW[:15]))

    def test_a_cut_opens_the_scene_just_in_front_of_a_selection(self) -> None:
        cmd = StructureCmd()
        nearest = max(framing.camera_point(VIEW, list(entry.coord))[2] for entry in cmd.atoms["obj_lig"])
        plane = framing.cut_in_front(cmd, "obj_lig")
        view = calls(cmd, "set_view")[0][0]
        self.assertAlmostEqual(plane, nearest + 0.5)
        self.assertEqual(view[15], -VIEW[11] - (nearest + 0.5))

    def test_framing_leaves_room_proportional_to_the_selection(self) -> None:
        cmd = StructureCmd()
        framing.frame(cmd, "obj_lig or obj_pocket", 0.25)
        framing.frame(cmd, "obj_lig or obj_pocket", 0.08)
        self.assertEqual(calls(cmd, "zoom"), [("obj_lig or obj_pocket", 9.0), ("obj_lig or obj_pocket", 5.6)])
        cmd.returns["get_extent"] = lambda cmd, selection: None
        framing.frame(cmd, "obj_lig", 0.25)
        self.assertEqual(calls(cmd, "zoom")[-1], ("obj_lig", 4.0))


class LabelTests(unittest.TestCase):
    @staticmethod
    def cgo() -> SimpleNamespace:
        return SimpleNamespace(BEGIN=1, LINES=2, COLOR=3, VERTEX=4, END=5)

    def test_the_text_width_follows_the_characters(self) -> None:
        self.assertAlmostEqual(labels._text_width("Asp189"), (0.042 + 2 * 0.031 + 3 * 0.0343) * 1.04 + 2 * labels.PADDING)
        self.assertAlmostEqual(labels._text_width("M888") - labels._text_width("i888"), (0.042 - 0.031) * 1.04)
        self.assertGreater(labels._text_width("M"), 2 * labels.PADDING)

    def test_residues_are_ranked_by_the_contacts_of_the_whole_residue(self) -> None:
        cmd = StructureCmd()
        rows = labels._ranked(cmd, "obj_pocket", "obj_lig", 8)
        self.assertEqual([(row["resi"], row["contacts"]) for row in rows], [("2", 7), ("1", 4)])
        self.assertEqual(labels._ranked(cmd, "obj_pocket", "obj_lig", 1), rows[:1])
        self.assertEqual(calls(cmd, "count_atoms")[:2],
                         [("(obj_lig) within 4.0 of (byres (obj and index 2))",), ("(obj_lig) within 4.0 of (byres (obj and index 5))",)])
        with self.assertRaisesRegex(ValueError, "has no residue to label"):
            labels._ranked(StructureCmd(), "obj_binder and name CB", "obj_lig", 8)

    def test_boxes_never_overlap_and_stay_inside_the_frame(self) -> None:
        step, value = 0.6180339887, 0.0
        for aspect in (4 / 3, 16 / 9, 1.0, 0.75):
            for center, spread in (((0.0, 0.0), 0.1), ((0.2, 0.25), 0.5), ((-0.2, -0.2), 0.3), ((0.9, 0.8), 0.4)):
                for count in (2, 5, 8):
                    anchors = []
                    for _ in range(count):
                        value = (value + step) % 1.0
                        anchors.append([max(-aspect, min(aspect, center[0] + (value - 0.5) * 2 * spread)),
                                        max(-1.0, min(1.0, center[1] + ((value * 7.3) % 1.0 - 0.5) * 2 * spread))])
                    obstacles = ([-0.5, 0.0, 0.5, 1.0], [(0.0, 0.0), (0.5, -0.2), (-0.5, 0.3), (1.0, 0.8)], 0.06)
                    placed = labels._place(anchors, ["Asp189"] * count, obstacles, aspect, 0.83)
                    for first in range(count):
                        box = placed[first][2]
                        self.assertTrue(-aspect <= box[0] and box[2] <= aspect and -1 <= box[1] and box[3] <= 1, (aspect, count, box))
                        for second in range(first + 1, count):
                            self.assertFalse(labels._overlaps(box, placed[second][2]), (aspect, center, count, box, placed[second][2]))

    def test_offsets_follow_the_label_position_rule(self) -> None:
        anchor, units = [0.10, -0.20], 20.0
        for kind, sign, box, expected in (
            ("side", 1, (0.12, -0.24, 0.33, -0.17), [1.4, 0.0]), ("side", -1, (-0.33, -0.24, 0.08, -0.17), [-1.4, 0.0]),
            ("up", 1, (0.12, -0.18, 0.33, -0.11), [1.4, 1.4]), ("up", 0, (-0.045, -0.18, 0.245, -0.11), [0.0, 1.4]),
            ("down", -1, (-0.33, -0.33, 0.08, -0.22), [-1.4, -1.4]), ("down", 1, (0.12, -0.33, 0.33, -0.26), [1.4, -2.2]),
        ):
            self.assertEqual([round(value, 9) for value in labels._offsets(kind, sign, box, anchor, units)], expected)

    def test_compact_names_preserve_modifications_and_disambiguate_only_duplicates(self) -> None:
        rows = [dict(chain=chain, resn=resn, resi=resi) for chain, resn, resi in
                [("A", "PHE", "33"), ("A", "TRP", "394"), ("B", "PHE", "33"), ("A", "MLE", "5A")]]
        self.assertEqual(labels._residue_names(rows), ["A:F33", "W394", "B:F33", "MLE5A"])

    def test_labels_are_drawn_in_front_with_leaders_and_kept_for_a_later_reflow(self) -> None:
        cmd = StructureCmd()
        with mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=self.cgo())}):
            result = labels.place_labels(cmd, "obj_pocket", partner="obj_lig", avoid="obj_lig or obj_pocket", limit=1, name="obj_labels",
                                         color="atlas_contact")
        self.assertEqual(result, {"labeled": [{"chain": "A", "resn": "U73", "resi": "2", "contacts": 7}], "leaders": "obj_labels_leaders"})
        front = max(framing.camera_point(VIEW, [x, y, z])[2] for x in (0.0, 20.0) for y in (0.0, 10.0) for z in (0.0, 10.0)) + 1.0
        anchor = framing.camera_point(VIEW, list(cmd.atoms["obj"][4].coord))
        self.assertEqual(calls(cmd, "set_view")[-1][0][15], -VIEW[11] - front - 1.0)
        x, y, z = calls(cmd, "set")[0][1]
        self.assertEqual((calls(cmd, "set")[0][2], z, y == 0.0 or abs(y) > 1.0, x > 1.0 or x < -1.0),
                         ("obj and index 5", 1.0 + front + 0.5 - anchor[2], True, True))
        self.assertEqual(calls(cmd, "label"), [("obj_labels_target", '"%s%s" % (resn.capitalize(), resi)')])
        self.assertEqual(calls(cmd, "delete"), [("obj_labels_leaders",), ("obj_labels_target",)])
        self.assertEqual((calls(cmd, "load_cgo"), cmd.kwargs("load_cgo")), ([(mock.ANY, "obj_labels_leaders", 1)], [{"zoom": 0}]))
        self.assertEqual(calls(cmd, "load_cgo")[0][0][:6], [1, 2, 3, 0.1, 0.2, 0.3])
        self.assertEqual((labels.has_labels(cmd), labels.DRAWN[cmd]), (True, tuple(VIEW)))
        self.assertEqual(labels.LAYOUTS[cmd][0]["avoid"], "obj_lig or obj_pocket")

    def test_a_cut_keeps_labels_just_behind_the_cut_plane_and_the_depth_is_never_scaled(self) -> None:
        cmd = StructureCmd()
        cmd.returns["get_viewport"] = (640, 480)
        with mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=self.cgo())}):
            labels.place_labels(cmd, "obj_pocket", partner="obj_lig", limit=1, name="obj_labels", color="atlas_contact", cut="obj_lig")
            nearest = max(framing.camera_point(VIEW, list(entry.coord))[2] for entry in cmd.atoms["obj_lig"])
            anchor = framing.camera_point(VIEW, list(cmd.atoms["obj"][4].coord))
            screen = calls(cmd, "set")[0][1]
            self.assertAlmostEqual(screen[2], -1.0 + nearest + 0.5 - 0.15 - anchor[2])
            self.assertEqual(calls(cmd, "set_view")[-1][0][15], -VIEW[11] - (nearest + 0.5))
            self.assertEqual(labels.print_labels(cmd, 960, 720, 15, "white"), 1.5)
        printed = [args for args in calls(cmd, "set") if args[0] == "label_position"][-1][1]
        self.assertEqual((printed[2], printed[0] != screen[0]), (screen[2], True))
        self.assertIn(("label_size", 10.0), calls(cmd, "set"))
        self.assertIn(("label_outline_color", "white"), calls(cmd, "set"))

    def test_a_render_prints_the_labels_then_restores_the_screen_style_and_settle_follows_the_view(self) -> None:
        cmd = StructureCmd()
        cmd.returns["get_viewport"] = (640, 480)

        def png(path: str, **kwargs: Any) -> int:
            Path(path).write_bytes(b"png")
            return 1
        cmd.png = png
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=self.cgo())}):
            series.apply_series(cmd, "atlas")
            labels.place_labels(cmd, "obj_pocket", partner="obj_lig", limit=1, name="obj_labels", color="atlas_contact")
            render(cmd, str(Path(tmp) / "figure.png"), draft=True, width=160, height=160)
            self.assertEqual([args[1] for name, args, _ in cmd.calls if name == "set" and args[0] == "label_size"], [22.0, 10.0, 22.0])
            self.assertEqual(calls(cmd, "unset")[-1], ("label_outline_color",))
            drawn = len(calls(cmd, "load_cgo"))
            labels.settle_labels(cmd)
            self.assertEqual(len(calls(cmd, "load_cgo")), drawn)
            cmd.current_view = VIEW[:3] + [-0.6, 0.0, 0.8] + VIEW[6:]
            labels.settle_labels(cmd)
            self.assertEqual(len(calls(cmd, "load_cgo")), drawn + 1)
            labels.settle_labels(cmd)
            self.assertEqual(len(calls(cmd, "load_cgo")), drawn + 1)
            cmd.types.pop("obj_pocket")
            labels.settle_labels(cmd)
        self.assertFalse(labels.has_labels(cmd))

    def test_the_viewport_is_read_safely_and_the_label_count_is_positive(self) -> None:
        self.assertEqual((labels.viewport(FakeCmd()), labels.viewport_aspect(FakeCmd()), labels.output_scale(FakeCmd(), 720)), ((0, 0), 4 / 3, 1.0))
        narrow = StructureCmd()
        narrow.returns["get_viewport"] = (1, 408)
        self.assertEqual((labels.viewport(narrow), labels.viewport_aspect(narrow)), ((1, 408), 4 / 3))
        wide = StructureCmd()
        wide.returns["get_viewport"] = (1280, 720)
        self.assertEqual((labels.viewport_aspect(wide), labels.output_scale(wide, 1440)), (16 / 9, 2.0))
        with self.assertRaisesRegex(ValueError, "count of one or more"):
            labels.place_labels(StructureCmd(), "obj_pocket", limit=0, color="black")


class StyleTests(unittest.TestCase):
    def test_helix_shape_depends_on_object_size_and_motif(self) -> None:
        for size in (599, 600):
            cmd = StructureCmd()
            info = styling.inspect_object(cmd, "obj")
            info["chains"][0]["residue_count"] = size - info["chains"][1]["residue_count"]
            with mock.patch.object(styling, "inspect_object", return_value=info):
                styling.present(cmd, "obj")
            self.assertEqual(("cartoon_cylindrical_helices", 2, "obj") in calls(cmd, "set"), size >= 600)
            styling.style_object(cmd, "pocket", "obj")
            self.assertIn(("cartoon_cylindrical_helices", "obj"), calls(cmd, "unset"))

    def test_restyle_preserves_the_current_view_even_on_error(self) -> None:
        cmd = StructureCmd()
        styling.style_object(cmd, "complex", "obj", keep_view=True)
        with self.assertRaises(ValueError):
            styling.style_object(cmd, "align", "obj", keep_view=True)
        self.assertEqual(calls(cmd, "set_view"), [(tuple(VIEW),), (tuple(VIEW),)])

    def test_loading_shows_the_atlas_look(self) -> None:
        cmd = StructureCmd()
        self.assertEqual(styling.present(cmd, "obj"), {"style": "complex", "object": "obj", "chains": 2, "ligands": 1})
        self.assertEqual(calls(cmd, "show"), [("cartoon", POLYMER), ("sticks", NON_NATURAL), ("sticks", LIGAND), ("spheres", "(obj) and metals")])
        self.assertEqual(calls(cmd, "set"), [("stick_radius", 0.14, LIGAND)])
        colors = calls(cmd, "color")
        self.assertEqual(colors[0], ("atlas_chain_1", f"{POLYMER} and chain A"))
        self.assertIn(("atlas_chain_2", f"{POLYMER} and chain B"), colors)
        self.assertIn(("atlas_non_natural", f"({NON_NATURAL}) and elem C"), colors)
        self.assertIn(("atlas_ligand", f"({LIGAND}) and elem C"), colors)
        self.assertIn(("atlas_pocket", "(obj) and metals"), colors)
        self.assertEqual((calls(cmd, "hide")[0], calls(cmd, "hide")[-1], calls(cmd, "orient"), calls(cmd, "zoom")),
                         (("everything", "obj"), ("everything", "(obj) and hydro and (elem C extend 1)"), [("obj",)], [("obj", 4)]))

    def test_nucleic_chains_have_an_independent_cycle(self) -> None:
        cmd = StructureCmd()
        cmd.get_fastastr = lambda _: ">obj_A\nACG\n>obj_B\nACG\n>obj_C\nUGC\n>obj_D\nACG"
        info = {"chains": [{"chain": chain, "kind": "nucleic"} for chain in "AC"]}
        styling._color_chains(cmd, "obj", "atlas", info)
        self.assertEqual([color for color, _ in calls(cmd, "color")],
                         ["atlas_nucleic_1", "atlas_chain_1", "atlas_nucleic_2", "0xB7D2E1"])

    def test_sides_follow_the_request_then_the_chain_lengths(self) -> None:
        info = styling.inspect_object(StructureCmd(), "obj")
        self.assertEqual((styling._sides(info, "A", "B"), styling._sides(info, None, None)), (("A", "B"), ("A", "B")))
        self.assertEqual((styling._sides(info, "B", None), styling._sides(info, None, "A")), (("B", "A"), ("B", "A")))
        with self.assertRaisesRegex(ValueError, "share a chain"):
            styling._sides(info, "A", "A+B")
        chains = [{"chain": "A", "residue_count": 100}, {"chain": "B", "residue_count": 20}, {"chain": "C", "residue_count": 300}]
        three = {"object": "obj", "chains": chains}
        self.assertEqual((styling._sides(three, None, None), styling._sides(three, "C", None)), (("A+C", "B"), ("C", "A+B")))
        with self.assertRaisesRegex(ValueError, "No chain left in 'obj'"):
            styling._sides({**three, "chains": chains[:2]}, "A+B", None)

    def test_pocket_builds_its_selections_and_faces_the_ligand(self) -> None:
        cmd = StructureCmd()
        result = styling.style_object(cmd, "pocket", "obj")
        self.assertEqual(result["selections"], {"ligand": "obj_lig", "pocket": "obj_pocket"})
        self.assertEqual((result["cutaway"], result["polar_contacts"], result["series"], result["palette"]), (False, 0, "atlas", "atlas"))
        self.assertEqual(calls(cmd, "select")[:2], [("obj_lig", LIGAND), ("obj_pocket", f"byres ({POLYMER} within 4.50 of obj_lig)")])
        settings = calls(cmd, "set")
        for setting in (("cartoon_transparency", 0.54, POLYMER), ("cartoon_color", "atlas_receptor", POLYMER),
                        ("stick_radius", 0.14, "obj_lig"), ("stick_radius", 0.095, "obj_pocket")):
            self.assertIn(setting, settings)
        self.assertEqual(calls(cmd, "zoom")[-1], ("obj_lig or obj_pocket", 5.6))
        self.assertEqual(calls(cmd, "set_view")[-1][0][11], VIEW[11])

    def test_a_cavity_replaces_the_cartoon_by_a_cut_open_surface_object(self) -> None:
        cmd = StructureCmd()
        result = styling.style_object(cmd, "pocket", "obj", cavity=True, surface=0.5)
        self.assertEqual((result["cutaway"], result["selections"]["surface"]), (True, "obj_receptor_surface"))
        self.assertEqual(calls(cmd, "create"), [("obj_receptor_surface", POLYMER)])
        self.assertEqual(calls(cmd, "show")[:1], [("surface", "obj_receptor_surface")])
        self.assertNotIn(("cartoon", POLYMER), calls(cmd, "show"))
        self.assertIn(("transparency", 0.5, "obj_receptor_surface"), calls(cmd, "set"))
        nearest = max(framing.camera_point(VIEW, list(entry.coord))[2] for entry in cmd.atoms["obj_lig"])
        self.assertEqual(calls(cmd, "set_view")[-1][0][15], -VIEW[11] - (nearest + 0.5))

    def test_an_interface_puts_the_binder_in_front_of_a_separate_receptor_surface(self) -> None:
        cmd = StructureCmd()
        with mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=LabelTests.cgo())}):
            result = styling.style_object(cmd, "interface", "obj", receptor="A", binder="B", hotspot=True, labels=True, side_chains=True)
        self.assertEqual((result["selections"]["surface"], result["selections"]["binder_interface"], result["labels"]["leaders"]),
                         ("obj_receptor_surface", "obj_binder_interface", None))
        self.assertFalse(calls(cmd, "load_cgo"))
        self.assertEqual(calls(cmd, "select")[1], ("obj_receptor", f"{POLYMER} and chain A"))
        self.assertEqual((calls(cmd, "create"), calls(cmd, "show")[:3]),
                         ([("obj_receptor_surface", "obj_receptor")],
                          [("surface", "obj_receptor_surface"), ("cartoon", "obj_binder"), ("sticks", "obj_binder_interface and not (name C+N+O)")]))
        self.assertIn(("atlas_hotspot", "obj_receptor_surface within 4.0 of obj_binder"), calls(cmd, "color"))
        plain = StructureCmd()
        with mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=LabelTests.cgo())}):
            styling.style_object(plain, "interface", "obj", receptor="A", binder="B")
        self.assertNotIn("sticks", [args[0] for args in calls(plain, "show")])
        empty = StructureCmd(counts={f"{POLYMER} and chain D": 0})
        with self.assertRaisesRegex(ValueError, "needs a receptor chain and a binder chain or ligand"):
            styling.style_object(empty, "interface", "obj", receptor="C", binder="D")

    def test_the_default_receptor_is_the_chains_that_touch_the_binder(self) -> None:
        cmd = StructureCmd()
        seen: list[str] = []
        cmd.count_atoms = lambda selection: seen.append(selection) or (0 if "within" in selection else 1)
        styling.style_object(cmd, "interface", "obj", binder="A")
        self.assertEqual(calls(cmd, "select")[1], ("obj_receptor", f"{POLYMER} and chain B"))
        self.assertIn(f"({POLYMER} and chain B) within 6.50 of (obj_binder)", seen)

    def test_studio_changes_the_look_only_and_a_restyled_object_drops_its_helpers(self) -> None:
        cmd = StructureCmd()
        cmd.types.update(obj_hbonds="object:molecule", obj_labels_leaders="object:cgo", obj_receptor_surface="object:molecule")
        look = styling.style_object(cmd, "studio", series="journal")
        self.assertEqual((look["series"], look["palette"], look["context_transparency"]), ("journal", "npg", 0.35))
        self.assertEqual((calls(cmd, "show"), calls(cmd, "delete"), calls(cmd, "create")), ([], [], []))
        styling.style_object(cmd, "complex", "obj")
        self.assertEqual(sorted(calls(cmd, "delete")), sorted((name,) for name in (
            "obj_lig", "obj_pocket", "obj_receptor", "obj_binder", "obj_interface", "obj_binder_interface", "obj_receptor_surface",
            "obj_labels_leaders", "obj_hbonds")))
        self.assertEqual(styling.inspect_object(cmd, "obj")["bfactor_range"], [20.0, 20.0])

    def test_a_blank_chain_id_is_selected_by_excluding_the_named_chains(self) -> None:
        blank = StructureCmd()
        for entry in blank.atoms["obj"]:
            if entry.chain == "B":
                entry.chain = ""
        with mock.patch.dict("sys.modules", {"pymol": SimpleNamespace(cgo=LabelTests.cgo())}):
            blank.returns["get_fastastr"] = lambda cmd, selection: ">obj_\nGGGGGGGGGG\n>obj_A\nMA" if selection == POLYMER else ""
            styling.style_object(blank, "interface", "obj", receptor="_", binder="A")
        self.assertEqual(calls(blank, "select")[:2], [("obj_binder", f"{POLYMER} and chain A"), ("obj_receptor", f"{POLYMER} and not chain A")])
        colored = StructureCmd()
        colored.returns["get_fastastr"] = lambda cmd, selection: ">obj_\nMA\n>obj_B\nGGGGGGGGGG" if selection == POLYMER else ""
        styling.present(colored, "obj")
        self.assertEqual(calls(colored, "color")[0], ("atlas_chain_1", f"{POLYMER} and not chain B"))
        self.assertEqual(styling._chain_scope(POLYMER, "_", ""), POLYMER)

    def test_confidence_bands_and_surface_colorings(self) -> None:
        cmd = StructureCmd()
        cmd.returns["get_model"] = lambda cmd, selection="": SimpleNamespace(atom=[atom(b=30.0), atom(b=95.0, index=2)], bond=[])
        self.assertEqual(styling.style_object(cmd, "confidence", "obj")["thresholds"], [50.0, 70.0, 90.0])
        self.assertEqual(calls(cmd, "color")[:4], [("confidence_0", POLYMER), ("confidence_50", f"{POLYMER} and b > 50.0"),
                                                   ("confidence_70", f"{POLYMER} and b > 70.0"), ("confidence_90", f"{POLYMER} and b > 90.0")])
        self.assertEqual(styling.style_object(cmd, "confidence", "obj", scale="0-1")["thresholds"], [0.5, 0.7, 0.9])
        self.assertEqual(styling.style_object(cmd, "surface", "obj", color_by="yrb")["color_by"], "yrb")
        self.assertIn(("element_o", f"{POLYMER} and ((resn ASP and name OD1+OD2) or (resn GLU and name OE1+OE2))"), calls(cmd, "color"))

    def test_requests_that_cannot_be_met_name_what_is_missing(self) -> None:
        cmd = StructureCmd()
        for style, message in (("plddt", "Unknown style 'plddt'.*confidence"), ("align", "requires a mobile object and --target")):
            with self.assertRaisesRegex(ValueError, message):
                styling.style_object(cmd, style, "obj")
        with self.assertRaisesRegex(ValueError, "Unknown surface coloring 'rainbow'"):
            styling.style_object(cmd, "surface", "obj", color_by="rainbow")
        with self.assertRaisesRegex(ValueError, "requires an object name"):
            styling.style_object(cmd, "pocket")
        with self.assertRaisesRegex(ValueError, "is not loaded"):
            styling.style_object(cmd, "complex", "ghost")
        with self.assertRaisesRegex(ValueError, "matched 0 atoms"):
            missing = StructureCmd()
            del missing.atoms["obj_lig"]
            missing.counts["obj_lig"] = 0
            styling.style_object(missing, "pocket", "obj", ligand="NOPE")


if __name__ == "__main__":
    unittest.main()
