import json
import math
import os
import tempfile
import unittest
from pathlib import Path

from cavi_mcp_core.contracts import OperationRejected
from pydantic import ValidationError
from test_support import (
    animated,
    engine,
    fake_godot,
    motion_report,
    scene_report,
    skinned_cube,
    textured_cubes,
)

from godot_mcp import config, inspection, motion

REQUEST = {
    "animation": "walk",
    "normalized_times": [0, 1],
    "player": None,
    "bones": None,
}
ON_PLAYER = {**REQUEST, "player": "/p"}
REAL_GODOT = unittest.skipUnless(
    config.locate(config.GODOT) or os.environ.get("CI"), "Godot is not installed"
)


def changed(report, path, value):
    """A deep copy of ``report`` with the value at ``path`` replaced."""
    copy = json.loads(json.dumps(report))
    holder = copy
    for key in path[:-1]:
        holder = holder[key]
    holder[path[-1]] = value
    return copy


class MotionRequestTests(unittest.TestCase):
    def test_times_are_bounded_finite_and_strict(self):
        motion.Motion(animation="walk", normalized_times=[0, 0.5, 1])
        for value in ([], [0], [0, 0], [1, 0], [-0.1, 1], [0, math.nan], [0, True]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                motion.Motion(animation="walk", normalized_times=value)
        with self.assertRaises(ValidationError):
            motion.Motion(
                animation="walk", normalized_times=[i / 10 for i in range(10)]
            )

    def test_bone_filter_is_bounded(self):
        motion.Motion(animation="walk", normalized_times=[0, 1], bones=["Hips"])
        for bones in ([], [""], ["b"] * 257):
            with self.subTest(count=len(bones)), self.assertRaises(ValidationError):
                motion.Motion(animation="walk", normalized_times=[0, 1], bones=bones)


class MotionReportTests(unittest.TestCase):
    def test_report_rejects_bad_time_shape_and_identity(self):
        moving = changed(
            motion_report(),
            ["qa", "max_linear_speed"],
            {"value": 1.0, "path": "/n", "bone": None},
        )
        moving["qa"]["root_motion"] = [
            {"path": "/n", "bone": None, "displacement": [1, 0, 0]}
        ]
        motion.validate_report(moving, REQUEST)
        motion.validate_report(motion_report(), ON_PLAYER)
        sample = moving["samples"][0]
        for path, value in (
            (["qa", "frames"], 1),
            (["qa", "seconds_per_frame"], 0.5),
            (["qa", "max_linear_speed", "path"], "/x"),
            (["qa", "max_linear_speed", "path"], None),
            (["qa", "root_motion", 0, "displacement"], []),
            (["qa", "root_motion", 0, "path"], "/x"),
            (["qa", "extent_frames"], 32),
            (["qa", "max_extent_change"], -1),
            (["nodes"], []),
            (["samples"], [sample]),
            (["duration"], math.nan),
            (["samples", 1, "normalized_time"], True),
            (["samples", 0, "nodes", 0, "local_transform"], "bad"),
            (["totals", "nodes"], 2),
            (["truncated", "nodes"], True),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                motion.validate_report(changed(moving, path, value), REQUEST)
        with self.assertRaises(ValueError):
            motion.validate_report(motion_report(), {**REQUEST, "player": "/other"})
        with self.assertRaises(ValueError):
            motion.validate_report(motion_report(), {**REQUEST, "animation": "run"})

    def test_fractional_sample_identity_remains_exact(self):
        request = {**REQUEST, "normalized_times": [1 / 3, 1]}
        report = motion_report(times=(1 / 3, 1))
        motion.validate_report(report, request)
        report["samples"][0]["normalized_time"] = 0.333333333333333
        with self.assertRaises(ValueError):
            motion.validate_report(report, request)

    def test_bones_beyond_the_listed_limit_are_counted(self):
        motion.validate_report(motion_report(bones=3), REQUEST)
        large = motion_report(bones=300)
        motion.validate_report(large, REQUEST)
        self.assertEqual(len(large["bones"]), 256)
        far = {"value": 2.0, "path": "/s", "bone": "b299"}
        motion.validate_report(
            changed(large, ["qa", "max_angular_speed"], far), REQUEST
        )
        for path, value in (
            (["truncated", "bones"], False),
            (["totals", "bones"], 256),
            (["bones", 1, "parent"], 1),
            (["bones", 1, "index"], 0),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                motion.validate_report(changed(large, path, value), REQUEST)
        with self.assertRaises(ValueError):
            motion.validate_report(motion_report(bones=3, listed=2), REQUEST)
        unknown = changed(motion_report(bones=3), ["qa", "max_angular_speed"], far)
        with self.assertRaises(ValueError):
            motion.validate_report(unknown, REQUEST)

    def test_bone_filter_limits_the_listed_bones(self):
        chosen = motion_report(bones=300, listed=2)
        chosen["truncated"]["bones"] = False
        motion.validate_report(chosen, {**REQUEST, "bones": ["b0", "b1"]})
        with self.assertRaises(ValueError):
            motion.validate_report(chosen, {**REQUEST, "bones": ["b0"]})

    def test_mesh_samples_and_blend_seam_are_checked(self):
        report = motion_report()
        report["nodes"].append({"path": "/body", "type": "MeshInstance3D"})
        report["totals"]["nodes"] = 2
        report["totals"]["blend_shapes"] = 1
        body = {
            "node": "/body",
            "blend_shapes": [{"name": "smile", "weight": 1.5}],
            "skinned_bounds": {"position": [0, 0, 0], "size": [1, 1, 1]},
        }
        for sample in report["samples"]:
            sample["nodes"].append(sample["nodes"][0])
            sample["meshes"] = [body]
        report["qa"].update(
            max_extent_change=0.25, extent_frames=31, blend_shape_seam=0.5
        )
        motion.validate_report(report, REQUEST)
        for path, value in (
            (["samples", 0, "meshes", 0, "node"], "/missing"),
            (["samples", 0, "meshes", 0, "skinned_bounds", "position"], [0, 0]),
            (["samples", 1, "meshes"], []),
            (["qa", "extent_frames"], 0),
            (["totals", "blend_shapes"], 0),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                motion.validate_report(changed(report, path, value), REQUEST)


class MotionRunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "asset.glb").write_bytes(animated([("walk", 1.0), ("pose", 0.0)]))
        (self.root / "static.glb").write_bytes(textured_cubes())

    def inspect(self, source, directory, request, change=None):
        reports = {"inspect": scene_report(), "motion": motion_report()}
        with engine(self.root), fake_godot(reports, change):
            return inspection.inspect(
                self.root, source, directory, motion_request=request
            )

    def test_missing_or_empty_clip_is_rejected_before_output(self):
        for directory, source, animation in (
            ("static", "static.glb", "walk"),
            ("unknown", "asset.glb", "run"),
            ("empty", "asset.glb", "pose"),
        ):
            request = {"animation": animation, "normalized_times": [0, 1]}
            with self.subTest(directory=directory), self.assertRaises(ValueError):
                self.inspect(source, directory, request)
            self.assertFalse((self.root / directory).exists())

    def test_request_reaches_godot_and_the_receipt(self):
        seen = []
        receipt, reports = self.inspect(
            "asset.glb",
            "out",
            {"animation": "walk", "normalized_times": [0, 1]},
            lambda project: (
                (project / "config.json").exists()
                and seen.append(json.loads((project / "config.json").read_text()))
            ),
        )
        self.assertEqual(seen[-1], REQUEST)
        self.assertEqual(receipt["motion"], REQUEST)
        self.assertEqual(set(receipt["reports"]), {"report.json", "motion.json"})
        summary = inspection.result(receipt, reports, "out")
        self.assertEqual(summary["motion"]["sampled_seconds"], [0, 1])
        self.assertNotIn("samples", summary["motion"])

    def test_source_drift_during_engine_call_cannot_publish_receipt(self):
        asset = self.root / "asset.glb"
        with self.assertRaisesRegex(OperationRejected, "Engine inputs changed"):
            self.inspect(
                "asset.glb",
                "out",
                {"animation": "walk", "normalized_times": [0, 1]},
                lambda project: asset.write_bytes(asset.read_bytes() + b" "),
            )
        self.assertFalse((self.root / "out/receipt.json").exists())


@REAL_GODOT
class MotionEngineTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def motion(self, asset, request):
        (self.root / "rig.glb").write_bytes(asset)
        _, reports = inspection.inspect(
            self.root,
            "rig.glb",
            "out",
            motion_request={"animation": "Lift", "normalized_times": [0, 1], **request},
        )
        return reports["motion.json"]

    def body(self, report):
        return [
            next(m for m in sample["meshes"] if m["node"].endswith("/Body"))
            for sample in report["samples"]
        ]

    def test_lift_samples_skinned_bounds(self):
        report = self.motion(skinned_cube(lift=2.0), {})
        bounds = [mesh["skinned_bounds"] for mesh in self.body(report)]
        self.assertAlmostEqual(
            bounds[1]["position"][1] - bounds[0]["position"][1], 2.0, places=4
        )
        self.assertAlmostEqual(report["qa"]["max_extent_change"], 0.0, places=4)
        self.assertEqual(report["qa"]["extent_frames"], 31)
        self.assertEqual(report["qa"]["blend_shape_seam"], 0)

    def test_morph_changes_skinned_bounds(self):
        report = self.motion(skinned_cube(lift=0, morph=True), {})
        for mesh, expected, weight in zip(
            self.body(report), ([2, 1, 1], [1, 2, 1]), (0, 1), strict=True
        ):
            for actual, value in zip(
                mesh["skinned_bounds"]["size"], expected, strict=True
            ):
                self.assertAlmostEqual(actual, value, places=4)
            self.assertAlmostEqual(mesh["blend_shapes"][0]["weight"], weight, places=4)
        self.assertAlmostEqual(report["qa"]["max_extent_change"], 2**0.5, places=4)
        self.assertAlmostEqual(report["qa"]["blend_shape_seam"], 1, places=4)

    def test_large_rigs_list_256_bones_and_filter_by_name(self):
        report = self.motion(skinned_cube(lift=2.0, bones=300), {})
        self.assertEqual(report["totals"]["bones"], 300)
        self.assertTrue(report["truncated"]["bones"])
        self.assertEqual(len(report["bones"]), 256)
        (self.root / "out").rename(self.root / "first")
        chosen = self.motion(
            skinned_cube(lift=2.0, bones=300), {"bones": ["Bone", "Bone299"]}
        )
        self.assertEqual([b["name"] for b in chosen["bones"]], ["Bone", "Bone299"])
        self.assertFalse(chosen["truncated"]["bones"])
        self.assertAlmostEqual(chosen["qa"]["max_linear_speed"]["value"], 2.0, places=4)

    def test_dense_meshes_measure_bounds_on_a_subset_of_frames(self):
        report = self.motion(skinned_cube(lift=2.0, duration=10.0, copies=3750), {})
        self.assertEqual(report["qa"]["frames"], 301)
        self.assertEqual(report["qa"]["extent_frames"], 76)

    def test_unknown_bone_names_are_godot_errors(self):
        with self.assertRaisesRegex(OperationRejected, "Bone not found: Nope"):
            self.motion(skinned_cube(lift=2.0), {"bones": ["Nope"]})
