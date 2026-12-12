"""组装技能 cap_bottle：能力未验证时明确不支持，模拟失败不冒充拧紧成功。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import skills as skill_mod  # noqa: E402
from zhike.execution.errors import SkillProfileUnvalidated  # noqa: E402


def cap_task(task_id: str = "task_cap") -> dict:
    return helpers.task(task_id, "S1", None, "left", profile="cap_bottle.mock",
                        action="cap_bottle", target_id="bottle_01",
                        partner_target_id="cap_01")


class CapBottleTest(unittest.TestCase):
    def test_disabled_capability_is_rejected_before_any_motion(self):
        adapter, clock, config = helpers.make_adapter(
            capabilities={"supports_cap_bottle": False})
        try:
            self.assertFalse(adapter.capabilities()["supports_cap_bottle"])
            feedback = adapter.submit(helpers.batch_command("cmd_cap", [cap_task()]), 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "CAPABILITY_UNSUPPORTED")
            self.assertEqual(len(adapter.driver.transport().submissions), 0)
        finally:
            adapter.close()

    def test_simulated_profile_cannot_be_used_on_real_robot(self):
        config = helpers.example_config()
        profile = skill_mod.load_skill_profile("cap_bottle.mock", config)
        caps = {"mode": "real", "supported_actions": ["cap_bottle"],
                "supports_cap_bottle": True, "routes": [],
                "supports_dual_transfer": False}
        with self.assertRaises(SkillProfileUnvalidated):
            skill_mod.validate_preconditions(cap_task(), profile, caps, config, mode="real")

    def test_cap_bottle_task_needs_target_id(self):
        config = helpers.example_config()
        profile = skill_mod.load_skill_profile("cap_bottle.mock", config)
        caps = {"mode": "mock", "supported_actions": ["cap_bottle"],
                "supports_cap_bottle": True, "routes": []}
        task = cap_task()
        task["target_id"] = None
        with self.assertRaises(Exception) as ctx:
            skill_mod.validate_preconditions(task, profile, caps, config, mode="mock")
        self.assertIn("target_id", str(ctx.exception))

    def test_mock_cap_bottle_runs_staged_skill(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            accepted = adapter.submit(helpers.batch_command("cmd_cap", [cap_task()]), 1000)
            self.assertEqual(accepted["state"], "accepted", accepted)
            final = helpers.run_until_terminal(adapter, clock, "cmd_cap", max_steps=8000)
            self.assertEqual(final["state"], "completed", final)
            self.assertIn("不代表物品或组装已核验",
                          final["task_results"][0]["detail"])
            names = [item["stage"] for item in adapter.driver.transport().submissions]
            self.assertIn("regrip_cap", [item for item in names])
            self.assertGreaterEqual(len(names), 5, "拧盖必须分阶段，不能一步到位")
        finally:
            adapter.close()

    def test_gripper_guard_failure_reports_failed_not_verified(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "abort", "stage_kind": "gripper_close", "task_id": "task_cap",
                 "name": "grip_cap", "reason": "effort over cap"},
            ]}
        )
        try:
            adapter.submit(helpers.batch_command("cmd_cap", [cap_task()]), 1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_cap", max_steps=8000)
            self.assertEqual(final["state"], "failed")
            self.assertEqual(final["task_results"][0]["error_code"], "GRASP_ABORTED")
            self.assertNotIn("verified", final["detail"])
        finally:
            adapter.close()

    def test_empty_grasp_is_failure_not_success(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "empty", "stage_kind": "gripper_close", "task_id": "task_cap",
                 "name": "grip_cap"},
            ]}
        )
        try:
            adapter.submit(helpers.batch_command("cmd_cap", [cap_task()]), 1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_cap", max_steps=8000)
            self.assertEqual(final["state"], "failed")
            self.assertEqual(final["task_results"][0]["error_code"], "GRASP_EMPTY")
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
