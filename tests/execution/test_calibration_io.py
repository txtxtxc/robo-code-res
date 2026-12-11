"""官方标定文件解析与 16 轴映射核对。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from zhike.execution import calibration_io as cal  # noqa: E402
from zhike.execution.coordinated_motion import JOINT_STATE_NAMES  # noqa: E402

# 与官方 VR TeleopStudio 的 lite_config/calibration.yaml 同形状（值来自其示例文件）
SAMPLE = """\
left_shoulder_pitch:
  id: 11
  direction: -1
  homing_offset: 0.07
left_shoulder_roll:
  id: 12
  direction: -1
  homing_offset: -1.56
left_shoulder_yaw:
  id: 13
  direction: 1
  homing_offset: -0.017
left_elbow_pitch:
  id: 14
  direction: -1
  homing_offset: -0.046
left_wrist_yaw:
  id: 15
  direction: 1
  homing_offset: -0.042
left_wrist_roll:
  id: 16
  direction: -1
  homing_offset: 0.026
left_wrist_pitch:
  id: 17
  direction: -1
  homing_offset: 0.067
left_gripper:
  id: 18
  direction: -1
  interface_type: gripper_opening
  closed_position: -0.358
  open_position: 5.402
right_shoulder_pitch:
  id: 21
  direction: 1
  homing_offset: -0.071
right_shoulder_roll:
  id: 22
  direction: -1
  homing_offset: 1.537
right_shoulder_yaw:
  id: 23
  direction: 1
  homing_offset: 0.016
right_elbow_pitch:
  id: 24
  direction: -1
  homing_offset: 0.055
right_wrist_yaw:
  id: 25
  direction: 1
  homing_offset: -0.023
right_wrist_roll:
  id: 26
  direction: 1
  homing_offset: -0.196
right_wrist_pitch:
  id: 27
  direction: -1
  homing_offset: -0.097
right_gripper:
  id: 28
  direction: -1
  interface_type: gripper_opening
  closed_position: -0.077
  open_position: 5.682
"""


def write_tmp(text: str) -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class CalibrationIoTest(unittest.TestCase):
    def test_parses_all_16_joints(self):
        calibration = cal.load_calibration(write_tmp(SAMPLE))
        self.assertEqual(len(calibration), 16)
        self.assertEqual(calibration["left_shoulder_pitch"]["id"], 11)
        self.assertEqual(calibration["left_gripper"]["interface_type"], "gripper_opening")
        self.assertAlmostEqual(calibration["right_gripper"]["open_position"], 5.682)

    def test_mapping_is_clean_but_file_order_differs(self):
        report = cal.check_mapping(cal.load_calibration(write_tmp(SAMPLE)))
        self.assertTrue(report["ok"], report["problems"])
        # 官方文件把夹爪紧跟本臂；16 维矢量把两个夹爪放在最后 → 必须按名字映射
        self.assertFalse(report["file_order_matches_joint_state"])

    def test_missing_joint_is_reported(self):
        broken = SAMPLE.replace("right_wrist_pitch:\n  id: 27\n  direction: -1\n"
                                "  homing_offset: -0.097\n", "")
        report = cal.check_mapping(cal.load_calibration(write_tmp(broken)))
        self.assertFalse(report["ok"])
        self.assertIn("right_wrist_pitch", report["missing"])

    def test_bad_direction_is_reported(self):
        broken = SAMPLE.replace("id: 11\n  direction: -1", "id: 11\n  direction: 2")
        report = cal.check_mapping(cal.load_calibration(write_tmp(broken)))
        self.assertFalse(report["ok"])
        self.assertTrue(any("direction" in item for item in report["problems"]))

    def test_render_table_follows_joint_state_order(self):
        table = cal.render_table(cal.load_calibration(write_tmp(SAMPLE)))
        lines = table.strip().splitlines()
        self.assertEqual(len(lines), 2 + len(JOINT_STATE_NAMES))
        self.assertIn("left_gripper", lines[14 + 2])
        self.assertIn("right_gripper", lines[15 + 2])

    def test_cli_status_codes(self):
        valid = write_tmp(SAMPLE)
        self.assertEqual(cal.main(["--calibration", valid]), 0)
        broken = write_tmp(SAMPLE.replace("right_wrist_pitch", "right_wrist_pitchx"))
        self.assertEqual(cal.main(["--calibration", broken]), 1)
        self.assertEqual(cal.main(["--calibration", valid + ".missing"]), 2)


if __name__ == "__main__":
    unittest.main()
