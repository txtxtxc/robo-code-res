"""MCP 驱动路径：只读探测、工具发现、网关错误保留、真机模式走同一条阶段流。

这里用 FakeGateway 替代 txc 的真实网关，只验证 la 侧的协议与语义，不证明真机可用。
"""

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

from zhike.execution import RobotAdapter  # noqa: E402
from zhike.execution.drivers import create_driver  # noqa: E402
from zhike.execution.drivers.mcp import REQUIRED_TOOLS, McpDriver  # noqa: E402

CAPABILITIES_DATA = {
    "rate_hz": 30,
    "available_modes": ["joints", "pose"],
    "pose_frame": "world_root",
    "armed": True,
    "interfaces": ["move_joints_linear", "move_pose_linear", "pose_global"],
    "planning": {"backend": "moveit2", "state": "ready", "ready": True,
                 "detail": "", "checked_at": 0},
    "cameras": {"head": {"available": True}, "service_available": True, "detail": None},
    "tools": ["capabilities", "get_status", "move_joints_linear"],
}


class FakeGateway:
    """按官方工具语义返回结果；记录每次调用，供断言。"""

    def __init__(self, tools=None, reject_motion: str | None = None):
        self.tools = list(tools or REQUIRED_TOOLS)
        self.calls: list[dict] = []
        self.closed = False
        self.armed = True
        self.gripper_phase = {"left": "idle", "right": "idle"}
        self.reject_motion = reject_motion
        self.joints = {"left_elbow_pitch": 0.0, "right_elbow_pitch": 0.0}

    def list_tools(self):
        return [{"name": name} for name in self.tools]

    def call_tool(self, name, arguments, timeout_s=None):
        self.calls.append({"name": name, "arguments": dict(arguments), "timeout_s": timeout_s})
        if name == "capabilities":
            return {"ok": True, "data": dict(CAPABILITIES_DATA, armed=self.armed)}
        if name == "get_status":
            return {"ok": True, "data": {"status": {
                "armed": self.armed, "stopped": False, "mode": "joints", "planning": {},
                "last_plan_error": None,
                "plan": {"progress": 1.0, "remaining_s": 0.0},
                "downstream": {"available": True, "state": "RUNNING", "authorized": self.armed},
            }}}
        if name == "get_joint_state":
            return {"ok": True, "data": {"names": list(self.joints),
                    "positions": list(self.joints.values()), "age_s": 0.01}}
        if name == "get_gripper_state":
            command = {}
            for arm in ("left", "right"):
                phase = self.gripper_phase[arm]
                command[arm] = {
                    "mode": "contact", "phase": phase if phase != "idle" else "done",
                    "target_m": 0.0, "commanded_m": 0.012, "measured_m": 0.012,
                    "effort": 0.08, "contact_m": 0.012, "contact_gap_m": 0.024,
                    "contact_cause": "no-follow",
                    "held": phase == "contact", "preload_released": False, "aborted": None,
                }
            return {"ok": True, "data": {"travel_m": 0.047, "command": command,
                                         "grippers": {}}}
        if name == "get_ee_state":
            return {"ok": True, "data": {"arms": {
                "left": {"position": [0.32, 0.10, 0.22], "orientation": [0.0, 0.0, 0.0, 1.0]},
                "right": {"position": [0.32, -0.10, 0.22],
                          "orientation": [0.0, 0.0, 0.0, 1.0]},
            }, "age_s": 0.01}}
        if name == "arm":
            if arguments.get("confirm") is not True:
                return {"ok": False, "data": {"ok": False, "reason": "requires confirm=true"},
                        "images": [], "raw_content": [], "error": None}
            self.armed = True
            return {"ok": True, "data": {"armed": True}}
        if name in ("close_gripper", "open_gripper", "set_gripper"):
            arm = arguments.get("arm", "left")
            self.gripper_phase[arm] = "contact" if name == "close_gripper" else "done"
            return {"ok": True, "data": {"status": {"accepted": True}}}
        if name == "stop":
            self.armed = False
            return {"ok": True, "data": {"detail": "已停止流并取消规划"}}
        if name in ("move_joints_linear", "move_pose_linear", "move_pose_global"):
            if self.reject_motion:
                return {"ok": False, "data": {"ok": False, "reason": self.reject_motion},
                        "images": [], "raw_content": [], "error": None}
            if name == "move_joints_linear":
                self.joints.update(arguments["named"])
            return {"ok": True, "data": {"status": {"accepted": True}}}
        return {"ok": True, "data": {"ok": True}}

    def close(self):
        self.closed = True


