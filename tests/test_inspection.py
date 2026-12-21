import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cavi_mcp_core import files
from cavi_mcp_core.contracts import OperationRejected
from test_support import engine, fake_godot, glb, missing_tools, scene_report

from godot_mcp import inspection, process
from godot_mcp.server import output_status


class InspectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "asset.glb").write_bytes(glb({}))

    def inspect(self, report, directory, change=None, **request):
        with engine(self.root), fake_godot({"inspect": report}, change):
            return inspection.inspect(self.root, "asset.glb", directory, **request)

    def test_missing_engine_and_escape_are_rejected_before_output(self):
        with patch.dict(os.environ, missing_tools(), clear=True):
            for source in ("asset.glb", "../outside.glb"):
                with self.subTest(source=source), self.assertRaises(ValueError):
                    inspection.inspect(self.root, source, "result")
                self.assertFalse((self.root / "result").exists())

    def test_unknown_cleanup_keeps_pending_and_blocks_directory_reuse(self):
        with (
            engine(self.root),
            patch(
                "godot_mcp.process.run_godot",
                side_effect=process.CleanupUnverified("unknown"),
            ),
            patch.object(shutil, "rmtree", side_effect=AssertionError("removed")),
        ):
            with self.assertRaises(process.CleanupUnverified):
                inspection.inspect(self.root, "asset.glb", "result")
            result = self.root / "result"
            self.assertTrue((result / ".godot.pending").exists())
            self.assertTrue((result / "inputs.json").is_file())
            self.assertEqual(len(list(result.glob(".project-*"))), 1)
            self.assertEqual(output_status(self.root, "result")["state"], "pending")
            with self.assertRaises(OperationRejected) as caught:
                inspection.inspect(self.root, "asset.glb", "result")
            self.assertEqual(caught.exception.error_code, "OUTPUT_EXISTS")

    def test_godot_errors_are_reported_and_kept(self):
        def fail(command, timeout, evidence, label):
            (Path(evidence) / f"{label}.stderr").write_text(
                "ERROR: Clip not found: Run; the player has: Walk\n"
            )
            raise RuntimeError("Godot reported ERROR: Clip not found: Run")

        with (
            engine(self.root),
            patch("godot_mcp.process.run_godot", side_effect=fail),
            self.assertRaises(OperationRejected) as caught,
        ):
            inspection.inspect(self.root, "asset.glb", "failed")
        self.assertEqual(caught.exception.error_code, "ENGINE_FAILED")
        self.assertIn("Clip not found", str(caught.exception))
        found = output_status(self.root, "failed")
        self.assertEqual(found["state"], "failed")
        self.assertIn("the player has: Walk", found["error"])
        self.assertFalse((self.root / "failed" / ".godot.pending").exists())

    def test_engine_report_is_validated_before_receipt(self):
        report = scene_report()
        receipt, reports = self.inspect(report, "good")
        self.assertEqual(
            reports["report.json"], {**report, "dropped_material_extensions": []}
        )
        self.assertEqual(
            receipt["reports"]["report.json"],
            files.digest(self.root / "good" / "report.json"),
        )
        for name in ("subject.glb", "inspect.gd"):
            directory = "changed-" + name
            with self.subTest(change=name), self.assertRaises(OperationRejected):
                self.inspect(
                    report,
                    directory,
                    lambda project, name=name: (project / name).write_text("x"),
                )
            self.assertFalse((self.root / directory / "receipt.json").exists())
        surface, clip, node = report["surfaces"][0], report["clips"][0], report["nodes"]
        for index, bad in enumerate(
            (
                {**report, "nodes": {}},
                {**report, "bounds_semantics": "posed"},
                {**report, "surfaces": [{**surface, "vertices": "3"}]},
                {**report, "surfaces": [{**surface, "triangles": None}]},
                {**report, "surfaces": [{**surface, "node": "/Elsewhere"}]},
                {**report, "nodes": node[:1] * 3},
                {**report, "truncated": {**report["truncated"], "nodes": True}},
                {**report, "totals": {**report["totals"], "surfaces": 0}},
                {**report, "clips": [{**clip, "duration": -1}]},
                {**report, "qa": {**report["qa"], "triangles": 2}},
                {**report, "qa": {**report["qa"], "max_bone_influences": 3}},
                {**report, "qa": {**report["qa"], "animation_keys": 3}},
                {**report, "surfaces": [{**surface, "uv0_outside_unit": True}]},
                {
                    **report,
                    "nodes": [
                        {**node[0], "local_transform": {"origin": []}},
                        *node[1:],
                    ],
                },
            )
        ):
            directory = f"bad-{index}"
            with self.subTest(index=index), self.assertRaises(OperationRejected):
                self.inspect(bad, directory)
            self.assertFalse((self.root / directory / "receipt.json").exists())

    def test_unmapped_material_extensions_are_listed(self):
        (self.root / "asset.glb").write_bytes(
            glb(
                {
                    "extensionsUsed": [
                        "KHR_materials_clearcoat",
                        "KHR_materials_unlit",
                    ],
                    "materials": [
                        {
                            "extensions": {
                                "KHR_materials_clearcoat": {},
                                "KHR_materials_unlit": {},
                            }
                        }
                    ],
                }
            )
        )
        receipt, reports = self.inspect(scene_report(), "extensions")
        self.assertEqual(
            reports["report.json"]["dropped_material_extensions"],
            ["KHR_materials_clearcoat"],
        )
        summary = inspection.result(receipt, reports, "extensions")
        self.assertEqual(
            summary["scene"]["dropped_material_extensions"], ["KHR_materials_clearcoat"]
        )

    def test_summary_is_short_and_full_detail_is_complete(self):
        receipt, reports = self.inspect(scene_report(), "out")
        summary = inspection.result(receipt, reports, "out")
        self.assertEqual(
            summary["scene"]["meshes"],
            [{"node": "/Scene/Mesh", "surfaces": 1, "triangles": 1, "materials": []}],
        )
        self.assertEqual(
            summary["reports"], {"out/report.json": receipt["reports"]["report.json"]}
        )
        self.assertNotIn("nodes", summary["scene"])
        full = inspection.result(receipt, reports, "out", "full")
        self.assertEqual(full["scene"], reports["report.json"])

    def test_long_summaries_are_shortened_with_counts(self):
        receipt, reports = self.inspect(scene_report(), "out")
        many = {
            **reports["report.json"],
            "surfaces": [
                {**reports["report.json"]["surfaces"][0], "node": f"/Scene/Mesh{i}"}
                for i in range(2000)
            ],
        }
        summary = inspection.result(receipt, {"report.json": many}, "out")
        self.assertLessEqual(len(json.dumps(summary)), inspection.SUMMARY_LIMIT)
        kept = len(summary["scene"]["meshes"])
        self.assertEqual(summary["omitted"], {"scene.meshes": 2000 - kept})

    def test_finished_output_refuses_changed_reports(self):
        self.inspect(scene_report(), "out")
        self.assertEqual(output_status(self.root, "out")["state"], "complete")
        (self.root / "out" / "report.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Report changed"):
            output_status(self.root, "out")

    def test_baseline_changes_list_metrics_meshes_materials_and_clips(self):
        before = scene_report()
        self.inspect(before, "before")
        after = json.loads(json.dumps(before))
        after["qa"]["triangles"] = after["surfaces"][0]["triangles"] = 2
        after["surfaces"][0]["material"]["name"] = "Skin"
        after["clips"][0]["name"] = "Run"
        receipt, _ = self.inspect(after, "after", baseline="before")
        changes = receipt["changes"]
        self.assertEqual(changes["baseline"], "before")
        self.assertEqual(changes["metrics"], {"triangles": [1, 2]})
        self.assertEqual(changes["materials"]["added"], ["Skin"])
        self.assertEqual(changes["materials"]["removed"], ["(unnamed)"])
        self.assertEqual(
            changes["meshes"]["changed"],
            [
                {
                    "name": "/Scene/Mesh",
                    "fields": {"materials": [[], ["Skin"]], "triangles": [1, 2]},
                }
            ],
        )
        self.assertEqual(
            (changes["clips"]["added"], changes["clips"]["removed"]),
            (["Run"], ["Walk"]),
        )
        self.assertFalse(changes["identical"])
        receipt, _ = self.inspect(before, "same", baseline="before")
        self.assertTrue(receipt["changes"]["identical"])

    def test_baseline_must_be_a_finished_inspection(self):
        with self.assertRaisesRegex(ValueError, "not a finished godot-inspection"):
            self.inspect(scene_report(), "after", baseline="missing")
        self.assertFalse((self.root / "after").exists())
