"""审计回归：修复过的问题逐个钉住，防止再犯。"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import coordinated_motion as cm  # noqa: E402
from zhike.execution import selfcheck  # noqa: E402
from zhike.execution.drivers import create_driver  # noqa: E402
from zhike.execution.drivers.mcp import McpDriver  # noqa: E402
from zhike.execution.errors import InvalidCommand  # noqa: E402


class _StubTransport:
    """最小只读+夹爪 stub，用于验证参数与超时行为。"""

    def __init__(self, progress: float = 1.0):
        self.calls: list[tuple[str, dict]] = []
        self.progress = progress

    def call(self, name, arguments, timeout_s=None, stage=None):
        self.calls.append((name, dict(arguments)))
        if name == "close_gripper":
            return {"ok": True, "data": {"status": {"accepted": True}},
                    "images": [], "raw_content": [], "error": None}
        if name == "get_gripper_state":
            return {"ok": True, "data": {"command": {"left": {
                "phase": "contact", "held": True, "opening_m": 0.012,
                "contact_gap_m": 0.024, "aborted": None}}},
                "images": [], "raw_content": [], "error": None}
        if name == "get_status":
            return {"ok": True, "data": {"status": {
                "armed": True, "stopped": False, "planning": {},
                "downstream": {"available": True, "state": "RUNNING", "authorized": True},
                "last_plan_error": None,
                "plan": {"progress": self.progress, "remaining_s": 1.0}}},
                "images": [], "raw_content": [], "error": None}
        if name == "get_joint_state":
            return {"ok": True, "data": {"names": ["left_elbow_pitch"],
                    "positions": [0.0], "age_s": 0.01}}
        return {"ok": True, "data": {"ok": True}, "images": [], "raw_content": [],
                "error": None}


class GripperArgumentTest(unittest.TestCase):
    def test_close_gripper_defaults_to_zero_not_negative(self):
        transport = _StubTransport()
        outcome = cm.execute_stage(transport, helpers.ManualClock(), {
            "kind": "gripper_close", "arms": ["left"], "timeout_s": 5.0,
            "expect": {"phase": ["contact"], "held": True},
        })
        self.assertEqual(outcome["state"], "completed")
        args = [arguments for name, arguments in transport.calls
                if name == "close_gripper"][0]
        self.assertEqual(args["min_opening_m"], 0.0)

    def test_negative_min_opening_is_rejected(self):
        transport = _StubTransport()
        with self.assertRaises(InvalidCommand):
            cm.execute_stage(transport, helpers.ManualClock(), {
                "kind": "gripper_close", "arms": ["left"], "timeout_s": 5.0,
                "min_opening_m": -0.5,
            })


class ClockStallTest(unittest.TestCase):
    def test_manual_clock_that_never_advances_does_not_hang(self):
        transport = _StubTransport(progress=0.1)
        clock = helpers.ManualClock(real_timeout_ms=30)
        started = time.time()
        outcome = cm.poll_stage(
            transport, clock,
            {"kind": "joint", "arms": ["left"], "named": {"left_elbow_pitch": 0.1},
             "timeout_s": 20.0, "poll_ms": 10},
            clock.now_ms(),
        )
        elapsed = time.time() - started
        self.assertEqual(outcome["state"], "unknown")
        self.assertEqual(outcome["error_code"], "STAGE_TIMEOUT")
        self.assertIn("注入时钟", outcome["detail"])
        self.assertLess(elapsed, 3.0, "必须快速返回，不能静默死循环")


class DriverAliasTest(unittest.TestCase):
    def test_real_mode_alias_creates_mcp_driver(self):
        driver = create_driver({"mode": "real", "gateway": object()})
        self.assertIsInstance(driver, McpDriver)
        self.assertEqual(driver.mode, "real")

    def test_driver_key_wins_over_mode(self):
        driver = create_driver({"driver": "mock", "mode": "real"})
        self.assertEqual(driver.mode, "mock")


class SubmitValueErrorTest(unittest.TestCase):
    def test_bad_profile_resources_become_rejected_not_crash(self):
        bad_profile = {
            "profile_id": "bad.profile",
            "skill": "deliver",
            "protocol_version": "1.1",
            "validated": True,
            "simulated": True,
            "applies_to": {"actions": ["transfer_one"]},
            "default_arm": "left",
            "requires": {"routes": True, "calibration": False},
            "stages": [{
                "name": "approach", "kind": "joint", "arms": ["{arm}"],
                "named": {"{arm}_elbow_pitch": 0.2},
                "resources": ["bogus:xx"],
                "timeout_s": 5.0,
            }],
        }
        adapter, clock, config = helpers.make_adapter(skills={
            "profiles": {"bad.profile": bad_profile},
            "default_transfer_profile": "bad.profile",
        })
        try:
            command = helpers.legacy_command("cmd_bad_profile", version="1.1",
                                             grasp_profile=None)
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "INVALID_COMMAND")
            self.assertIn("配置/技能数据非法", feedback["detail"])
            self.assertEqual(adapter.driver.transport().submissions, [])
        finally:
            adapter.close()


class CapabilitiesShapeTest(unittest.TestCase):
    def test_1_0_capabilities_do_not_leak_notes(self):
        adapter, clock, config = helpers.make_adapter(protocol_version="1.0")
        try:
            caps = adapter.capabilities()
            self.assertEqual(caps["schema_version"], "1.0")
            self.assertNotIn("notes", caps, "1.0 消息不能带 1.1 才有的字段")
        finally:
            adapter.close()


class SelfcheckGuardTest(unittest.TestCase):
    def test_non_mock_mode_is_refused(self):
        with self.assertRaises(ValueError):
            selfcheck.run_selfcheck({"mode": "mcp", "driver": "mcp",
                                     "protocol_version": "1.1",
                                     "skills": {"profiles": {}}})

    def test_cli_reports_refusal_without_traceback(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-audit-")
        path = os.path.join(tmpdir, "config.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write('{"mode": "mcp", "driver": "mcp",'
                         ' "protocol_version": "1.1", "skills": {"profiles": {}}}')
        code = selfcheck.main(["--config", path])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
