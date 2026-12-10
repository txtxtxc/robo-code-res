"""盲区测试：organizer 委托、pose_global、gripper_set、账本状态、demo CLI。"""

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

from zhike.execution import demo  # noqa: E402
from zhike.execution.journal import Journal  # noqa: E402


class FakeGateway:
    def __init__(self):
        self.calls: list[str] = []
        self.closed = False
        self.armed = False

    def list_tools(self):
        from zhike.execution.drivers.mcp import REQUIRED_TOOLS

        return [{"name": name} for name in REQUIRED_TOOLS]

    def call_tool(self, name, arguments, timeout_s=None):
        self.calls.append(name)
        if name == "capabilities":
            return {"ok": True, "data": {
                "available_modes": ["joints"], "pose_frame": "world_root",
                "armed": self.armed, "interfaces": ["move_joints_linear"],
                "planning": {"state": "unavailable", "detail": "no planner"},
                "cameras": {"service_available": False, "detail": "down"},
                "tools": [item["name"] for item in self.list_tools()],
            }}
        if name == "arm":
            self.armed = arguments.get("confirm") is True
            if not self.armed:
                return {"ok": False,
                        "data": {"ok": False, "reason": "requires confirm=true"},
                        "images": [], "raw_content": [], "error": None}
            return {"ok": True, "data": {"armed": True}}
        if name == "stop":
            self.armed = False
            return {"ok": True, "data": {"detail": "stub stop"}}
        if name == "disarm":
            self.armed = False
            return {"ok": True, "data": {"detail": "stub disarm"}}
        return {"ok": True, "data": {"status": {"armed": self.armed}}}

    def close(self):
        self.closed = True


class OrganizerDelegationTest(unittest.TestCase):
    def _driver(self):
        from zhike.execution.drivers.organizer import OrganizerDriver

        gateway = FakeGateway()
        config = helpers.example_config()
        config["driver"] = "organizer"
        config["mode"] = "real"
        return OrganizerDriver(config, helpers.ManualClock(), gateway=gateway), gateway

    def test_delegates_capabilities_and_lifecycle(self):
        driver, gateway = self._driver()
        try:
            caps = driver.get_capabilities()
            self.assertEqual(caps["adapter"], "organizer")
            self.assertEqual(caps["mode"], "real")
            self.assertIn("stop", caps["tools"])

            denied = driver.arm(False)
            self.assertFalse(denied["ok"])
            self.assertEqual(denied["error_code"], "NOT_ARMED")

            allowed = driver.arm(True)
            self.assertTrue(allowed["ok"])
            self.assertTrue(driver.armed)

            stopped = driver.stop("cmd", 0)
            self.assertTrue(stopped["ok"])
            self.assertFalse(driver.armed)
            self.assertIn("stop", gateway.calls)
        finally:
            driver.close()
        self.assertTrue(gateway.closed)


class PoseGlobalStageTest(unittest.TestCase):
    def test_pose_global_completes_when_planner_ready(self):
        adapter, clock, config = helpers.make_adapter(
            skills={"profiles": {"pose.global.test": self._profile()},
                    "default_transfer_profile": "pose.global.test"},
            mock={"planner_available": True},
        )
        try:
            feedback = adapter.submit(
                helpers.legacy_command("cmd_pg_ok", version="1.1", grasp_profile=None),
                1000)
            self.assertEqual(feedback["state"], "accepted", feedback)
            final = helpers.run_until_terminal(adapter, clock, "cmd_pg_ok",
                                               max_steps=2000)
            self.assertEqual(final["state"], "completed", final)
        finally:
            adapter.close()

    def test_pose_global_fails_when_planner_unavailable(self):
        adapter, clock, config = helpers.make_adapter(
            skills={"profiles": {"pose.global.test": self._profile()},
                    "default_transfer_profile": "pose.global.test"},
            mock={"planner_available": False},
        )
        try:
            adapter.submit(
                helpers.legacy_command("cmd_pg_fail", version="1.1", grasp_profile=None),
                1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_pg_fail",
                                               max_steps=2000)
            self.assertEqual(final["state"], "failed", final)
            self.assertEqual(final["task_results"][0]["error_code"], "PLAN_FAILED")
        finally:
            adapter.close()

    @staticmethod
    def _profile() -> dict:
        return {
            "profile_id": "pose.global.test",
            "skill": "deliver",
            "protocol_version": "1.1",
            "validated": True,
            "simulated": True,
            "applies_to": {"actions": ["transfer_one"]},
            "default_arm": "left",
            "requires": {"routes": False, "calibration": False},
            "stages": [
                {"name": "global_move", "kind": "pose_global", "arms": ["left"],
                 "pose": {"x": 0.33, "y": 0.05, "z": 0.2},
                 "speed_scale": 0.2, "timeout_s": 5.0, "sim_duration_ms": 100,
                 "resources": ["arm:left"]},
            ],
        }


