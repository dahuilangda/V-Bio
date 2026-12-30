from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pymol_support import FakeCmd, atom
from pymol_ops import rendering
from pymol_ops.rendering import camera_action, movie, render, scene, _frame_angles


class RenderCmd(FakeCmd):
    def __init__(self, writes: bool = True) -> None:
        super().__init__(counts={"enabled and rep labels": 0}, atoms={"all": [atom()], "lig": [atom()]})
        self.writes = writes
        self.written: list[tuple] = []

    def get(self, name, selection=""):
        return f"{name}-before"

    def get_view(self):
        return [0.5] * 18

    def set_view(self, view):
        self.calls.append(("set_view", (tuple(view),), {}))

    def get_setting_int(self, name):
        return 1

    def png(self, path, **kwargs):
        self.written.append((path, kwargs))
        self.calls.append(("png", (path,), kwargs))
        if self.writes:
            Path(path).write_bytes(b"png" * 10)
        return 1


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def ordered(self, cmd: RenderCmd) -> list[str]:
        return [f"{name}:{args[0]}" for name, args, _ in cmd.calls if name in ("set", "png", "set_view", "frame", "turn")]

    def test_a_draft_renders_small_and_restores_the_session(self) -> None:
        cmd = RenderCmd()
        result = render(cmd, str(self.work / "nested" / "draft.png"), draft=True)
        self.assertEqual((result["width"], result["height"], result["dpi"], result["draft"], result["bytes"]), (960, 720, 150, True, 30))
        self.assertEqual(cmd.written[0][1], {"width": 960, "height": 720, "dpi": 150, "ray": 1, "quiet": 1})
        order = self.ordered(cmd)
        self.assertLess(order.index("set:max_threads"), order.index(f"png:{self.work / 'nested' / 'draft.png'}"))
        self.assertEqual(order[order.index("set:max_threads") + 1], "set:antialias")
        self.assertIn(("set", ("max_threads", "max_threads-before"), {}), cmd.calls)
        self.assertIn(("set", ("antialias", "antialias-before"), {}), cmd.calls)
        self.assertIn(("set_view", ((0.5,) * 18,), {}), cmd.calls)

    def test_modes_views_and_states_apply_to_one_render_only(self) -> None:
        cmd = RenderCmd()
        result = render(cmd, str(self.work / "turn.png"), width=120, height=90, mode="mono", shadows=False, transparent=True, views=3, state=2)
        self.assertEqual((result["views"], [Path(path).name for path in result["pngs"]]), (3, ["turn_01.png", "turn_02.png", "turn_03.png"]))
        applied = {(args[0], args[1]) for name, args, _ in cmd.calls if name == "set"}
        self.assertIn(("ray_trace_mode", 2), applied)
        self.assertIn(("ray_shadow", 0), applied)
        self.assertIn(("ray_opaque_background", 0), applied)
        self.assertIn(("ray_trace_mode", "ray_trace_mode-before"), applied)
        self.assertEqual(cmd.named("turn"), [("y", 120.0), ("y", 120.0)])
        self.assertEqual(cmd.named("frame"), [(2,), (1,)])

    def test_render_failure_restores_the_state_and_view(self) -> None:
        cmd = RenderCmd()
        cmd.png = mock.Mock(side_effect=RuntimeError("cannot write image"))
        with self.assertRaisesRegex(RuntimeError, "cannot write image"):
            render(cmd, str(self.work / "bad.png"), state=2)
        self.assertEqual(cmd.named("frame"), [(2,), (1,)])
        self.assertEqual(cmd.named("set_view"), [((0.5,) * 18,)])

    def test_final_layouts_and_invalid_requests(self) -> None:
        result = render(RenderCmd(), str(self.work / "fig.png"), layout="single")
        self.assertEqual((result["width"], result["height"], result["dpi"]), (1051, 840, 300))
        for kwargs, message in (({"layout": "poster"}, "Unknown layout 'poster'"), ({"mode": "poster"}, "Unknown render mode 'poster'"),
                                ({"views": 0}, "--views takes a count")):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                render(RenderCmd(), str(self.work / "x.png"), **kwargs)
        with self.assertRaisesRegex(RuntimeError, "did not write image file"):
            render(RenderCmd(writes=False), str(self.work / "x.png"))

    def test_movies_render_turntable_frames_and_restore_the_view(self) -> None:
        cmd = RenderCmd()
        result = movie(cmd, motion="spin", frames=3, degrees=90, out_dir=str(self.work / "frames"), width=96, height=72, fps=24)
        self.assertEqual((result["frames"], result["video"], result["fps"]), (3, None, 24))
        self.assertEqual([Path(path).name for path in sorted((self.work / "frames").iterdir())], ["frame_0001.png", "frame_0002.png", "frame_0003.png"])
        self.assertEqual([args for args in cmd.named("turn")], [("y", 0.0), ("y", 30.0), ("y", 60.0)])
        self.assertIn(("set_view", ((0.5,) * 18,), {}), cmd.calls)
        self.assertEqual(cmd.calls[-1], ("set", ("max_threads", "max_threads-before"), {}))
        self.assertIn(" -framerate 24 -i", result["encode_command"])
        self.assertEqual([round(angle) for angle in _frame_angles("rock", 4, 90)], [0, 45, 0, -45])

    def test_encoding_needs_ffmpeg_and_reports_its_failure(self) -> None:
        frames = {"frames": 2, "out_dir": str(self.work / "frames"), "width": 32, "height": 24, "encode": str(self.work / "turn.mp4")}
        missing = mock.patch.object(rendering.shutil, "which", return_value=None)
        with missing, self.assertRaisesRegex(ValueError, "ffmpeg is not on PATH.*Encode them with: ffmpeg -y -framerate"):
            movie(RenderCmd(), **frames)
        with mock.patch.object(rendering.shutil, "which", return_value="/usr/bin/ffmpeg"), \
                mock.patch.object(rendering.subprocess, "run", return_value=mock.Mock(returncode=1, stderr="boom")) as run:
            with self.assertRaisesRegex(ValueError, "ffmpeg failed with code 1: boom"):
                movie(RenderCmd(), **frames)
            self.assertEqual(run.call_args.args[0][-1], str(self.work / "turn.mp4"))
        with mock.patch.object(rendering.shutil, "which", return_value="/usr/bin/ffmpeg"), \
                mock.patch.object(rendering.subprocess, "run", return_value=mock.Mock(returncode=0)):
            self.assertEqual(movie(RenderCmd(), **frames)["video"], str(self.work / "turn.mp4"))
        with self.assertRaisesRegex(ValueError, "Unknown movie motion"):
            movie(RenderCmd(), motion="spin and jump")


