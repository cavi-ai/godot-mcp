import json
import math
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cavi_mcp_core import files
from cavi_mcp_core.contracts import OperationRejected
from pydantic import ValidationError
from test_support import animated, glb, missing_tools, raw_glb, skinned_cube

from godot_mcp import config, review
from godot_mcp.pose import validate_pose
from godot_mcp.process import CleanupUnverified
from godot_mcp.server import output_status

POSE = {"animation": "Walk", "times": [0.5, 1.25], "player": None}
SCENE = {
    "mesh_nodes": 1,
    "material_surfaces": 1,
    "textured_surfaces": 1,
    "clay_surfaces": 0,
    "bounds_origin": [0, 0, 0],
    "bounds_size": [1, 1, 1],
    "units": "metres",
    "scale_bar": {"length": 1, "start": [0, 0, 1], "end": [1, 0, 1]},
    "renderer": {"method": "gl_compatibility"},
    "godot_version": {"major": 4},
}


def rendered_pose(selection, seconds, bones=1):
    return {
        "player": selection.get("player") or "/subject/AnimationPlayer",
        "animation": selection["animation"],
        "time_seconds": seconds,
        "duration": 2.0,
        "bone_count": bones,
        "bones": [
            {
                "name": f"b{i}",
                "skeleton": "/subject/Skeleton3D",
                "index": i,
                "origin": [0, 0, 0],
                "basis": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            }
            for i in range(min(bones, 256))
        ],
    }


def render(export, frame=None, scene=None):
    """Write what capture.mjs writes for each frame in the bundle's selection."""
    chosen = json.loads((export / review.SELECTION_FILE).read_text())
    yaw = {"front": 0, "three-quarter": 1, "side": 2}
    for index, item in enumerate(chosen["frames"]):
        state = {
            "name": item["name"],
            "view": item["view"],
            "camera_position": [yaw[item["view"]], 1, 3],
        }
        if chosen["pose"]:
            state["pose"] = rendered_pose(chosen["pose"], item["time_seconds"])
        if frame is not None:
            frame(index, state)
        (export / f"{item['name']}.png").write_bytes(b"png")
        (export / f"{item['name']}.json").write_text(json.dumps(state))
    frame_of = chosen["framing"] or {"center": [0, 0, 0], "distance": 3}
    value = {**SCENE, "lighting": chosen["lighting"], "camera_frame": frame_of}
    (export / review.SCENE_FILE).write_text(
        json.dumps(scene(value) if scene else value)
    )


class Fakes:
    """Stand-ins for Godot, Chrome and Node that write what they would."""

    def __init__(self, root, during=None, frame=None, scene=None):
        self.root, self.during, self.frame, self.scene = root, during, frame, scene
        self.labels, self.bundles = [], []
        self.tool = root / "tool"
        self.tool.write_text("tool")

    def run(self, command, timeout, evidence, label, *, stop_on_godot_error=False):
        self.labels.append(label)
        for stream in ("stdout", "stderr"):
            (Path(evidence) / f"{label}.{stream}").write_text("")
        if label == "export":
            (Path(command[-1]).parent / "index.wasm").write_bytes(b"wasm")
        if label == "browser":
            export = Path(command[-1])
            self.bundles.append(export)
            render(export, self.frame, self.scene)
        if self.during is not None:
            self.during(label, command)
        return "4.7.2.stable.official"

    def __enter__(self):
        env = dict.fromkeys(config.REVIEW_TOOLS, str(self.tool))
        self.patches = [
            patch.dict(os.environ, env),
            patch("godot_mcp.process.run", side_effect=self.run),
            patch(
                "godot_mcp.process.run_with_browser",
                side_effect=lambda command, profile, task, evidence: task(1),
            ),
        ]
        for item in self.patches:
            item.start()
        return self

    def __exit__(self, *exc):
        for item in reversed(self.patches):
            item.stop()


class ReviewCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "mesh.glb").write_bytes(glb({}))
        (self.root / "clips.glb").write_bytes(animated([("Walk", 2.0), ("Run", 0.5)]))

    def seal(self, directory="review", source="mesh.glb", **request):
        review.seal(self.root, source, directory, **request)
        return review.verify(self.root, directory)


