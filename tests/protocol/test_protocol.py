"""txc 公共协议：与 la 的 fixture、资源命名、执行闭环交叉核对。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from zhike import protocol  # noqa: E402
from zhike.execution import resources as la_resources  # noqa: E402

FIXTURES = os.path.join(REPO, "zhike", "execution", "examples", "integration")


def fixture(name):
    with open(os.path.join(FIXTURES, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


class BuildTest(unittest.TestCase):
    def test_command_passes_validation(self):
        from zhike.orchestration.mock_run import build_command
        message = build_command()
        self.assertEqual(protocol.validate_message(message), {"ok": True, "errors": []})

    def test_resources_match_execution_contract(self):
        step = protocol.task_step(task_id="t1", action="transfer_one", arm="both",
                                 source_id="S1", drop_id="D_LEFT", target_id="cup_01",
                                 skill_profile="transfer_one.isolated.mock")
        for name in step["resources"]:
            self.assertTrue(la_resources.is_valid_resource(name), name)
        self.assertEqual(step["resources"], la_resources.normalize_resources(
            step["resources"]))

    def test_capabilities_default_closed(self):
        caps = protocol.capabilities()
        for key in ("supports_dual_transfer", "supports_cap_bottle",
                    "supports_bimanual_grasp", "supports_hand_over"):
            self.assertFalse(caps[key], key)
        self.assertEqual(caps["max_parallel_tasks"], 1)

    def test_canonical_json_is_stable(self):
        one = protocol.command(action="execute_task", command_id="c", session_id="s",
                               order_version=0, created_at_ms=1)
        other = dict(reversed(list(one.items())))
        self.assertEqual(protocol.canonical_json(one), protocol.canonical_json(other))


class ValidationTest(unittest.TestCase):
    def test_la_fixtures_validate(self):
        for name in ("cmd_red_green_1_1.json", "cmd_cap_bottle_1_1.json",
                     "cmd_red_green_1_0.json"):
            self.assertEqual(protocol.validate_message(fixture(name))["ok"], True, name)

    def test_version_mixing_rejected(self):
        message = fixture("cmd_red_green_1_0.json")
        message["plan_id"] = "plan_x"
        checked = protocol.validate_message(message)
        self.assertFalse(checked["ok"])
        self.assertTrue(any("1.0" in err for err in checked["errors"]))

    def test_execute_task_requires_single_task(self):
        from zhike.orchestration.mock_run import build_command
        message = build_command()
        message["action"] = "execute_task"
        checked = protocol.validate_message(message)
        self.assertFalse(checked["ok"])
        self.assertIn("execute_task 必须恰好一个 task", checked["errors"])

    def test_unknown_action_rejected(self):
        from zhike.orchestration.mock_run import build_command
        message = build_command()
        message["action"] = "wave_hand"
        self.assertFalse(protocol.validate_message(message)["ok"])

    def test_proposed_actions_reported_as_pending(self):
        from zhike.orchestration.mock_run import build_command
        message = build_command()
        message["tasks"][0]["action"] = "hand_over"
        checked = protocol.validate_message(message)
        self.assertFalse(checked["ok"])
        self.assertTrue(any("Issue A" in err for err in checked["errors"]), checked["errors"])

    def test_bad_resource_name_rejected(self):
        from zhike.orchestration.mock_run import build_command
        message = build_command()
        message["tasks"][0]["resources"] = ["arm:left_arm"]
        self.assertFalse(protocol.validate_message(message)["ok"])


class HealthSnapshotTest(unittest.TestCase):
    def test_alerts_are_advisory_only(self):
        raw = {"mode": "mock", "alerts": [{"code": "progress_stall"}, {"code": "depth"}]}
        snapshot = protocol.health_snapshot(raw, ts_ms=5, state="running")
        self.assertTrue(snapshot["advisory_only"])
        self.assertEqual([alert["advisory_only"] for alert in snapshot["alerts"]],
                         [True, True])
        self.assertEqual(snapshot["mode"], "mock")

    def test_goal_binding_has_no_execution_authority(self):
        step = {"task_id": "t1", "arm": "left", "source_id": "S1", "drop_id": "D_LEFT",
                "item_id": "water"}
        bound = protocol.goal_from_task("cmd_1", step, goal={"quantity": 1})
        self.assertFalse(bound["execution_authorized"])
        self.assertEqual(bound["command_id"], "cmd_1")


class MockPipelineTest(unittest.TestCase):
    def test_protocol_command_completes_on_mock_adapter(self):
        from zhike.orchestration import mock_run
        with tempfile.TemporaryDirectory(prefix="zhike-orch-") as tmp:
            report = mock_run.run(journal_path=os.path.join(tmp, "journal.jsonl"), show=False)
        self.assertEqual(report["submitted_state"], "accepted")
        self.assertEqual(report["final_state"], "completed")
        self.assertEqual([item["state"] for item in report["task_results"]],
                         ["completed", "completed"])
        self.assertIn("running", [step["state"] for step in report["state_trace"]])
        gaps = {item["id"]: item["status"] for item in report["probe"]["gaps"]}
        self.assertEqual(gaps.get("depth"), "block")

    def test_fixture_and_protocol_commands_are_equivalent(self):
        from zhike.orchestration import mock_run
        shape = lambda message: sorted((step["action"], step["arm"], step["source_id"],
                                       step["drop_id"], step["skill_profile"])
                                       for step in message["tasks"])
        with tempfile.TemporaryDirectory(prefix="zhike-orch-") as tmp:
            built = mock_run.build_command()
            self.assertEqual(shape(built), shape(fixture("cmd_red_green_1_1.json")))
            report = mock_run.run(journal_path=os.path.join(tmp, "a.jsonl"), show=False)
        self.assertEqual(report["final_state"], "completed")


if __name__ == "__main__":
    unittest.main()
