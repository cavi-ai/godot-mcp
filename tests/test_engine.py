"""Inspection and the review scene run in the installed Godot; CI requires one."""

import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_support import ktx2, skinned_cube, textured_cubes, webp

from godot_mcp import config, inspection, review

READY = "godot-review-ready "
FRAME = "godot-review-frame "


@unittest.skipUnless(
    config.locate(config.GODOT) or os.environ.get("CI"), "Godot is not installed"
)
class EngineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "asset.glb").write_bytes(textured_cubes(2, slide="Slide"))

    def inspect(self, asset, directory, **request):
        if asset is not None:
            (self.root / f"{directory}.glb").write_bytes(asset)
        source = "asset.glb" if asset is None else f"{directory}.glb"
        return inspection.inspect(self.root, source, directory, **request)

    def test_inspection_reports_the_imported_scene(self):
        receipt, reports = self.inspect(None, "inspected")
        report = reports["report.json"]
        self.assertEqual(report["godot_version"]["major"], 4)
        self.assertEqual(
            [
                (c["name"], c["player"], c["duration"], c["keys"], c["tracks"])
                for c in report["clips"]
            ],
            [("Slide", "/subject/AnimationPlayer", 1.0, 31, 1)],
        )
        self.assertEqual(report["clips"][0]["track_types"]["position"], 1)
        surfaces = {s["node"]: s for s in report["surfaces"]}
        self.assertEqual(set(surfaces), {"/subject/Cube0", "/subject/Cube1"})
        for surface in surfaces.values():
            self.assertEqual(
                (surface["vertices"], surface["triangles"], surface["uv0"]),
                (24, 12, True),
            )
        nodes = {n["path"]: n for n in report["nodes"]}
        self.assertAlmostEqual(
            nodes["/subject/Cube1"]["world_transform"]["origin"][0], 1.4, places=5
        )
        self.assertTrue((self.root / "inspected" / "receipt.json").is_file())
        self.assertFalse((self.root / "inspected" / ".godot.pending").exists())
        summary = inspection.result(receipt, reports, "inspected")
        self.assertTrue(summary["scene"]["godot_version"].startswith("4."))
        self.assertEqual(len(summary["scene"]["meshes"]), 2)

    def test_inspection_reports_the_exact_clip_length_in_metres(self):
        _, reports = self.inspect(skinned_cube(lift=1.0, duration=11 / 24), "rig")
        length = struct.unpack("<f", struct.pack("<f", 11 / 24))[0]
        report = reports["report.json"]
        self.assertEqual([clip["duration"] for clip in report["clips"]], [length])
        self.assertEqual(report["units"], "metres")
        self.assertEqual(report["qa"]["max_bone_influences"], 4)

    def test_inspection_reports_asset_qa_metrics(self):
        _, reports = self.inspect(
            textured_cubes(2, slide="Slide", flawed=True), "flawed"
        )
        qa = reports["report.json"]["qa"]
        self.assertEqual(
            {key: value for key, value in qa.items() if key != "bounds"},
            {
                "triangles": 24,
                "vertices": 48,
                "degenerate_triangles": 2,
                "uv0_outside_unit_surfaces": 2,
                "materials": 1,
                "textures": 1,
                "texture_rgba8_bytes": 20,
                "max_texture_size": 2,
                "npot_textures": 0,
                "max_bone_influences": 0,
                "zero_weight_vertices": 0,
                "unnormalized_weight_vertices": 0,
                "max_blend_shapes": 0,
                "mirrored_meshes": 1,
                "non_uniform_scale_meshes": 1,
                "animation_keys": 31,
            },
        )
        box = qa["bounds"]["position"] + qa["bounds"]["size"]
        for actual, expected in zip(box, [-0.5, -1, -0.5, 2.4, 2, 1], strict=True):
            self.assertAlmostEqual(actual, expected, places=5)

    def test_inspection_checks_and_records_a_budget(self):
        receipt, _ = self.inspect(
            textured_cubes(2, flawed=True),
            "budget",
            budget={
                "profile": "banner",
                "triangles": 24,
                "draw_calls": 1,
                "mirrored_meshes": 0,
                "base_offset": 1.0,
            },
        )
        budget = receipt["budget"]
        self.assertEqual(budget["profile"], "banner")
        checks = {c["rule"]: c for c in budget["checks"]}
        self.assertEqual(
            {rule: (c["limit"], c["within"]) for rule, c in checks.items()},
            {
                "triangles": (24, True),
                "draw_calls": (1, False),
                "max_texture_size": (512, True),
                "mirrored_meshes": (0, False),
                "base_offset": (1.0, False),
            },
        )
        self.assertAlmostEqual(
            checks["base_offset"]["value"], math.hypot(0.7, 1), places=5
        )
        self.assertFalse(budget["within"])

    def test_baseline_shows_what_changed(self):
        self.inspect(textured_cubes(2), "before")
        receipt, _ = self.inspect(
            textured_cubes(2, flawed=True), "after", baseline="before"
        )
        changes = receipt["changes"]
        self.assertEqual(changes["metrics"]["degenerate_triangles"], [0, 2])
        self.assertEqual(changes["metrics"]["mirrored_meshes"], [0, 1])
        for actual, expected in zip(
            changes["bounds_size"][1], [2.4, 2, 1], strict=True
        ):
            self.assertAlmostEqual(actual, expected, places=5)
        self.assertFalse(changes["identical"])

    def test_baseline_detects_translation_without_a_size_change(self):
        self.inspect(textured_cubes(), "before")
        receipt, _ = self.inspect(
            textured_cubes(x_offset=2), "shifted", baseline="before"
        )
        changes = receipt["changes"]
        self.assertFalse(changes["identical"])
        self.assertIsNone(changes["bounds_size"])
        self.assertEqual(
            changes["bounds_position"], [[-0.5, -0.5, -0.5], [1.5, -0.5, -0.5]]
        )

    def test_webp_and_ktx2_textures_import(self):
        for name, image in (
            ("webp", ("image/webp", webp(), "EXT_texture_webp")),
            ("ktx2", ("image/ktx2", ktx2(), "KHR_texture_basisu")),
        ):
            with self.subTest(name=name):
                _, reports = self.inspect(textured_cubes(image=image), name)
                report = reports["report.json"]
                self.assertEqual(report["qa"]["textures"], 1)
                self.assertEqual(
                    report["surfaces"][0]["material"]["textures"]["base_color"][
                        "width"
                    ],
                    2,
                )

    def test_motion_samples_the_only_player(self):
        _, reports = self.inspect(
            None,
            "motion",
            motion_request={"animation": "Slide", "normalized_times": [0, 0.5, 1]},
        )
        report = reports["motion.json"]
        self.assertEqual(
            (report["duration"], report["player"]), (1.0, "/subject/AnimationPlayer")
        )
        index = [n["path"] for n in report["nodes"]].index("/subject/Cube0")
        self.assertEqual(
            [
                round(s["nodes"][index]["local_transform"]["origin"][0], 5)
                for s in report["samples"]
            ],
            [0.0, 0.5, 1.0],
        )

    def test_motion_reports_speed_loop_seam_and_root_motion(self):
        _, reports = self.inspect(
            None,
            "slide",
            motion_request={"animation": "Slide", "normalized_times": [0, 1]},
        )
        slide = reports["motion.json"]["qa"]
        self.assertEqual((slide["frame_rate"], slide["frames"]), (30, 31))
        self.assertAlmostEqual(slide["loop_seam"]["position"], 1.0, places=5)
        self.assertEqual(slide["loop_seam"]["rotation"], 0.0)
        speed = slide["max_linear_speed"]
        self.assertAlmostEqual(speed["value"], 1.0, places=4)
        self.assertEqual((speed["path"], speed["bone"]), ("/subject/Cube0", None))
        self.assertEqual(
            slide["max_angular_speed"], {"value": 0.0, "path": None, "bone": None}
        )
        moved = {
            (m["path"], m["bone"]): m["displacement"] for m in slide["root_motion"]
        }
        self.assertEqual(
            set(moved), {("/subject/Cube0", None), ("/subject/Cube1", None)}
        )
        for actual, expected in zip(
            moved[("/subject/Cube0", None)], [1, 0, 0], strict=True
        ):
            self.assertAlmostEqual(actual, expected, places=5)
        _, reports = self.inspect(
            skinned_cube(lift=2.0),
            "lift",
            motion_request={"animation": "Lift", "normalized_times": [0, 1]},
        )
        lift = reports["motion.json"]["qa"]
        self.assertAlmostEqual(lift["max_linear_speed"]["value"], 2.0, places=4)
        self.assertEqual(lift["max_linear_speed"]["bone"], "Bone")
        bone = [m for m in lift["root_motion"] if m["bone"] == "Bone"]
        self.assertEqual(len(bone), 1)
        for actual, expected in zip(bone[0]["displacement"], [0, 2, 0], strict=True):
            self.assertAlmostEqual(actual, expected, places=5)

    def review_scene(
        self, source, views=("three-quarter",), pose=None, lighting="studio"
    ):
        """The metadata the review scene prints when run headless on ``source``."""
        project = Path(tempfile.mkdtemp(dir=self.root))
        for name in review.RUNTIME_FILES:
            shutil.copyfile(review.RUNTIME / name, project / name)
        (project / "subject.glb").write_bytes(source)
        receipt = {
            "views": list(views),
            "pose": pose,
            "framing": None,
            "lighting": lighting,
        }
        (project / review.SELECTION_FILE).write_text(
            json.dumps(review.scene_selection(receipt))
        )
        godot = str(config.tools((config.GODOT,))[config.GODOT])
        run = subprocess.run(
            [godot, "--headless", "--path", str(project), "--quit-after", "30"],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        lines = run.stdout.splitlines()
        ready = [line.removeprefix(READY) for line in lines if line.startswith(READY)]
        frames = [line.removeprefix(FRAME) for line in lines if line.startswith(FRAME)]
        self.assertEqual(len(ready), 1, run.stdout + run.stderr)
        return json.loads(ready[0]), [json.loads(frame) for frame in frames]

    def test_review_camera_fits_a_small_prop_at_three_quarter(self):
        scene, frames = self.review_scene(textured_cubes(size=0.02))
        radius = math.hypot(*scene["bounds_size"]) / 2
        frame, fit = scene["camera_frame"], scene["camera_fit"]
        half_vertical = math.radians(fit["fov"]) / 2
        width, height = fit["viewport"]
        half_horizontal = math.atan(math.tan(half_vertical) * width / height)
        self.assertAlmostEqual(
            frame["distance"], radius / math.sin(min(half_vertical, half_horizontal))
        )
        offset = [
            p - c
            for p, c in zip(frames[0]["camera_position"], frame["center"], strict=True)
        ]
        self.assertAlmostEqual(math.atan2(offset[0], offset[2]), math.pi / 4, places=5)
        near, far = scene["camera_clip"]
        self.assertLess(near, frame["distance"] - radius)
        self.assertGreater(far, frame["distance"] + radius)

    def test_review_scene_reports_its_renderer_and_scale_bar(self):
        scene, _ = self.review_scene(textured_cubes(size=0.02), ["front"])
        self.assertEqual(scene["renderer"]["method"], "gl_compatibility")
        self.assertEqual(scene["renderer"]["driver"], "opengl3")
        bar = scene["scale_bar"]
        self.assertAlmostEqual(bar["length"], 0.01, places=6)
        self.assertAlmostEqual(math.dist(bar["start"], bar["end"]), 0.01, places=6)
        low = scene["bounds_origin"]
        high = [o + s for o, s in zip(low, scene["bounds_size"], strict=True)]
        for point in (bar["start"], bar["end"]):
            for value, lower, upper in zip(point, low, high, strict=True):
                self.assertLessEqual(lower - 1e-6, value)
                self.assertLessEqual(value, upper + 1e-6)

    def test_lighting_keeps_one_camera_frame(self):
        distances = {}
        for lighting in ("studio", "clay", "sun"):
            scene, _ = self.review_scene(textured_cubes(), lighting=lighting)
            self.assertEqual(scene["lighting"], lighting)
            distances[lighting] = scene["camera_frame"]["distance"]
        self.assertEqual(distances["clay"], distances["studio"])
        self.assertEqual(distances["sun"], distances["studio"])
        clay, _ = self.review_scene(textured_cubes(), lighting="clay")
        self.assertEqual(clay["clay_surfaces"], 1)

    def test_every_frame_has_its_view_and_pose(self):
        pose = {"animation": "Lift", "times": [0.0, 1.0], "player": None}
        scene, frames = self.review_scene(
            skinned_cube(lift=2.0), ["front", "side"], pose
        )
        self.assertEqual(
            [(f["name"], f["view"], f["pose"]["time_seconds"]) for f in frames],
            [
                ("front-1", "front", 0.0),
                ("side-1", "side", 0.0),
                ("front-2", "front", 1.0),
                ("side-2", "side", 1.0),
            ],
        )
        self.assertEqual(frames[0]["camera_position"], frames[2]["camera_position"])
        self.assertNotEqual(frames[0]["camera_position"], frames[1]["camera_position"])
        for actual, expected in zip(
            scene["bounds_origin"] + scene["bounds_size"],
            [-0.5, -0.5, -0.5, 1, 3, 1],
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected, places=4)
        self.assertEqual(scene["clip"]["player"], "/subject/AnimationPlayer")

    def test_rigged_assets_without_a_pose_render_their_rest_pose(self):
        scene, frames = self.review_scene(skinned_cube(lift=2.0))
        self.assertNotIn("pose", frames[0])
        self.assertEqual(scene["bounds_size"], [1, 1, 1])
        self.assertEqual(scene["clay_surfaces"], 1)

    def test_large_rigs_list_256_bones_with_their_total(self):
        pose = {"animation": "Lift", "times": [1.0], "player": None}
        _, frames = self.review_scene(
            skinned_cube(lift=2.0, bones=300), ["front"], pose
        )
        self.assertEqual(frames[0]["pose"]["bone_count"], 300)
        self.assertEqual(len(frames[0]["pose"]["bones"]), 256)
