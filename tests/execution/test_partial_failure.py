"""部分失败：一条臂失败不影响另一条已完成任务，也不重发已完成任务。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


def dual_tasks() -> list[dict]:
    return [
        helpers.task("task_red", "S1", "D_LEFT", "left"),
        helpers.task("task_green", "S2", "D_RIGHT", "right"),
    ]


class PartialFailureTest(unittest.TestCase):
    def test_one_arm_failure_is_reported_per_task(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "reject", "stage_kind": "gripper_close", "task_id": "task_green",
                 "reason": "mock 注入：右臂夹爪护栏触发"},
            ]}
        )
        try:
            command = helpers.batch_command("cmd_partial", dual_tasks())
            self.assertEqual(adapter.submit(command, 1000)["state"], "accepted")
            final = helpers.run_until_terminal(adapter, clock, "cmd_partial", max_steps=8000)
            results = {item["task_id"]: item for item in final["task_results"]}
            self.assertEqual(final["state"], "failed")
            self.assertEqual(results["task_red"]["state"], "completed")
            self.assertEqual(results["task_green"]["state"], "failed")
            self.assertIn("护栏", results["task_green"]["detail"])

            submissions = adapter.driver.transport().submissions
            green_grasp = [item for item in submissions
                           if item["stage"] == "grasp" and "task_green" in item["task_ids"]]
            self.assertLessEqual(len(green_grasp), 1, "失败任务不得自动重发")
            later_merged = [item for item in submissions
                            if item["stage"] and item["stage"].startswith("joint[")
                            and "仅剩余任务" in item["stage"]]
            for item in later_merged:
                for name in item["named"]:
                    self.assertTrue(name.startswith("left_"),
                                    "已失败任务的臂不应继续被联合目标带动")
        finally:
            adapter.close()

    def test_successful_task_is_not_retried_after_other_fails(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "reject", "stage_kind": "gripper_open", "task_id": "task_green",
                 "name": "release", "reason": "mock 注入：右臂释放受阻"},
            ]}
        )
        try:
            adapter.submit(helpers.batch_command("cmd_no_retry", dual_tasks()), 1000)
            helpers.run_until_terminal(adapter, clock, "cmd_no_retry", max_steps=8000)
            submissions = adapter.driver.transport().submissions
            left_pre = [item for item in submissions
                        if str(item["stage"]).startswith("joint[pre_position")
                        and "task_red" in item["task_ids"]]
            self.assertEqual(len(left_pre), 1, "左臂已完成的阶段不得重发")
        finally:
            adapter.close()

    def test_unknown_stage_freezes_shared_target_stream(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "stall", "stage_kind": "gripper_close", "task_id": "task_green"},
            ]}
        )
        try:
            adapter.submit(helpers.batch_command("cmd_unknown", dual_tasks()), 1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_unknown", max_steps=20000)
            results = {item["task_id"]: item for item in final["task_results"]}
            self.assertEqual(results["task_green"]["state"], "unknown")
            self.assertEqual(results["task_green"]["error_code"], "STAGE_TIMEOUT")
            self.assertEqual(results["task_red"]["state"], "unknown")
            self.assertEqual(results["task_red"]["error_code"], "MOTION_CHANNEL_BLOCKED")
            stages = adapter.driver.transport().submissions
            self.assertFalse(any("lift" in str(stage["stage"]) for stage in stages),
                             "一个夹爪状态未知时，不可继续发联合抬升或另一臂的新目标")
            self.assertEqual(final["state"], "unknown")
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