def real_config(tmpdir: str, gateway, profile_id: str = "transfer_one.real.test") -> dict:
    config = helpers.example_config()
    config["mode"] = "real"
    config["driver"] = "mcp"
    config["gateway"] = gateway
    skills_dir = os.path.join(tmpdir, "skills")
    os.makedirs(skills_dir, exist_ok=True)
    profile = {
        "profile_id": profile_id,
        "skill": "deliver",
        "protocol_version": "1.1",
        "validated": True,
        "simulated": False,
        "mode": "any",
        "applies_to": {"actions": ["transfer_one"]},
        "default_arm": "left",
        "requires": {"routes": True, "calibration": True, "capability_flags": []},
        "stages": [
            {"name": "pre_position", "kind": "joint", "arms": ["{arm}"],
             "named": {"{arm}_elbow_pitch": 0.3}, "speed_scale": 0.1, "timeout_s": 10.0,
             "resources": ["arm:{arm}"]},
            {"name": "grasp", "kind": "gripper_close", "arms": ["{arm}"],
             "expect": {"phase": ["contact"], "held": True}, "timeout_s": 10.0,
             "resources": ["arm:{arm}", "source:{source_id}"]},
            {"name": "release", "kind": "gripper_open", "arms": ["{arm}"],
             "expect": {"phase": ["done"], "held": False}, "timeout_s": 10.0,
             "resources": ["arm:{arm}", "drop:{drop_id}"]},
        ],
        "resources_template": ["arm:{arm}", "source:{source_id}", "drop:{drop_id}"],
        "notes": ["测试用真机形状 profile：数值不是真机标定值"],
    }
    with open(os.path.join(skills_dir, profile_id + ".json"), "w", encoding="utf-8") as handle:
        json.dump(profile, handle, ensure_ascii=False)
    config["skills"] = dict(config["skills"],
                            dir=skills_dir,
                            profiles=[profile_id],
                            grasp_profile_map={"water_demo": profile_id},
                            default_transfer_profile=profile_id)
    config["validated_skill_profiles"] = [profile_id]
    config["hardware_profile"] = dict(config["hardware_profile"],
                                      calibration_revision="cal_v1")
    config["journal"] = {"path": os.path.join(tmpdir, "journal.jsonl"), "fsync": False,
                         "recover_on_startup": False}
    config["clock"] = helpers.ManualClock()
    return config