class CameraAndSceneTests(unittest.TestCase):
    def cmd(self) -> FakeCmd:
        return FakeCmd(atoms={"lig": [atom()]}, counts={"ghost": 0},
                       returns={"get_view": lambda cmd: [0.25] * 18})

    def test_camera_actions(self) -> None:
        cmd = self.cmd()
        self.assertEqual(camera_action(cmd, "get")["view"], [0.25] * 18)
        camera_action(cmd, "set", view=[1.0] * 18)
        camera_action(cmd, "zoom", selection="lig", buffer=2.0)
        camera_action(cmd, "center", selection="lig")
        camera_action(cmd, "turn", axis="Y", angle=30)
        camera_action(cmd, "move", axis="x", distance=2)
        camera_action(cmd, "clip", mode="near", distance=5)
        camera_action(cmd, "reset")
        self.assertEqual([(name, args) for name, args, _ in cmd.calls if name not in ("get_view", "count_atoms")],
                         [("set_view", ([1.0] * 18,)), ("zoom", ("lig", 2.0)), ("center", ("lig",)), ("turn", ("y", 30.0)),
                          ("move", ("x", 2.0)), ("clip", ("near", 5.0)), ("set_view", (list(rendering.IDENTITY_VIEW),)),
                          ("origin", ()), ("zoom", ("all", 5.0))])

    def test_camera_refuses_bad_input_before_pymol(self) -> None:
        cases = [({"action": "set", "view": [1.0]}, "camera set requires 18 floats"),
                 ({"action": "zoom", "selection": "ghost"}, "matched 0 atoms"),
                 ({"action": "turn", "axis": "q", "angle": 1}, "Axis must be x, y, or z"),
                 ({"action": "clip", "mode": "top", "distance": 1}, "Clip mode must be"),
                 ({"action": "fly"}, "Unknown camera action")]
        for kwargs, message in cases:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                camera_action(self.cmd(), **kwargs)

    def test_scenes_are_stored_recalled_listed_and_cleared(self) -> None:
        cmd = FakeCmd(returns={"get_scene_list": lambda cmd: ["wide", "pocket"]})
        self.assertEqual(scene(cmd, "list"), {"scenes": ["wide", "pocket"]})
        self.assertEqual(scene(cmd, "store", "wide", message="overview"), {"action": "store", "scene": "wide", "scenes": ["wide", "pocket"]})
        self.assertEqual((cmd.named("scene"), cmd.kwargs("scene")), ([("wide", "store")], [{"message": "overview"}]))
        self.assertEqual(scene(cmd, "rename", "wide", new_name="all")["scene"], "all")
        self.assertEqual((cmd.named("scene")[-1], cmd.kwargs("scene")[-1]), (("wide", "rename"), {"new_key": "all"}))
        self.assertEqual(scene(cmd, "clear", "pocket")["scenes"], ["wide", "pocket"])
        with self.assertRaisesRegex(ValueError, "takes a scene name"):
            scene(cmd, "recall")
        with self.assertRaisesRegex(ValueError, "takes the old name"):
            scene(cmd, "rename", "wide")
        with self.assertRaisesRegex(ValueError, "Unknown scene action"):
            scene(cmd, "play", "wide")


if __name__ == "__main__":
    unittest.main()