class GripperSetStageTest(unittest.TestCase):
    def test_gripper_set_stage_runs(self):
        profile = {
            "profile_id": "gripper.set.test",
            "skill": "deliver",
            "protocol_version": "1.1",
            "validated": True,
            "simulated": True,
            "applies_to": {"actions": ["transfer_one"]},
            "default_arm": "left",
            "requires": {"routes": False, "calibration": False},
            "stages": [
                {"name": "preopen", "kind": "gripper_set", "arms": ["left"],
                 "opening_m": 0.03, "timeout_s": 5.0, "sim_duration_ms": 100,
                 "resources": ["arm:left"]},
            ],
        }
        adapter, clock, config = helpers.make_adapter(
            skills={"profiles": {"gripper.set.test": profile},
                    "default_transfer_profile": "gripper.set.test"},
        )
        try:
            adapter.submit(helpers.legacy_command("cmd_set", version="1.1",
                                                  grasp_profile=None), 1000)
            final = helpers.run_until_terminal(adapter, clock, "cmd_set",
                                               max_steps=2000)
            self.assertEqual(final["state"], "completed", final)
            tools = [item["tool"] for item in adapter.driver.transport().submissions]
            self.assertIn("set_gripper", tools)
        finally:
            adapter.close()


class JournalStateTest(unittest.TestCase):
    def test_is_terminal_transitions(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-journal-state-")
        journal = Journal(os.path.join(tmpdir, "j.jsonl"), fsync=False)
        journal.reserve_command("cmd_1", {"a": 1}, 1000, "s")
        self.assertFalse(journal.is_terminal("cmd_1"))
        journal.record_state("cmd_1", "completed", "done", None, [], 1)
        self.assertTrue(journal.is_terminal("cmd_1"))
        self.assertEqual(journal.get("cmd_1")["state"], "completed")

    def test_conflict_on_changed_payload(self):
        from zhike.execution.errors import CommandConflict

        tmpdir = tempfile.mkdtemp(prefix="zhike-journal-conflict-")
        journal = Journal(os.path.join(tmpdir, "j.jsonl"), fsync=False)
        journal.reserve_command("cmd_2", {"a": 1}, 1000, "s")
        with self.assertRaises(CommandConflict):
            journal.reserve_command("cmd_2", {"a": 2}, 2000, "s")


class DemoCliTest(unittest.TestCase):
    def _run(self, scenario: str) -> int:
        tmpdir = tempfile.mkdtemp(prefix="zhike-demo-cli-")
        journal = os.path.join(tmpdir, "journal.jsonl")
        return demo.main(["--mode", "mock", "--scenario", scenario,
                          "--journal", journal, "--max-steps", "800"])

    def test_stop_scenario(self):
        self.assertEqual(self._run("stop"), 0)

    def test_legacy_scenario(self):
        self.assertEqual(self._run("legacy"), 0)


if __name__ == "__main__":
    unittest.main()