class McpDriverTest(unittest.TestCase):
    def _driver(self, tools=None, **kwargs) -> McpDriver:
        gateway = FakeGateway(tools=tools, **kwargs)
        config = helpers.example_config()
        config["mode"] = "real"
        config["driver"] = "mcp"
        return McpDriver(config, helpers.ManualClock(), gateway=gateway)

    def test_driver_requires_gateway(self):
        config = helpers.example_config()
        config["driver"] = "mcp"
        from zhike.execution.errors import DriverNotConfigured

        with self.assertRaises(DriverNotConfigured):
            create_driver(config)

    def test_probe_reports_tools_and_planner(self):
        driver = self._driver()
        try:
            result = driver.probe()
            self.assertTrue(result["ok"])
            self.assertEqual(result["missing"], [])
            self.assertIn("move_joints_linear", result["tools"])
            self.assertTrue(result["capabilities"]["planner_available"])
            self.assertEqual(result["capabilities"]["mode"], "real")
            self.assertEqual(result["capabilities"]["driver_version"], "lite-mcp/1.1")
            self.assertTrue(result["capabilities"]["supports_stop"])
        finally:
            driver.close()

    def test_probe_detects_missing_stop(self):
        tools = [name for name in REQUIRED_TOOLS if name != "stop"]
        driver = self._driver(tools=tools)
        try:
            result = driver.probe()
            self.assertFalse(result["ok"])
            self.assertIn("stop", result["missing"])
            self.assertFalse(result["capabilities"]["supports_stop"])
            stop_result = driver.stop("cmd_x", 0)
            self.assertEqual(stop_result["error_code"], "STOP_UNSUPPORTED")
            self.assertFalse(stop_result["stopped"])
        finally:
            driver.close()

    def test_real_mode_end_to_end_stage_flow(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-mcp-")
        gateway = FakeGateway()
        config = real_config(tmpdir, gateway)
        adapter = RobotAdapter(config)
        try:
            caps = adapter.capabilities()
            self.assertEqual(caps["mode"], "real")
            self.assertEqual(caps["driver_version"], "lite-mcp/1.1")
            command = helpers.legacy_command("cmd_real", version="1.1",
                                             grasp_profile="water_demo")
            accepted = adapter.submit(command, 1000)
            self.assertEqual(accepted["state"], "accepted", accepted)
            final = helpers.run_until_terminal(adapter, config["clock"], "cmd_real",
                                               max_steps=400)
            self.assertEqual(final["state"], "completed", final)
            names = [call["name"] for call in gateway.calls]
            self.assertIn("move_joints_linear", names)
            self.assertIn("close_gripper", names)
            self.assertIn("open_gripper", names)
            self.assertNotIn("arm", names, "执行器不得自动 arm")
            joint_calls = [call for call in gateway.calls
                           if call["name"] == "move_joints_linear"]
            self.assertTrue(all("named" in call["arguments"] for call in joint_calls))
            self.assertTrue(all(call["arguments"]["speed_scale"] <= 0.2
                                for call in joint_calls))
        finally:
            adapter.close()
        self.assertTrue(gateway.closed, "close 必须关闭自己拥有的 gateway")

    def test_not_armed_rejection_is_preserved(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-mcp-")
        gateway = FakeGateway(reject_motion="requires confirm=true")
        config = real_config(tmpdir, gateway)
        adapter = RobotAdapter(config)
        try:
            adapter.submit(helpers.legacy_command("cmd_unarmed", version="1.1",
                                                  grasp_profile="water_demo"), 1000)
            final = helpers.run_until_terminal(adapter, config["clock"], "cmd_unarmed",
                                               max_steps=400)
            self.assertEqual(final["state"], "failed")
            self.assertEqual(final["task_results"][0]["error_code"], "NOT_ARMED")
            self.assertIn("confirm=true", final["detail"])
        finally:
            adapter.close()

    def test_gateway_exception_becomes_structured_error(self):
        class BrokenGateway(FakeGateway):
            def call_tool(self, name, arguments, timeout_s=None):
                raise ConnectionError("connection refused")

        tmpdir = tempfile.mkdtemp(prefix="zhike-mcp-")
        gateway = BrokenGateway()
        config = real_config(tmpdir, gateway)
        adapter = RobotAdapter(config)
        try:
            caps = adapter.capabilities()
            self.assertIn("不可用", " ".join(caps.get("notes") or []) + " " +
                          str(caps.get("driver_version")))
            feedback = adapter.submit(helpers.legacy_command("cmd_broken", version="1.1",
                                                             grasp_profile="water_demo"),
                                      1000)
            self.assertIn(feedback["state"], ("accepted", "rejected"))
            if feedback["state"] == "rejected":
                self.assertEqual(feedback["error_code"], "NOT_CONNECTED")
                self.assertIn("connection refused", feedback["detail"])
            final = helpers.run_until_terminal(adapter, config["clock"], "cmd_broken",
                                               max_steps=100)
            self.assertIn(final["state"], ("failed", "unknown", "rejected"))
            self.assertIsNotNone(final["error_code"])
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
