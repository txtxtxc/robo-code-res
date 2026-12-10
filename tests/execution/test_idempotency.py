"""幂等：同 ID 同内容只执行一次；同 ID 不同内容拒绝。"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402


class IdempotencyTest(unittest.TestCase):
    def setUp(self):
        self.adapter, self.clock, self.config = helpers.make_adapter()
        self.command = helpers.batch_command(
            "cmd_idem", [helpers.task("task_a", "S1", "D_LEFT", "left")]
        )

    def tearDown(self):
        self.adapter.close()

    def _submissions(self) -> int:
        return len(self.adapter.driver.transport().submissions)

    def test_same_content_is_not_executed_twice(self):
        first = self.adapter.submit(self.command, 1000)
        self.assertEqual(first["state"], "accepted")
        final = helpers.run_until_terminal(self.adapter, self.clock, "cmd_idem")
        self.assertEqual(final["state"], "completed")
        count = self._submissions()
        self.assertGreater(count, 0)

        second = self.adapter.submit(dict(self.command), 2000)
        self.assertIn(second["state"], ("completed", "accepted"))
        self.assertIn("重复命令", second["detail"])
        self.clock.advance(500)
        self.assertEqual(self._submissions(), count, "重复命令不得产生第二次物理执行")

    def test_different_content_same_id_is_rejected(self):
        self.adapter.submit(self.command, 1000)
        helpers.run_until_terminal(self.adapter, self.clock, "cmd_idem")
        changed = dict(self.command)
        changed["tasks"] = [helpers.task("task_a", "S2", "D_RIGHT", "right")]
        feedback = self.adapter.submit(changed, 2000)
        self.assertEqual(feedback["state"], "rejected")
        self.assertEqual(feedback["error_code"], "COMMAND_CONFLICT")
        self.assertIn("COMMAND_CONFLICT", feedback["detail"])

    def test_journal_records_intent_before_execution(self):
        self.adapter.submit(self.command, 1000)
        with open(self.config["journal"]["path"], "r", encoding="utf-8") as handle:
            events = [json.loads(line) for line in handle if line.strip()]
        reserves = [event for event in events if event["type"] == "reserve"]
        self.assertEqual(len(reserves), 1)
        self.assertEqual(reserves[0]["command_id"], "cmd_idem")
        self.assertIn("payload", reserves[0])
        self.assertTrue(reserves[0]["content_sha256"])


if __name__ == "__main__":
    unittest.main()
