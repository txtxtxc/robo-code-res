"""结果未知、账本恢复与重启语义：绝不自动重放。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution.journal import Journal  # noqa: E402

class UnknownRecoveryTest(unittest.TestCase):
    def test_stalled_stage_becomes_unknown_not_completed(self):
        adapter, clock, config = helpers.make_adapter(
            mock={"injections": [
                {"effect": "stall", "stage_kind": "joint", "name": "approach_source",
                 "task_id": "task_a"},
            ]}
        )
        try:
            command = helpers.batch_command(
                "cmd_stall", [helpers.task("task_a", "S1", "D_LEFT", "left")])
            adapter.submit(command, 1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_stall", max_steps=20000)
            self.assertEqual(final["state"], "unknown")
            self.assertEqual(final["task_results"][0]["error_code"], "STAGE_TIMEOUT")
            # 未知结果不允许自动重发
            count = len(adapter.driver.transport().submissions)
            adapter.submit(command, 3000)
            clock.advance(500)
            self.assertEqual(len(adapter.driver.transport().submissions), count)
        finally:
            adapter.close()

    def test_restart_marks_in_flight_unknown_and_blocks_replay(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-restart-")
        journal_path = os.path.join(tmpdir, "journal.jsonl")
        if os.path.isfile(journal_path):
            os.remove(journal_path)
        command = helpers.batch_command(
            "cmd_restart", [helpers.task("task_a", "S1", "D_LEFT", "left")])
        journal = Journal(journal_path, fsync=False)
        journal.reserve_command("cmd_restart", command, 1000, "s_test")
        journal.record_feedback("cmd_restart", {
            "schema_version": "1.1", "command_id": "cmd_restart", "session_id": "s_test",
            "seq": 1, "ts_ms": 1000, "state": "accepted", "error_code": None,
            "detail": "已受理（进程即将异常退出）", "mode": "mock", "safe_for_pickup": None,
            "task_results": [{"task_id": "task_a", "state": "accepted"}],
        })
        journal.close()

        adapter, clock, config = helpers.make_adapter(
            tmpdir, journal={"path": journal_path, "fsync": False,
                             "recover_on_startup": True})
        try:
            recovered = adapter.recovered_commands()
            self.assertEqual(len(recovered), 1)
            self.assertEqual(recovered[0]["command_id"], "cmd_restart")
            self.assertEqual(recovered[0]["state"], "unknown")
            self.assertEqual(recovered[0]["error_code"], "RECOVERED_UNKNOWN")
            feedback = adapter.poll("cmd_restart")
            self.assertEqual(feedback["state"], "unknown")
            self.assertEqual(feedback["error_code"], "RECOVERED_UNKNOWN")
            duplicate = adapter.submit(command, 5000)
            self.assertEqual(duplicate["state"], "unknown")
            self.assertIn("不重复执行", duplicate["detail"])
            self.assertEqual(len(adapter.driver.transport().submissions), 0,
                             "重启后禁止自动重放物理动作")
        finally:
            adapter.close()

    def test_unknown_command_is_not_treated_as_success(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            feedback = adapter.poll("cmd_never_submitted")
            self.assertEqual(feedback["state"], "unknown")
            self.assertEqual(feedback["error_code"], "COMMAND_UNKNOWN")
            self.assertIsNone(feedback["safe_for_pickup"])
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
