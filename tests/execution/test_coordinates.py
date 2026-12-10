"""三维目标与坐标契约：可执行性判断、标定版本、像素→世界变换。"""

from __future__ import annotations

import math
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import coordinates as co  # noqa: E402
from zhike.execution.errors import CalibrationMissing, CoordinatesError  # noqa: E402


def config(revision: str | None = "cal_v1") -> dict:
    cfg = helpers.example_config()
    cfg["hardware_profile"] = dict(cfg.get("hardware_profile") or {},
                                   calibration_revision=revision)
    return cfg


def target(**overrides) -> dict:
    base = {
        "coordinate_frame": "world_root",
        "position_m": [0.31, 0.02, 0.18],
        "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
        "calibration_revision": "cal_v1",
    }
    base.update(overrides)
    return base


class ValidateTargetTest(unittest.TestCase):
    def test_valid_target(self):
        result = co.validate_target(target(), config())
        self.assertEqual(result["coordinate_frame"], "world_root")
        self.assertEqual(result["position_m"], [0.31, 0.02, 0.18])

    def test_missing_frame_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.validate_target({"position_m": [0.1, 0.0, 0.2]}, config())
        self.assertIn("coordinate_frame", str(ctx.exception))

    def test_two_dimensional_frame_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.validate_target(target(coordinate_frame="image_uv"), config())
        self.assertEqual(ctx.exception.code, "COORDINATE_FRAME_UNSUPPORTED")

    def test_camera_optical_needs_calibration(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.validate_target(target(coordinate_frame="camera_optical"), config())
        self.assertEqual(ctx.exception.code, "COORDINATE_FRAME_UNSUPPORTED")
        self.assertIn("标定", str(ctx.exception))

    def test_unknown_frame_is_rejected(self):
        with self.assertRaises(CoordinatesError):
            co.validate_target(target(coordinate_frame="tool0"), config())

    def test_missing_calibration_revision(self):
        with self.assertRaises(CalibrationMissing):
            co.validate_target(target(calibration_revision=None), config())

    def test_deployment_without_calibration_is_rejected(self):
        with self.assertRaises(CalibrationMissing):
            co.validate_target(target(), config(revision=None))

    def test_revision_mismatch(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.validate_target(target(calibration_revision="cal_old"), config())
        self.assertEqual(ctx.exception.code, "CALIBRATION_REVISION_MISMATCH")

    def test_out_of_range_position_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.validate_target(target(position_m=[12.0, 0.0, 0.2]), config())
        self.assertIn("±10", str(ctx.exception))

    def test_bad_quaternion_is_rejected(self):
        with self.assertRaises(CoordinatesError):
            co.validate_target(target(orientation_xyzw=[0.0, 0.0, 0.0, 2.0]), config())

    def test_non_numeric_position_is_rejected(self):
        with self.assertRaises(CoordinatesError):
            co.validate_target(target(position_m=[0.1, "x", 0.2]), config())

    def test_calibration_optional_for_joint_targets(self):
        result = co.validate_target(target(calibration_revision=None), config(),
                                    require_calibration=False)
        self.assertIsNone(result["calibration_revision"])


class TransformTest(unittest.TestCase):
    def test_identity_transform_with_translation(self):
        calibration = {"translation_m": [0.30, 0.0, 0.20],
                       "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
                       "calibration_revision": "cal_v1"}
        result = co.apply_transform([0.01, 0.02, 0.10], calibration)
        self.assertAlmostEqual(result["position_m"][0], 0.31)
        self.assertAlmostEqual(result["position_m"][1], 0.02)
        self.assertAlmostEqual(result["position_m"][2], 0.30)

    def test_rotation_about_z_by_90_degrees(self):
        calibration = {"translation_m": [0.0, 0.0, 0.0],
                       "orientation_xyzw": [0.0, 0.0, math.sqrt(0.5), math.sqrt(0.5)],
                       "calibration_revision": "cal_v1"}
        result = co.apply_transform([1.0, 0.0, 0.0], calibration)
        self.assertAlmostEqual(result["position_m"][0], 0.0, places=6)
        self.assertAlmostEqual(result["position_m"][1], 1.0, places=6)

    def test_missing_calibration_cannot_be_guessed(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.apply_transform([0.0, 0.0, 0.1], {})
        self.assertEqual(ctx.exception.code, "TRANSFORM_UNAVAILABLE")

    def test_incomplete_calibration_is_rejected(self):
        with self.assertRaises(CoordinatesError):
            co.apply_transform([0.0, 0.0, 0.1],
                               {"translation_m": [0, 0, 0],
                                "orientation_xyzw": [0, 0, 0, 1]})


class PixelToTargetTest(unittest.TestCase):
    calibration = {"translation_m": [0.30, 0.0, 0.20],
                   "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
                   "calibration_revision": "cal_v1"}

    def pixel(self, **overrides) -> dict:
        base = {"u": 320, "v": 240, "x": 0.01, "y": 0.02, "z": 0.10,
                "depth_m": 0.10, "spread_m": 0.002, "valid_pixels": 9}
        base.update(overrides)
        return base

    def test_pixel_with_calibration_becomes_world_target(self):
        result = co.pixel_to_target(self.pixel(), self.calibration, config())
        self.assertEqual(result["coordinate_frame"], "world_root")
        self.assertAlmostEqual(result["position_m"][2], 0.30)
        self.assertEqual(result["calibration_revision"], "cal_v1")

    def test_pixel_without_calibration_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.pixel_to_target(self.pixel(), None, config())
        self.assertEqual(ctx.exception.code, "TRANSFORM_UNAVAILABLE")

    def test_two_dimensional_pixel_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.pixel_to_target({"u": 320, "v": 240}, self.calibration, config())
        self.assertIn("像素坐标", str(ctx.exception))

    def test_large_spread_is_rejected(self):
        with self.assertRaises(CoordinatesError) as ctx:
            co.pixel_to_target(self.pixel(spread_m=0.05), self.calibration, config())
        self.assertIn("spread_m", str(ctx.exception))

    def test_zero_valid_pixels_is_rejected(self):
        with self.assertRaises(CoordinatesError):
            co.pixel_to_target(self.pixel(valid_pixels=0), self.calibration, config())


class ContractCrossCheckTest(unittest.TestCase):
    def test_camera_optical_rejected_by_both_paths(self):
        from zhike.execution.artifact_parser import validate_coordinates

        payload = {"coordinate_frame": "camera_optical", "unit": "m",
                   "position_m": [0.01, 0.02, 0.1]}
        parser_result = validate_coordinates(payload, config())
        self.assertFalse(parser_result["ok"])
        self.assertTrue(parser_result.get("needs_planning"))
        with self.assertRaises(CoordinatesError):
            co.validate_target(target(coordinate_frame="camera_optical"), config())

    def test_contract_description(self):
        described = co.describe_contract()
        self.assertIn("world_root", described["executable_frames"])
        self.assertIn("camera_optical", described["non_executable_frames"])
        self.assertEqual(described["units"]["position"], "m")


if __name__ == "__main__":
    unittest.main()
