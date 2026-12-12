"""能力清单：未验证的能力必须保持 false，并显示串行降级。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


class CapabilitiesTest(unittest.TestCase):
    def test_example_config_reports_verified_numbers(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            caps = adapter.capabilities()
            self.assertEqual(caps["schema_version"], "1.1")
            self.assertEqual(caps["mode"], "mock")
            self.assertTrue(caps["supports_dual_transfer"])
            self.assertEqual(caps["max_parallel_tasks"], 2)
            self.assertEqual(caps["motion_submission_mode"], "single_global_target")
            self.assertEqual(caps["dual_arm_mode"], "coordinated_joint_target")
            self.assertIn("execute_batch", caps["supported_actions"])
            self.assertIn("cap_bottle", caps["supported_actions"])
            self.assertTrue(caps["supports_stop"])
            self.assertEqual(caps["validated_skill_profiles"],
                             ["transfer_one.isolated.mock"])
            self.assertTrue(all("drop_id" in route and route["arms"]
                                for route in caps["routes"]))
        finally:
            adapter.close()

    def test_unverified_dual_disabled_by_default(self):
        adapter, clock, config = helpers.make_adapter(
            capabilities={"supports_dual_transfer": False,
                          "max_parallel_tasks": 4,
                          "supports_cap_bottle": False}
        )
        try:
            caps = adapter.capabilities()
            self.assertFalse(caps["supports_dual_transfer"])
            self.assertEqual(caps["max_parallel_tasks"], 1,
                             "未验证双臂时 max_parallel_tasks 必须降级为 1")
            self.assertNotIn("dual_transfer", caps["supported_actions"])
            self.assertFalse(caps["supports_cap_bottle"])
            self.assertTrue(any("双臂并行未验证" in note for note in caps["notes"]))
        finally:
            adapter.close()

    def test_protocol_1_0_capabilities_keep_legacy_shape(self):
        adapter, clock, config = helpers.make_adapter(protocol_version="1.0")
        try:
            caps = adapter.capabilities()
            self.assertEqual(caps["schema_version"], "1.0")
            for key in ("mode", "supported_actions", "supports_stop",
                        "supports_bimanual_hold", "supports_dual_transfer", "routes"):
                self.assertIn(key, caps)
            self.assertNotIn("supports_execute_batch", caps)
            self.assertNotIn("max_parallel_tasks", caps)
        finally:
            adapter.close()

    def test_capabilities_are_a_copy(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            caps = adapter.capabilities()
            caps["supported_actions"].append("hack")
            self.assertNotIn("hack", adapter.capabilities()["supported_actions"])
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