class RequestTests(ReviewCase):
    def test_outside_paths_and_external_textures_are_rejected(self):
        with self.assertRaises(ValueError):
            self.seal(source="../outside.glb")
        (self.root / "external.glb").write_bytes(glb({"images": [{"uri": "x.png"}]}))
        with self.assertRaisesRegex(ValueError, "embedded"):
            self.seal(source="external.glb")
        self.assertFalse((self.root / "review").exists())

    def test_untextured_drafts_and_rest_poses_are_sealed(self):
        for name, attributes in (
            ("plain", {"POSITION": 0}),
            ("vertex-colour", {"POSITION": 0, "COLOR_0": 0}),
        ):
            source = f"{name}.glb"
            (self.root / source).write_bytes(
                glb(
                    {
                        "images": [],
                        "textures": [],
                        "materials": [{}],
                        "meshes": [
                            {"primitives": [{"attributes": attributes, "material": 0}]}
                        ],
                    }
                )
            )
            self.assertEqual(self.seal(name, source)["state"], "prepared")
        (self.root / "rig.glb").write_bytes(skinned_cube(lift=1.0))
        self.assertIsNone(self.seal("rig", "rig.glb")["pose"])

    def test_malformed_json_chunks_are_rejected_before_output(self):
        valid = {
            "asset": {"version": "2.0"},
            "nodes": [{"mesh": 0}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}
            ],
            "buffers": [{"byteLength": 36}],
            "bufferViews": [{"buffer": 0, "byteLength": 36}],
        }
        (self.root / "valid.glb").write_bytes(raw_glb(json.dumps(valid).encode()))
        self.assertEqual(self.seal("valid", "valid.glb")["state"], "prepared")
        for name, document in (
            ("list", b"[]"),
            ("nan", json.dumps({**valid, "extras": float("nan")}).encode()),
            ("views", json.dumps({**valid, "bufferViews": [1]}).encode()),
            ("buffers", json.dumps({**valid, "buffers": [1]}).encode()),
            ("texture", json.dumps({**valid, "textures": [{"source": 8}]}).encode()),
        ):
            (self.root / f"{name}.glb").write_bytes(raw_glb(document))
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.seal(name, f"{name}.glb")
            self.assertFalse((self.root / name).exists())

    def test_views_lighting_and_framing_are_validated_before_output(self):
        receipt = self.seal(
            views=["front", "side"],
            lighting="clay",
            framing={"center": [1.0, 2.0, 3.0], "distance": 4.0},
        )
        self.assertEqual(
            (receipt["views"], receipt["lighting"], receipt["framing"]),
            (["front", "side"], "clay", {"center": [1.0, 2.0, 3.0], "distance": 4.0}),
        )
        for index, request in enumerate(
            (
                {"views": []},
                {"views": ["front", "front"]},
                {"views": ["top"]},
                {"views": ["front", "side", "three-quarter", "front"]},
                {"lighting": "night"},
                {"framing": {"center": [0, 1], "distance": 1}},
                {"framing": {"center": [0, math.nan, 0], "distance": 1}},
                {"framing": {"center": [0, 0, 0], "distance": 0}},
                {"framing": {"center": [0, 0, 0], "distance": math.inf}},
            )
        ):
            with self.subTest(request=request), self.assertRaises(ValidationError):
                review.seal(self.root, "mesh.glb", f"bad-{index}", **request)
            self.assertFalse((self.root / f"bad-{index}").exists())

    def test_poses_are_validated_against_named_clips_before_output(self):
        self.assertEqual(self.seal(source="clips.glb", pose=POSE)["pose"], POSE)
        framed = self.seal(
            "framed",
            "clips.glb",
            pose={**POSE, "times": [0.5]},
            framing={"center": [0.0, 0.0, 0.0], "distance": 2.0},
        )
        self.assertEqual(framed["framing"]["distance"], 2.0)
        for index, pose in enumerate(
            (
                {},
                {**POSE, "times": []},
                {**POSE, "times": [True]},
                {**POSE, "times": [math.nan]},
                {**POSE, "times": [-1]},
                {**POSE, "times": [1, 1]},
                {**POSE, "times": [i / 10 for i in range(10)]},
                {**POSE, "unexpected": 1},
            )
        ):
            with self.subTest(pose=pose), self.assertRaises(ValidationError):
                review.seal(self.root, "clips.glb", f"bad-{index}", pose=pose)
        for index, pose in enumerate(
            (
                {**POSE, "animation": "Jump"},
                {**POSE, "times": [2.5]},
                {**POSE, "animation": "Run", "times": [1.0]},
            )
        ):
            with self.subTest(pose=pose), self.assertRaises(ValueError):
                review.seal(self.root, "clips.glb", f"late-{index}", pose=pose)
        with self.assertRaisesRegex(ValueError, "at most 9 images"):
            review.seal(
                self.root,
                "clips.glb",
                "many",
                views=["front", "side", "three-quarter"],
                pose={**POSE, "times": [0, 0.5, 1, 1.5]},
            )
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir() if p.is_dir()),
            ["framed", "review"],
        )

    def test_renamed_clips_bound_pose_times_by_the_longest_clip(self):
        (self.root / "renamed.glb").write_bytes(
            animated([("Walk.001", 2.0), ("Idle_loop", 1.0), (None, 0.5)])
        )
        pose = {"animation": "Walk001", "times": [1.5], "player": None}
        self.assertEqual(self.seal("renamed", "renamed.glb", pose=pose)["pose"], pose)
        with self.assertRaises(ValueError):
            review.seal(self.root, "renamed.glb", "late", pose={**pose, "times": [2.5]})
        self.assertFalse((self.root / "late").exists())

    def test_frames_are_every_view_at_each_time(self):
        receipt = self.seal(source="clips.glb", views=["front", "side"], pose=POSE)
        self.assertEqual(
            review.frames(receipt),
            [
                {"name": "front-1", "view": "front", "time_seconds": 0.5},
                {"name": "side-1", "view": "side", "time_seconds": 0.5},
                {"name": "front-2", "view": "front", "time_seconds": 1.25},
                {"name": "side-2", "view": "side", "time_seconds": 1.25},
            ],
        )
        still = self.seal("still", views=["front"])
        self.assertEqual(
            review.frames(still),
            [{"name": "front", "view": "front", "time_seconds": None}],
        )

    def test_the_same_request_reopens_its_directory_and_others_are_refused(self):
        receipt = self.seal()
        self.assertEqual(self.seal(), receipt)
        with self.assertRaisesRegex(ValueError, "another source or request"):
            self.seal(views=["side"])

    def test_owner_source_and_artifact_changes_are_refused(self):
        self.seal()
        owner = self.root / "review" / "owner.json"
        saved = owner.read_text()
        owner.write_text(saved.replace("three-quarter", "front"))
        with self.assertRaisesRegex(ValueError, "ownership"):
            review.verify(self.root, "review")
        owner.write_text(saved)
        image = self.root / "review" / "front.png"
        image.write_bytes(b"first")
        receipt = json.loads((self.root / "review" / "review.json").read_text())
        receipt["artifacts"] = {"front.png": files.digest(image)}
        (self.root / "review" / "review.json").write_text(json.dumps(receipt))
        review.verify(self.root, "review")
        image.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "artifact changed"):
            review.verify(self.root, "review")
        image.write_bytes(b"first")
        source = self.root / "mesh.glb"
        source.write_bytes(source.read_bytes() + b"x")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            review.verify(self.root, "review")

    def test_receipts_missing_a_sealed_field_are_refused(self):
        self.seal()
        for name in ("review.json", "owner.json"):
            path = self.root / "review" / name
            value = json.loads(path.read_text())
            del value["lighting"]
            path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "ownership"):
            review.verify(self.root, "review")

    def test_oversize_receipts_and_artifacts_are_refused(self):
        receipt = self.seal()
        big = self.root / "review" / "oversize"
        with big.open("wb") as stream:
            stream.truncate(review.ARTIFACT_LIMIT + 1)
        receipt["artifacts"] = {"oversize": "0" * 64}
        (self.root / "review" / "review.json").write_text(json.dumps(receipt))
        with self.assertRaises(ValueError):
            review.verify(self.root, "review")
        (self.root / "review" / "review.json").write_bytes(b" " * (1024 * 1024 + 1))
        with self.assertRaises(ValueError):
            review.verify(self.root, "review")

    def test_rendered_pose_must_match_the_selection(self):
        selection = {"animation": "Walk", "times": [1.25], "player": None}
        metadata = rendered_pose(selection, 1.25)
        validate_pose(selection, 1.25, metadata)
        validate_pose(selection, 1.25, rendered_pose(selection, 1.25, bones=300))
        bone = metadata["bones"][0]
        for bad in (
            {**metadata, "animation": "Other"},
            {**metadata, "time_seconds": 1.5},
            {**metadata, "time_seconds": -0.000001},
            {**metadata, "bones": [{**bone, "index": -1}]},
            {**metadata, "bones": [{**bone, "skeleton": ""}]},
            {**metadata, "bone_count": 2, "bones": [bone, bone]},
            {**metadata, "bones": []},
            {**metadata, "bones": [{"origin": [0, math.inf, 0]}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_pose(selection, 1.25, bad)
        with self.assertRaises(ValueError):
            validate_pose({**selection, "player": "/other"}, 1.25, metadata)


class CaptureTests(ReviewCase):
    def test_review_renders_every_frame_and_returns_short_paths(self):
        with Fakes(self.root) as fakes:
            receipt = review.review(
                self.root, "clips.glb", "review", views=["front", "side"], pose=POSE
            )
            self.assertEqual(fakes.labels, ["import", "export", "browser", "version"])
            bundle = self.root / "review" / receipt["bundle"]
            chosen = json.loads((bundle / review.SELECTION_FILE).read_text())
            self.assertEqual(chosen["frames"], review.frames(receipt))
            self.assertEqual(chosen["pose"], POSE)
            again = review.review(
                self.root, "clips.glb", "review", views=["front", "side"], pose=POSE
            )
            self.assertEqual(again, receipt)
            self.assertEqual(len(fakes.labels), 4)
            self.assertEqual(output_status(self.root, "review")["state"], "complete")
        result = review.result(receipt, "review")
        self.assertEqual(
            [image["image"] for image in result["images"]],
            [
                f"review/{receipt['bundle']}/{name}.png"
                for name in ("front-1", "side-1", "front-2", "side-2")
            ],
        )
        self.assertEqual(
            result["scene"]["camera_frame"], {"center": [0, 0, 0], "distance": 3}
        )
        self.assertNotIn("artifacts", result)

    def test_reviews_reuse_the_runtime_export(self):
        with Fakes(self.root) as fakes:
            first = review.review(self.root, "mesh.glb", "first", views=["front"])
            second = review.review(self.root, "mesh.glb", "second", views=["side"])
            self.assertEqual(fakes.labels.count("export"), 1)
            self.assertEqual(first["runtime_export"], second["runtime_export"])
            (self.root / "first" / first["bundle"] / "index.wasm").write_bytes(
                b"changed"
            )
            with self.assertRaisesRegex(ValueError, "Review artifact changed"):
                review.verify(self.root, "first")
            self.assertEqual(review.verify(self.root, "second")["state"], "captured")
        cached = self.root / ".godot-review-runtime" / first["runtime_export"]
        self.assertEqual((cached / "index.wasm").read_bytes(), b"wasm")

    def test_copies_changed_during_capture_are_not_published(self):
        for name in (review.SELECTION_FILE, "subject.glb"):
            directory = "changed-" + name

            def during(label, command, name=name):
                if label == "browser":
                    (Path(command[-1]) / name).write_text("{}")

            with self.subTest(name=name), Fakes(self.root, during):
                with self.assertRaises(OperationRejected) as caught:
                    review.review(self.root, "mesh.glb", directory)
                self.assertEqual(caught.exception.error_code, "CAPTURE_FAILED")
                self.assertIn(
                    "Copied subject or selection changed", str(caught.exception)
                )
                self.assertEqual(
                    review.verify(self.root, directory)["state"], "prepared"
                )
                self.assertEqual(
                    output_status(self.root, directory)["state"], "incomplete"
                )

    def test_rendered_evidence_must_match_the_request(self):
        def wrong_pose(index, state):
            state["pose"]["animation"] = "Run"

        def same_camera(index, state):
            state["camera_position"] = [0, 1, 3]

        def moving_camera(index, state):
            state["camera_position"][1] += index

        cases = (
            ("pose", wrong_pose, None, "Rendered pose"),
            ("camera", same_camera, None, "camera positions must differ"),
            ("moved", moving_camera, None, "camera moved"),
            (
                "light",
                None,
                lambda scene: {**scene, "lighting": "sun"},
                "scene metadata",
            ),
            (
                "frame",
                None,
                lambda scene: {
                    **scene,
                    "camera_frame": {"center": [0, 0, 0], "distance": 9},
                },
                "camera frame differs",
            ),
        )
        for directory, frame, scene, message in cases:
            with (
                self.subTest(case=directory),
                Fakes(self.root, frame=frame, scene=scene),
            ):
                with self.assertRaisesRegex(OperationRejected, message):
                    review.review(
                        self.root,
                        "clips.glb",
                        directory,
                        views=["front", "side"],
                        pose=POSE,
                        framing={"center": [0.0, 0.0, 0.0], "distance": 3.0},
                    )
                attempt = next((self.root / directory / "attempts").iterdir())
                self.assertFalse((attempt / "bundle").exists())

    def test_missing_tools_are_reported_before_writing(self):
        with patch.dict(os.environ, missing_tools(), clear=True):
            with self.assertRaisesRegex(ValueError, "Tools not found"):
                review.review(self.root, "mesh.glb", "review")
            self.assertFalse((self.root / "review").exists())
            self.seal()
            with self.assertRaisesRegex(ValueError, "Tools not found"):
                review.capture(self.root, "review")
        self.assertEqual(review.verify(self.root, "review")["state"], "prepared")

    def test_captured_reviews_need_their_tools_to_verify(self):
        with Fakes(self.root):
            review.review(self.root, "mesh.glb", "review")
        with (
            patch.dict(os.environ, missing_tools(), clear=True),
            self.assertRaisesRegex(ValueError, "CAVI_NODE_BIN"),
        ):
            review.verify(self.root, "review")

    def test_failed_attempts_keep_evidence_and_can_retry(self):
        self.seal()

        def fail(label, command):
            if label == "browser":
                (Path(command[-1]).parent.parent / "unused").write_text("")
                raise RuntimeError("browser exited with 1: Godot: Clip not found: Run")

        with Fakes(self.root, fail):
            for _ in range(2):
                with self.assertRaisesRegex(OperationRejected, "Clip not found"):
                    review.capture(self.root, "review")
        self.assertEqual(len(list((self.root / "review" / "attempts").iterdir())), 2)
        found = output_status(self.root, "review")
        self.assertEqual(found["state"], "incomplete")
        self.assertTrue(found["latest_attempt"].startswith("review/attempts/attempt-"))

    def test_a_changed_copy_stops_before_any_process_starts(self):
        self.seal()
        copy = shutil.copyfile

        def altered(src, dest):
            result = copy(src, dest)
            if Path(dest).name == "subject.glb":
                Path(dest).write_bytes(b"altered")
            return result

        with Fakes(self.root) as fakes, patch("shutil.copyfile", side_effect=altered):
            with self.assertRaisesRegex(OperationRejected, "Copied source changed"):
                review.capture(self.root, "review")
            self.assertEqual(fakes.labels, [])

    def test_tool_drift_during_capture_withholds_the_bundle(self):
        self.seal()

        def drift(label, command):
            if label == "browser":
                (self.root / "tool").write_text("v2")

        with (
            Fakes(self.root, drift),
            self.assertRaisesRegex(OperationRejected, "input changed during capture"),
        ):
            review.capture(self.root, "review")
        attempts = list((self.root / "review" / "attempts").iterdir())
        self.assertEqual(len(attempts), 1)
        self.assertFalse((attempts[0] / "bundle").exists())
        self.assertTrue((attempts[0] / "request.json").exists())

    def test_oversize_exports_are_not_sealed(self):
        self.seal()

        def grow(label, command):
            if label == "export":
                with (Path(command[-1]).parent / "index.wasm").open("wb") as stream:
                    stream.truncate(review.ARTIFACT_LIMIT + 1)

        with Fakes(self.root, grow), self.assertRaises(OperationRejected):
            review.capture(self.root, "review")
        self.assertEqual(review.verify(self.root, "review")["state"], "prepared")

    def test_unverified_cleanup_blocks_retry(self):
        self.seal()

        def unknown(label, command):
            raise CleanupUnverified("unknown")

        with Fakes(self.root, unknown):
            with self.assertRaises(CleanupUnverified):
                review.capture(self.root, "review")
            with self.assertRaisesRegex(CleanupUnverified, "Previous"):
                review.capture(self.root, "review")
        self.assertEqual(output_status(self.root, "review")["state"], "pending")


class CheckpointTests(ReviewCase):
    def test_owner_only_checkpoint_can_resume_only_the_same_request(self):
        receipt = self.seal()
        path = self.root / "review" / "review.json"
        path.unlink()
        with self.assertRaisesRegex(ValueError, "another source or request"):
            self.seal(views=["side"])
        self.assertFalse(path.exists())
        self.assertEqual(output_status(self.root, "review")["state"], "incomplete")
        self.assertEqual(self.seal(), receipt)

    def test_safe_interruption_retries_and_preserves_attempts(self):
        receipt = self.seal()
        attempts = self.root / "review" / "attempts"
        (attempts / "previous").mkdir(parents=True)
        with patch("godot_mcp.review.config.tools", return_value={}):
            with (
                patch("godot_mcp.review.render", side_effect=KeyboardInterrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                review.capture(self.root, "review")
            marker = self.root / "review" / review.MARKER
            self.assertEqual(json.loads(marker.read_text())["phase"], "safe")
            self.assertEqual(output_status(self.root, "review")["state"], "incomplete")
            with patch("godot_mcp.review.render", return_value=receipt) as call:
                self.assertEqual(review.capture(self.root, "review"), receipt)
                call.assert_called_once()
            self.assertFalse(marker.exists())
            self.assertTrue((attempts / "previous").is_dir())

    def test_active_and_tampered_markers_block(self):
        receipt = self.seal()
        marker = self.root / "review" / review.MARKER
        safe = review.capture_marker("review", receipt, "safe")
        for value in (
            {"kind": "capture_pending"},
            review.capture_marker("review", receipt, "browser"),
            review.capture_marker("elsewhere", receipt, "safe"),
            safe | {"extra": True},
            safe | {"owner": safe["owner"] | {"lighting": "sun"}},
        ):
            marker.write_text(json.dumps(value))
            self.assertEqual(output_status(self.root, "review")["state"], "pending")
            with patch("godot_mcp.review.render") as call:
                with self.assertRaises(CleanupUnverified):
                    review.capture(self.root, "review")
                call.assert_not_called()
            self.assertEqual(json.loads(marker.read_text()), value)

    def test_safe_marker_after_publication_returns_the_receipt(self):
        receipt = self.seal() | {"state": "captured"}
        marker = self.root / "review" / review.MARKER
        marker.write_text(json.dumps(review.capture_marker("review", receipt, "safe")))
        with (
            patch("godot_mcp.review.verify", return_value=receipt),
            patch("godot_mcp.review.render") as call,
        ):
            self.assertEqual(review.capture(self.root, "review"), receipt)
            call.assert_not_called()
        self.assertFalse(marker.exists())

    def test_native_intervals_leave_an_active_checkpoint_on_interruption(self):
        for phase in ("runtime_export", "browser", "version"):
            directory = "review-" + phase
            receipt = self.seal(directory)
            inputs = {"source_sha256": receipt["source_sha256"]}

            def interrupt(*args, **kwargs):
                raise KeyboardInterrupt

            with (
                self.subTest(phase=phase),
                patch(
                    "godot_mcp.review.config.tools",
                    return_value=dict.fromkeys(config.REVIEW_TOOLS, "tool"),
                ),
                patch("godot_mcp.review.input_snapshot", return_value=inputs),
                patch(
                    "godot_mcp.review.runtime_export",
                    side_effect=interrupt if phase == "runtime_export" else None,
                    return_value=(self.root, "cache", {}),
                ),
                patch(
                    "godot_mcp.review.browse",
                    side_effect=interrupt if phase == "browser" else None,
                ),
                patch(
                    "godot_mcp.process.run",
                    side_effect=interrupt if phase == "version" else None,
                ),
            ):
                with self.assertRaises(KeyboardInterrupt):
                    review.capture(self.root, directory)
                marker = json.loads((self.root / directory / review.MARKER).read_text())
                self.assertEqual(marker["phase"], phase)
                with self.assertRaises(CleanupUnverified):
                    review.capture(self.root, directory)
