"""批处理：双臂联合目标、资源冲突、串行降级与逐任务状态。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


def dual_tasks(profile: str = "transfer_one.isolated.mock") -> list[dict]:
    return [
        helpers.task("task_red", "S1", "D_LEFT", "left", profile=profile),
        helpers.task("task_green", "S2", "D_RIGHT", "right", profile=profile),
    ]


class BatchTest(unittest.TestCase):
    def test_dual_arm_batch_uses_one_merged_joint_target(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.batch_command("cmd_dual", dual_tasks())
            accepted = adapter.submit(command, 1000)
            self.assertEqual(accepted["state"], "accepted", accepted)
            self.assertIn("联合关节目标流", accepted["detail"])
            final = helpers.run_until_terminal(adapter, clock, "cmd_dual")
            self.assertEqual(final["state"], "completed", final)
            results = {item["task_id"]: item for item in final["task_results"]}
            self.assertEqual(results["task_red"]["state"], "completed")
            self.assertEqual(results["task_green"]["state"], "completed")
            submissions = adapter.driver.transport().submissions
            merged = [item for item in submissions
                      if len({arm for arm in item["arms"] if arm}) == 2]
            self.assertGreaterEqual(len(merged), 1, "双臂必须由一次联合目标承载")
            for item in submissions:
                if item.get("named"):
                    self.assertEqual(item["tool"], "move_joints_linear")
        finally:
            adapter.close()

    def test_shared_drop_is_resource_conflict(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            tasks = [
                helpers.task("task_water_a", "S3", "D_CENTER", "left",
                             profile="transfer_one.mock"),
                helpers.task("task_water_b", "S3", "D_CENTER", "right",
                             profile="transfer_one.mock"),
            ]
            feedback = adapter.submit(helpers.batch_command("cmd_shared", tasks), 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "RESOURCE_CONFLICT")
            self.assertIn("zone:shared", feedback["detail"])
            self.assertEqual(len(adapter.driver.transport().submissions), 0)
        finally:
            adapter.close()

    def test_serialize_policy_degrades_instead_of_rejecting(self):
        adapter, clock, config = helpers.make_adapter(
            batch={"conflict_policy": "serialize"}
        )
        try:
            tasks = [
                helpers.task("task_water_a", "S3", "D_CENTER", "left",
                             profile="transfer_one.mock"),
                helpers.task("task_water_b", "S3", "D_CENTER", "right",
                             profile="transfer_one.mock"),
            ]
            accepted = adapter.submit(helpers.batch_command("cmd_serial", tasks), 1000)
            self.assertEqual(accepted["state"], "accepted", accepted)
            self.assertIn("串行", accepted["detail"])
            final = helpers.run_until_terminal(adapter, clock, "cmd_serial", max_steps=8000)
            self.assertEqual(final["state"], "completed", final)
        finally:
            adapter.close()

    def test_batch_over_max_parallel_is_rejected(self):
        adapter, clock, config = helpers.make_adapter(
            capabilities={"max_parallel_tasks": 1, "supports_dual_transfer": True}
        )
        try:
            feedback = adapter.submit(
                helpers.batch_command("cmd_three", dual_tasks() + [
                    helpers.task("task_water", "S3", "D_CENTER", "left",
                                 profile="transfer_one.mock")
                ]), 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "CAPABILITY_UNSUPPORTED")
        finally:
            adapter.close()

    def test_single_execute_task(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.batch_command(
                "cmd_single", [helpers.task("task_only", "S1", "D_LEFT", "left")],
                plan_id="plan_single",
            )
            self.assertEqual(command["action"], "execute_task")
            self.assertEqual(adapter.submit(command, 1000)["state"], "accepted")
            final = helpers.run_until_terminal(adapter, clock, "cmd_single")
            self.assertEqual(final["state"], "completed")
            self.assertEqual(len(final["task_results"]), 1)
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
