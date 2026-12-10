"""协议版本严格区分：1.0 与 1.1 不混用，不同代语义直接拒绝。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


class VersionTest(unittest.TestCase):
    def test_1_0_command_in_1_1_config_is_rejected(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.legacy_command("cmd_mix", version="1.0")
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "PROTOCOL_VERSION_MISMATCH")
        finally:
            adapter.close()

    def test_1_1_fields_in_1_0_config_are_rejected(self):
        adapter, clock, config = helpers.make_adapter(protocol_version="1.0")
        try:
            command = helpers.batch_command(
                "cmd_new", [helpers.task("task_a", "S1", "D_LEFT", "left")])
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "PROTOCOL_VERSION_MISMATCH")

            legacy = helpers.legacy_command("cmd_legacy_ok", version="1.0")
            legacy["plan_id"] = "plan_leak"
            feedback2 = adapter.submit(legacy, 2000)
            self.assertEqual(feedback2["error_code"], "PROTOCOL_VERSION_MISMATCH")
        finally:
            adapter.close()

    def test_legacy_command_still_works_in_1_1(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.legacy_command("cmd_old_ok", version="1.1")
            self.assertNotIn("tasks", command)
            accepted = adapter.submit(command, 1000)
            self.assertEqual(accepted["state"], "accepted", accepted)
            final = helpers.run_until_terminal(adapter, clock, "cmd_old_ok", max_steps=8000)
            self.assertEqual(final["state"], "completed")
            self.assertEqual(len(final.get("task_results") or []), 1,
                             "1.1 下的旧 action 仍需逐任务反馈")
        finally:
            adapter.close()

    def test_execute_task_must_have_exactly_one_task(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.batch_command(
                "cmd_two", [helpers.task("t1", "S1", "D_LEFT", "left"),
                            helpers.task("t2", "S2", "D_RIGHT", "right")])
            command["action"] = "execute_task"
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "INVALID_COMMAND")
            self.assertIn("恰好一个", feedback["detail"])
        finally:
            adapter.close()

    def test_new_action_cannot_carry_old_targets(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.batch_command(
                "cmd_targets", [helpers.task("t1", "S1", "D_LEFT", "left")])
            command["targets"] = [{"item_id": "cup", "source_id": "S1",
                                   "drop_id": "D_LEFT", "quantity": 1}]
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["error_code"], "INVALID_COMMAND")
        finally:
            adapter.close()

    def test_legacy_action_with_tasks_is_rejected(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            command = helpers.legacy_command("cmd_leak", version="1.1")
            command["tasks"] = [helpers.task("t1", "S1", "D_LEFT", "left")]
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["error_code"], "INVALID_COMMAND")
            self.assertIn("tasks", feedback["detail"])
        finally:
            adapter.close()

    def test_unsupported_actions(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            for action in ("point", "return_ready"):
                command = helpers.legacy_command(f"cmd_{action}", action=action, version="1.1")
                feedback = adapter.submit(command, 1000)
                self.assertEqual(feedback["state"], "rejected")
                self.assertEqual(feedback["error_code"], "UNSUPPORTED_ACTION")
                self.assertIn("不支持", feedback["detail"])
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
