"""停止：支持时取消；不支持时 STOP_UNSUPPORTED，绝不伪造“已停稳”。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


class StopTest(unittest.TestCase):
    def test_stop_supported_cancels_remaining_stages(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            tasks = [
                helpers.task("task_red", "S1", "D_LEFT", "left"),
                helpers.task("task_green", "S2", "D_RIGHT", "right"),
            ]
            adapter.submit(helpers.batch_command("cmd_stop", tasks), 1000)
            clock.advance(100)
            clock.advance(100)
            feedback = adapter.request_stop("cmd_stop")
            self.assertIsNone(feedback["error_code"])
            self.assertIn("不保证立即机械停住", feedback["detail"])
            self.assertNotIn("急停成功", feedback["detail"])
            final = helpers.run_until_terminal(adapter, clock, "cmd_stop", max_steps=4000)
            self.assertEqual(final["state"], "cancelled")
            self.assertTrue(all(item["state"] == "cancelled"
                                for item in final["task_results"]))
            self.assertFalse(adapter.driver.armed, "stop 之后必须解除 arm")
        finally:
            adapter.close()

    def test_stop_unsupported_is_reported_not_faked(self):
        adapter, clock, config = helpers.make_adapter(mock={"stop_unsupported": True})
        try:
            caps = adapter.capabilities()
            self.assertFalse(caps["supports_stop"])
            adapter.submit(helpers.batch_command(
                "cmd_no_stop", [helpers.task("task_a", "S1", "D_LEFT", "left")]), 1000)
            clock.advance(100)
            count = len(adapter.driver.transport().submissions)
            feedback = adapter.request_stop("cmd_no_stop")
            self.assertEqual(feedback["error_code"], "STOP_UNSUPPORTED")
            self.assertIn("现场", feedback["detail"])
            final = helpers.run_until_terminal(adapter, clock, "cmd_no_stop", max_steps=4000)
            self.assertIn(final["state"], ("unknown", "cancelled"))
            self.assertEqual(len(adapter.driver.transport().submissions), count,
                             "机械停止失败仍须取消软件后续派发，不得主动继续整套动作")
            self.assertIn("机械状态", feedback["detail"])
        finally:
            adapter.close()

    def test_stop_unknown_command_does_not_invent_result(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            feedback = adapter.request_stop("cmd_not_here")
            self.assertEqual(feedback["state"], "unknown")
            self.assertEqual(feedback["error_code"], "COMMAND_UNKNOWN")
        finally:
            adapter.close()

    def test_after_stop_no_auto_rearm(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            adapter.submit(helpers.batch_command(
                "cmd_first", [helpers.task("task_a", "S1", "D_LEFT", "left")]), 1000)
            clock.advance(100)
            adapter.request_stop("cmd_first")
            helpers.run_until_terminal(adapter, clock, "cmd_first", max_steps=4000)
            count = len(adapter.driver.transport().submissions)
            adapter.submit(helpers.batch_command(
                "cmd_second", [helpers.task("task_b", "S2", "D_RIGHT", "right")]), 3000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_second", max_steps=4000)
            self.assertIn(final["state"], ("failed", "unknown"))
            self.assertEqual(final["task_results"][0]["error_code"], "NOT_ARMED")
            self.assertEqual(len(adapter.driver.transport().submissions), count,
                             "stop 之后不得自动重新 arm 并继续动作")
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
