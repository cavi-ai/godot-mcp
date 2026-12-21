import unittest

from pydantic import ValidationError
from test_support import scene_report

from godot_mcp import inspection


class BudgetTests(unittest.TestCase):
    def test_met_limits_read_surface_and_bone_totals(self):
        checked = inspection.validate_report(scene_report())
        result = inspection.evaluate(
            {"triangles": 1, "draw_calls": 1, "bones": 0}, checked
        )
        checks = {check["rule"]: check for check in result["checks"]}
        self.assertEqual(checks["draw_calls"]["value"], checked["totals"]["surfaces"])
        self.assertEqual(checks["bones"]["value"], checked["totals"]["bones"])
        self.assertTrue(all(check["within"] for check in result["checks"]))
        self.assertTrue(result["within"])

    def test_missing_bounds_fails_base_offset(self):
        report = scene_report()
        report["qa"]["bounds"] = None
        checked = inspection.validate_report(report)
        result = inspection.evaluate({"triangles": 3, "base_offset": 1.0}, checked)
        checks = {check["rule"]: check for check in result["checks"]}
        self.assertIsNone(checks["base_offset"]["value"])
        self.assertFalse(checks["base_offset"]["within"])
        self.assertTrue(checks["triangles"]["within"])
        self.assertFalse(result["within"])

    def test_profiles_hold_khronos_limits_and_explicit_limits_win(self):
        self.assertEqual(
            inspection.Budget(profile="mobile").limits(),
            {"triangles": 150_000, "draw_calls": 500, "max_texture_size": 2048},
        )
        self.assertEqual(
            inspection.Budget(profile="banner", triangles=10, bones=0).limits(),
            {"triangles": 10, "draw_calls": 100, "max_texture_size": 512, "bones": 0},
        )
        self.assertEqual(inspection.Budget(triangles=5).limits(), {"triangles": 5})

    def test_unknown_profiles_and_negative_limits_are_refused(self):
        for value in ({"profile": "console"}, {"triangles": -1}, {"walls": 1}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                inspection.Budget.model_validate(value)
