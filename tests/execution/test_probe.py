"""只读探测：输出格式、阻塞判定、以及"绝不产生动作"的约束。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import probe  # noqa: E402
from zhike.execution.drivers.mcp import REQUIRED_TOOLS  # noqa: E402

MOTION_TOOLS = ("arm", "disarm", "stop", "hold", "move_joints_linear",
                "move_pose_linear", "move_pose_global", "open_gripper",
                "close_gripper", "set_gripper")


class FakeGateway:
    """全部只读工具都正常的假网关；记录调用名，供断言"没有动作"。"""

    def __init__(self, missing: tuple[str, ...] = (), depth_ok: bool = True):
        self.missing = missing
        self.depth_ok = depth_ok
        self.calls: list[str] = []

    def list_tools(self):
        names = [name for name in REQUIRED_TOOLS if name not in self.missing]
        return [{"name": name} for name in names]

    def call_tool(self, name, arguments, timeout_s=None):
        self.calls.append(name)
        if name in self.missing:
            return {"ok": False, "data": {"ok": False, "reason": f"{name} not registered"},
                    "images": [], "raw_content": [], "error": {"kind": "tool",
                                                               "message": "missing"}}
        if name == "capabilities":
            return {"ok": True, "data": {
                "rate_hz": 30, "available_modes": ["joints", "pose"],
                "pose_frame": "world_root", "armed": False,
                "interfaces": ["move_joints_linear", "move_pose_linear", "pose_global"],
                "planning": {"backend": "moveit2", "state": "ready", "ready": True,
                             "detail": "", "checked_at": 0},
                "cameras": {"head": {"available": True}, "service_available": True,
                            "detail": None},
                "tools": [item["name"] for item in self.list_tools()],
            }}
        if name == "get_status":
            return {"ok": True, "data": {"status": {
                "armed": False, "stopped": False, "mode": "joints", "planning": {},
                "last_plan_error": None, "plan": None,
                "downstream": {"available": True, "state": "TRACKING"}}}}
        if name == "get_joint_state":
            return {"ok": True, "data": {"positions": [0.0] * 16, "age_s": 0.01}}
        if name == "get_ee_state":
            return {"ok": True, "data": {"arms": {
                "left": {"position": [0.3, 0.1, 0.2], "orientation": [0, 0, 0, 1]},
                "right": {"position": [0.3, -0.1, 0.2], "orientation": [0, 0, 0, 1]}}}}
        if name == "get_gripper_state":
            return {"ok": True, "data": {"travel_m": 0.047, "grippers": {},
                                         "command": {"left": {"phase": "idle"},
                                                     "right": {"phase": "idle"}}}}
        if name == "get_camera_image":
            return {"ok": True, "data": {"camera": arguments.get("camera"),
                                         "age_s": 0.02, "latency_ms": 5,
                                         "waited_s": 0.02}}
        if name == "get_depth_image":
            if not self.depth_ok:
                return {"ok": False, "data": {"ok": False,
                                              "reason": "not a RealSense: usb_cam"},
                        "images": [], "raw_content": [], "error": None}
            return {"ok": True, "data": {"mean_m": 0.4, "valid_ratio": 0.9}}
        return {"ok": True, "data": {"status": {"accepted": True}}}

    def close(self):
        pass


class ProbeTest(unittest.TestCase):
    def _driver(self, gateway):
        from zhike.execution.drivers.mcp import McpDriver

        config = helpers.example_config()
        config["driver"] = "mcp"
        config["mode"] = "real"
        return McpDriver(config, helpers.ManualClock(), gateway=gateway)

    def test_healthy_probe_has_no_block(self):
        gateway = FakeGateway()
        driver = self._driver(gateway)
        try:
            report = probe.run_readonly_probe(driver, {}, 1000)
        finally:
            driver.close()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["summary"]["block"], 0)
        self.assertEqual(report["mode"], "real")
        self.assertTrue(report["read_only"])
        ids = [item["id"] for item in report["items"]]
        for expected in ("transport", "tools", "modes", "planning", "armed",
                         "joint_state", "ee_state", "gripper_state", "camera",
                         "depth", "latency"):
            self.assertIn(expected, ids)

    def test_probe_never_calls_motion_tools(self):
        gateway = FakeGateway()
        driver = self._driver(gateway)
        try:
            probe.run_readonly_probe(driver, {}, 1000)
        finally:
            driver.close()
        for name in gateway.calls:
            self.assertNotIn(name, MOTION_TOOLS, f"只读探测不允许调用 {name}")

    def test_missing_required_tool_blocks(self):
        gateway = FakeGateway(missing=("move_joints_linear",))
        driver = self._driver(gateway)
        try:
            report = probe.run_readonly_probe(driver, {}, 1000)
        finally:
            driver.close()
        self.assertFalse(report["ok"])
        tools_item = [item for item in report["items"] if item["id"] == "tools"][0]
        self.assertEqual(tools_item["status"], "block")
        self.assertIn("move_joints_linear", tools_item["detail"])

    def test_depth_without_realsense_is_blocked_with_gap_note(self):
        gateway = FakeGateway(depth_ok=False)
        driver = self._driver(gateway)
        try:
            report = probe.run_readonly_probe(driver, {}, 1000)
        finally:
            driver.close()
        depth_item = [item for item in report["items"] if item["id"] == "depth"][0]
        self.assertEqual(depth_item["status"], "block")
        self.assertIn("D435i", depth_item["detail"])
        self.assertTrue(any("深度" in text for text in report["recommendations"]))

    def test_markdown_report_renders(self):
        gateway = FakeGateway()
        driver = self._driver(gateway)
        try:
            report = probe.run_readonly_probe(driver, {}, 1000)
        finally:
            driver.close()
        markdown = probe.render_markdown(report)
        self.assertIn("只读探测报告", markdown)
        self.assertIn("| 检查项 | 状态 | 说明 |", markdown)


class MockProbeTest(unittest.TestCase):
    def test_mock_probe_reports_depth_gap_and_makes_no_submission(self):
        adapter, clock, config = helpers.make_adapter()
        try:
            report = adapter.probe_readonly(clock.now_ms())
            self.assertIn("items", report)
            depth_item = [item for item in report["items"] if item["id"] == "depth"][0]
            self.assertEqual(depth_item["status"], "block")
            joint_item = [item for item in report["items"] if item["id"] == "joint_state"][0]
            self.assertEqual(joint_item["status"], "pass")
            self.assertEqual(adapter.driver.transport().submissions, [])
        finally:
            adapter.close()

    def test_mock_probe_with_realsense_config_passes_depth(self):
        adapter, clock, config = helpers.make_adapter(mock={"head_camera": "realsense",
                                                            "armed": False})
        try:
            report = adapter.probe_readonly(clock.now_ms())
            depth_item = [item for item in report["items"] if item["id"] == "depth"][0]
            self.assertEqual(depth_item["status"], "pass")
        finally:
            adapter.close()

    def test_cli_mock_runs(self):
        import tempfile

        out = os.path.join(tempfile.mkdtemp(prefix="zhike-probe-"), "report.md")
        code = probe.main(["--mock", "--out", out])
        self.assertEqual(code, 0)
        with open(out, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("只读探测报告", text)
        self.assertIn("深度", text)


if __name__ == "__main__":
    unittest.main()
