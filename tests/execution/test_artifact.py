"""PhysBrain 产物检查：格式未知、坐标缺失、二维 trace、sha 不一致都不能变成运动。"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import inspect_artifact  # noqa: E402


def artifact_config(**overrides) -> dict:
    config = helpers.example_config()
    config["hardware_profile"] = dict(config.get("hardware_profile") or {},
                                      calibration_revision="cal_v1")
    artifact_cfg = dict(config.get("artifact") or {})
    artifact_cfg.update(overrides)
    config["artifact"] = artifact_cfg
    return config


class ArtifactTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="zhike-artifact-")
        self.config = artifact_config()

    def _write(self, payload, name="payload.json", raw: bytes | None = None) -> tuple[str, str]:
        path = os.path.join(self.tmpdir, name)
        if raw is None:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
            with open(path, "rb") as handle:
                raw = handle.read()
        else:
            with open(path, "wb") as handle:
                handle.write(raw)
        return path, hashlib.sha256(raw).hexdigest()

    def _artifact(self, path: str, sha: str, **overrides) -> dict:
        artifact = {
            "schema_version": "1.1",
            "request_id": "req_1", "session_id": "s_test", "turn_id": "t_1",
            "order_version": 1, "scene_id": "scene_1", "frame_ids": ["f1"],
            "task_type": "pose_target", "raw_path": path, "content_sha256": sha,
            "media_type": "application/json", "format_version": "physbrain.pose.v1",
            "coordinate_convention": "world_root", "status": "validated",
        }
        artifact.update(overrides)
        return artifact

    def _pose_payload(self, **overrides) -> dict:
        payload = {
            "coordinate_frame": "world_root",
            "coordinate_convention": "world_root",
            "unit": "m",
            "position_m": [0.31, 0.02, 0.18],
            "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
            "calibration_revision": "cal_v1",
        }
        payload.update(overrides)
        return payload

    def test_valid_pose_is_mapped_to_whitelisted_profile(self):
        path, sha = self._write(self._pose_payload())
        result = inspect_artifact(self._artifact(path, sha), {}, self.config)
        self.assertEqual(result["status"], "mapped")
        self.assertEqual(result["profile_id"], "transfer_one.isolated.mock")
        self.assertIn("不驱动硬件", result["reason"])
        self.assertEqual(result["investigation"]["mapped_coordinate_frame"], "world_root")
        self.assertEqual(result["investigation"]["original_extension"], ".json")

    def test_two_dimensional_trace_is_unsupported(self):
        path, sha = self._write({"coordinate_convention": "image_uv", "unit": "px",
                                 "points": [[320, 240], [330, 250]]}, name="trace.jyson")
        result = inspect_artifact(self._artifact(path, sha,
                                                 coordinate_convention="image_uv"),
                                  {}, self.config)
        self.assertEqual(result["status"], "unsupported")
        self.assertIsNone(result["profile_id"])
        self.assertIn("二维", result["reason"])
        self.assertEqual(result["investigation"]["original_extension"], ".jyson")

    def test_unregistered_format_version_is_unsupported(self):
        path, sha = self._write(self._pose_payload())
        result = inspect_artifact(self._artifact(path, sha, format_version="physbrain.vX"),
                                  {}, self.config)
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("format_version", result["reason"])

    def test_unregistered_extension_without_version_is_unsupported(self):
        path, sha = self._write(self._pose_payload(), name="trace.jyson")
        result = inspect_artifact(self._artifact(path, sha, format_version=None),
                                  {}, self.config)
        self.assertEqual(result["status"], "unsupported")

    def test_sha_mismatch_is_invalid(self):
        path, sha = self._write(self._pose_payload())
        result = inspect_artifact(self._artifact(path, "0" * 64), {}, self.config)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("sha256", result["reason"])

    def test_missing_fields_is_invalid(self):
        artifact = self._artifact("x", "y")
        artifact.pop("frame_ids")
        result = inspect_artifact(artifact, {}, self.config)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("frame_ids", result["reason"])

    def test_missing_coordinates_is_unsupported(self):
        path, sha = self._write({"unit": "m", "coordinate_frame": "world_root",
                                 "calibration_revision": "cal_v1"})
        result = inspect_artifact(self._artifact(path, sha), {}, self.config)
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("三维坐标", result["reason"])

    def test_camera_optical_frame_needs_calibration(self):
        path, sha = self._write(self._pose_payload(coordinate_frame="camera_optical"))
        result = inspect_artifact(self._artifact(path, sha,
                                                 coordinate_convention="world_root"),
                                  {}, self.config)
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("camera_optical", result["reason"])

    def test_calibration_revision_mismatch_is_unsupported(self):
        path, sha = self._write(self._pose_payload(calibration_revision="cal_old"))
        result = inspect_artifact(self._artifact(path, sha), {}, self.config)
        self.assertEqual(result["status"], "unsupported")
        self.assertIn("标定版本不一致", result["reason"])

    def test_non_json_payload_is_unsupported(self):
        path, sha = self._write(None, name="raw.bin", raw=b"\x00\x01not-json")
        result = inspect_artifact(self._artifact(path, sha), {}, self.config)
        self.assertEqual(result["status"], "unsupported")

    def test_oversize_payload_is_invalid(self):
        config = artifact_config(max_bytes=16)
        path, sha = self._write(self._pose_payload())
        result = inspect_artifact(self._artifact(path, sha), {}, config)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("超过上限", result["reason"])

    def test_bad_quaternion_is_invalid(self):
        path, sha = self._write(self._pose_payload(orientation_xyzw=[0.0, 0.0, 0.0, 2.0]))
        result = inspect_artifact(self._artifact(path, sha), {}, self.config)
        self.assertEqual(result["status"], "invalid")
        self.assertIn("四元数", result["reason"])

    def test_unsupported_artifact_short_circuits(self):
        result = inspect_artifact({"status": "unsupported"}, {}, self.config)
        self.assertEqual(result["status"], "unsupported")


if __name__ == "__main__":
    unittest.main()
