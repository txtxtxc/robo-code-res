"""txc MCP 网关：返回形状必须与 la 的 McpTransport 解析约定一致，且永不抛业务异常。"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from zhike.execution.drivers.mcp import _normalize  # noqa: E402
from zhike.infrastructure.mcp_gateway import (  # noqa: E402
    McpGateway, McpGatewayError)


DEFAULT_TOOLS = ("capabilities", "get_status", "get_joint_state", "arm",
                 "move_joints_linear", "pb_locate", "get_camera_image",
                 "get_ee_state", "get_gripper_state", "get_depth_image")


class Block:
    def __init__(self, text=None, data=None, mime="image/png"):
        if text is not None:
            self.text, self.data = text, None
        else:
            self.text, self.data = None, data
        self.mimeType = mime


class FakeTransport:
    def __init__(self, tools=None, result=None,
                 list_error=None, call_error=None):
        self.tools = list(tools if tools is not None else DEFAULT_TOOLS)
        self.result = result
        self.list_error = list_error
        self.call_error = call_error
        self.calls = []
        self.closed = False

    def list_tools_sync(self):
        if self.list_error:
            raise self.list_error
        return self.tools

    def call_tool_sync(self, name, arguments, timeout_s=None):
        self.calls.append((name, dict(arguments), timeout_s))
        if self.call_error:
            raise self.call_error
        return self.result

    def close(self):
        self.closed = True


def gateway(**kwargs):
    transport = kwargs.pop("transport", FakeTransport())
    return McpGateway(transport=transport), transport


class ConstructionTest(unittest.TestCase):
    def test_url_required_from_arg_or_env(self):
        os.environ.pop("LITE_MCP_URL", None)
        with self.assertRaises(McpGatewayError):
            McpGateway()
        os.environ["LITE_MCP_URL"] = "http://127.0.0.1:8765/mcp"
        try:
            built = McpGateway(timeout_s=1.0)
        finally:
            os.environ.pop("LITE_MCP_URL", None)
        self.assertEqual(built.url, "http://127.0.0.1:8765/mcp")

    def test_token_falls_back_to_la_env_name(self):
        """la 的 mcp_smoke 用 MCP_AUTH_TOKEN；网关两个名字都认，现场不用改导出。"""
        saved = {name: os.environ.pop(name, None)
                 for name in ("LITE_MCP_TOKEN", "MCP_AUTH_TOKEN", "LITE_MCP_URL")}
        try:
            os.environ["MCP_AUTH_TOKEN"] = "la-style-token"
            os.environ["LITE_MCP_URL"] = "http://127.0.0.1:8765/mcp"
            built = McpGateway(timeout_s=1.0)
            self.assertEqual(built._token, "la-style-token")
            os.environ["LITE_MCP_TOKEN"] = "txc-style-token"
            self.assertEqual(McpGateway(timeout_s=1.0)._token, "txc-style-token")
        finally:
            for name, value in saved.items():
                os.environ.pop(name, None)
                if value is not None:
                    os.environ[name] = value

    def test_no_credential_literals_in_gateway(self):
        """真凭据只在运行时比对——测试文件自己也不能写出 token 片段。"""
        with open(os.path.join(REPO, "zhike", "infrastructure", "mcp_gateway.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertNotRegex(source, r"192\.168\.\d+\.\d+")
        self.assertEqual(bearer_literals(source), [])   # 只许 f"Bearer {self._token}"
        for secret in live_secrets():
            self.assertNotIn(secret, source)


def live_secrets():
    """本机环境变量里的真凭据；CI 上为空，此时字面量正则仍然生效。"""
    values = [os.environ.get(name, "").strip()
              for name in ("LITE_MCP_TOKEN", "PHYSBRAIN_MCP_TOKEN")]
    return [value for value in values if len(value) >= 4]


def bearer_literals(text):
    """挑出 `Bearer <字面量>`。占位符 `${...}` 与散文里的 “Bearer token” 不算。"""
    import re
    return [value for value in re.findall(r"Bearer\s+([A-Za-z0-9._-]{8,})", text)
            if any(char.isdigit() for char in value)]


class SecretHygieneTest(unittest.TestCase):
    """本分支新增/改动的每个文件都不许带现场地址或凭据片段。"""

    FILES = ("zhike/infrastructure/mcp_gateway.py", "zhike/infrastructure/robot_link.py",
             "zhike/protocol.py",
             "zhike/orchestration/mock_run.py", "qoder_agent/tools/gateway_smoke.py",
             "qoder_agent/tools/lite_mcp_check.py", "qoder_agent/README.md",
             "qoder_agent/DEPLOY_NOTES.md", "qoder_agent/QODER-AGENT.md",
             "qoder_agent/LA_HANDOFF_REPLY.md",
             "ubuntu_edition/physbrain.py", "tests/infrastructure/test_mcp_gateway.py",
             "tests/infrastructure/test_robot_link.py")

    def test_harness_covers_its_own_branch_files(self):
        missing = [rel for rel in self.FILES if not os.path.isfile(os.path.join(REPO, rel))]
        self.assertEqual(missing, [])

    def test_no_live_secret_or_venue_address(self):
        import re
        secrets = live_secrets()
        for rel in self.FILES:
            path = os.path.join(REPO, rel)
            if not os.path.isfile(path):
                continue
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            self.assertNotRegex(text, r"192\.168\.\d+\.\d+", rel)
            self.assertEqual(bearer_literals(text), [], rel)
            for secret in secrets:
                self.assertNotIn(secret, text, f"{rel} 含真凭据片段")

    def test_bearer_helper_ignores_placeholders(self):
        # 假 token 拼接而成：本文件也在 FILES 扫描范围内，不能出现字面量
        forged = "Bearer " + "lite-Ab12" + "Cd34"
        self.assertEqual(bearer_literals('Authorization: Bearer ${LITE_MCP_TOKEN}'), [])
        self.assertEqual(bearer_literals("Bearer token 已替换"), [])
        self.assertEqual(bearer_literals(forged), ["lite-Ab12Cd34"])


class CallToolTest(unittest.TestCase):
    def test_json_text_result(self):
        result = type("R", (), {"content": [Block(text='{"ok": true, "armed": false}')]})()
        built, _ = gateway(transport=FakeTransport(result=result))
        payload = built.call_tool("capabilities", {}, timeout_s=3)
        self.assertEqual(payload["ok"], True)
        self.assertEqual(payload["data"]["armed"], False)
        self.assertIsNone(payload["error"])
        self.assertEqual(set(payload), {"ok", "data", "images", "raw_content", "error"})
        self.assertEqual(_normalize("capabilities", payload), payload)

    def test_business_rejection_is_preserved_not_raised(self):
        result = type("R", (), {"content": [
            Block(text='{"ok": false, "reason": "requires confirm=true"}')]})()
        built, _ = gateway(transport=FakeTransport(result=result))
        payload = built.call_tool("arm", {"confirm": False})
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["data"]["reason"], "requires confirm=true")
        self.assertEqual(payload["error"]["kind"], "tool_rejected")
        self.assertIn("confirm", payload["error"]["message"])

    def test_image_blocks_survive(self):
        result = type("R", (), {"content": [
            Block(text='{"ok": true, "bbox": [1, 2, 3, 4]}'),
            Block(data="aGVsbG8=", mime="image/jpeg")]})()
        built, transport = gateway(transport=FakeTransport(result=result))
        payload = built.call_tool("pb_locate", {"target": "cup"}, timeout_s=5)
        self.assertEqual(payload["images"], [{"data": "aGVsbG8=", "mime_type": "image/jpeg"}])
        self.assertEqual([entry["type"] for entry in payload["raw_content"]],
                         ["text", "image"])
        self.assertEqual(transport.calls[0][2], 5)

    def test_unparsable_text(self):
        result = type("R", (), {"content": [Block(text="Internal Server Error")]})()
        built, _ = gateway(transport=FakeTransport(result=result))
        payload = built.call_tool("get_status", {})
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["kind"], "parse")

    def test_empty_content(self):
        result = type("R", (), {"content": []})()
        built, _ = gateway(transport=FakeTransport(result=result))
        payload = built.call_tool("get_status", {})
        self.assertEqual(payload["error"]["kind"], "protocol")

    def test_connection_error_structured(self):
        built, _ = gateway(transport=FakeTransport(
            call_error=ConnectionResetError("peer closed")))
        payload = built.call_tool("get_joint_state", {})
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["kind"], "connection")
        self.assertIn("ConnectionResetError", payload["error"]["message"])

    def test_exception_group_is_unwrapped(self):
        inner = ConnectionRefusedError("[Errno 111] Connection refused")
        group = ExceptionGroup("unhandled errors in a TaskGroup", [inner])
        built, _ = gateway(transport=FakeTransport(call_error=group))
        message = built.call_tool("get_status", {})["error"]["message"]
        self.assertIn("ConnectionRefusedError", message)
        self.assertIn("Errno 111", message)
        self.assertNotIn("ExceptionGroup", message)

    def test_bare_content_list_from_camera_tool(self):
        """真机 get_camera_image 返回裸 content 列表，不是 CallToolResult。"""
        blocks = [Block(text='{"ok": true, "age_s": 0.1, "bytes": 4096}'),
                  Block(data="aGVhZA==", mime="image/jpeg")]
        built, _ = gateway(transport=FakeTransport(result=blocks))
        payload = built.call_tool("get_camera_image", {"camera": "head"})
        self.assertTrue(payload["ok"], payload["error"])
        self.assertEqual(payload["data"]["age_s"], 0.1)
        self.assertEqual(payload["images"],
                         [{"data": "aGVhZA==", "mime_type": "image/jpeg"}])

    def test_joint_state_map_is_bridged_to_positions(self):
        """真机 joints 是名字表；la 的 probe 读 positions 列表（probe.py:161）。"""
        joints = {f"j{i}": {"position": i * 0.1, "velocity": None, "effort": None}
                  for i in range(16)}
        result = type("R", (), {"content": [Block(
            text=json.dumps({"ok": True, "age_s": 0.03, "joints": joints}))]})()
        built, _ = gateway(transport=FakeTransport(result=result))
        data = built.call_tool("get_joint_state", {})["data"]
        self.assertEqual(len(data["positions"]), 16)
        self.assertEqual(data["joint_dim"], 16)
        self.assertEqual(data["names"], list(joints))
        self.assertAlmostEqual(data["positions"][3], 0.3)
        self.assertIn("joints", data)

    def test_positions_not_overwritten_when_server_provides_them(self):
        result = type("R", (), {"content": [Block(
            text='{"ok": true, "positions": [1, 2], "joints": {"a": {"position": 9}}}')]})()
        built, _ = gateway(transport=FakeTransport(result=result))
        self.assertEqual(built.call_tool("get_joint_state", {})["data"]["positions"], [1, 2])


class ListToolsTest(unittest.TestCase):
    def test_list_failure_unwraps_group(self):
        transport = FakeTransport(list_error=ExceptionGroup(
            "TaskGroup", [TimeoutError("connect timed out")]))
        built = McpGateway(transport=transport)
        self.assertEqual(built.list_tools(), [])
        self.assertIn("TimeoutError", built.last_error)
        self.assertIn("connect timed out", built.last_error)


class SmokeGuardTest(unittest.TestCase):
    """烟测脚本本身：只读守卫必须拦住任何运动工具。"""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, "qoder_agent", "tools"))
        import gateway_smoke
        self.smoke = gateway_smoke

    def test_guard_blocks_motion_tools(self):
        calls = []

        class Inner:
            def call_tool(self, name, arguments=None, timeout_s=None):
                calls.append(name)
                return {"ok": True, "data": {}, "images": [], "raw_content": [],
                        "error": None}

        guard = self.smoke.ReadOnlyGuard(Inner())
        for tool in self.smoke.MOTION_TOOLS:
            payload = guard.call_tool(tool, {"confirm": True})
            self.assertFalse(payload["ok"], tool)
            self.assertEqual(payload["error"]["kind"], "smoke_guard")
        self.assertEqual(calls, [])
        self.assertEqual(len(guard.blocked), len(self.smoke.MOTION_TOOLS))
        self.assertEqual(guard.blocked[0]["arguments"], {"confirm": True})

    def test_guard_passes_read_only_tools(self):
        class Inner:
            def call_tool(self, name, arguments=None, timeout_s=None):
                return {"ok": True, "data": {}, "images": [], "raw_content": [],
                        "error": None}

        guard = self.smoke.ReadOnlyGuard(Inner())
        payload = guard.call_tool("get_status", {})
        self.assertTrue(payload["ok"])
        self.assertEqual(guard.blocked, [])
        self.assertEqual([entry["tool"] for entry in guard.calls], ["get_status"])

    def test_fake_run_matches_the_measured_hardware_verdict(self):
        """假传输照抄 2026-12-12 真机载荷，所以 la 的判定也必须和真机一致：
        只有 depth 是 block（头部是 usb_cam，不是 D435i）。"""
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            report = self.smoke.run(fake=True)
        self.assertEqual(report["verdict"], "degraded")
        self.assertEqual(report["blocking_steps"], [])
        self.assertEqual(report["guard_blocked"], [])
        self.assertTrue(report["reachable"])
        self.assertTrue(report["adapter"]["ran"])
        summary = report["adapter"]["probe"]["summary"]
        gaps = report["adapter"]["probe"]["gaps"]
        self.assertEqual([g["id"] for g in gaps if g["status"] == "block"], ["depth"])
        self.assertEqual([g["id"] for g in gaps if g["status"] == "degraded"], ["planning"])
        self.assertEqual(summary.get("block"), 1)
        self.assertTrue(report["depth_only_block"])
        self.assertEqual(report["arm_gate"]["error_code"], "NOT_ARMED")
        self.assertTrue(all(entry["tool"] in self.smoke.READ_ONLY_TOOLS
                            for entry in report["guard_calls"]))
        self.assertIn("结论：degraded", buffer.getvalue())

    def test_camera_summary_reads_nested_metadata_from_real_shape(self):
        """真机把 age_s/bytes 放在 data.images[0]，不是顶层——摘要不能报 None。"""
        payload = {"ok": True, "images": [{"data": "x", "mime_type": "image/jpeg"}],
                   "data": {"ok": True, "camera": "head", "count": 1,
                            "images": [{"age_s": 0.105, "bytes": 19391, "width": 640,
                                        "height": 360, "source_width": 1280,
                                        "source_height": 720}]}}
        status, detail = self.smoke._summarise("get_camera_image", payload)
        self.assertEqual(status, "ok")
        self.assertIn("age_s=0.105", detail)
        self.assertIn("bytes=19391", detail)
        self.assertIn("640x360", detail)
        self.assertIn("src=1280x720", detail)

    def test_status_summary_reports_real_interface_names(self):
        """接口名在 get_status.status.interfaces；planner 状态也要上屏。"""
        payload = {"ok": True, "data": {"status": {
            "armed": False, "mode": "pose",
            "interfaces": ["joint_linear", "pose_linear", "pose_global"],
            "planner": {"state": "ready"}, "plan": None, "last_plan_error": None}}}
        status, detail = self.smoke._summarise("get_status", payload)
        self.assertEqual(status, "ok")
        self.assertIn("pose_global", detail)
        self.assertIn("planner=ready", detail)

    def test_dead_endpoint_reports_fail_not_traceback(self):
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            report = self.smoke.run(url="http://127.0.0.1:1/mcp", token="", camera=False)
        self.assertEqual(report["verdict"], "fail")
        self.assertIn("tools/list", report["blocking_steps"])
        self.assertEqual(report["guard_blocked"], [])
        self.assertTrue(all(step["status"] != "ok" for step in report["steps"]
                            if step["step"] != "tools/list"))

    def test_unknown_tool_blocked_before_call(self):
        built, transport = gateway(transport=FakeTransport(tools=("capabilities",)))
        payload = built.call_tool("move_joints_linear", {})
        self.assertEqual(payload["error"]["kind"], "unknown_tool")
        self.assertEqual(transport.calls, [])

    def test_tool_gate_opens_when_list_fails(self):
        transport = FakeTransport(tools=(), list_error=OSError("down"))
        built = McpGateway(transport=transport)
        self.assertEqual(built.list_tools(), [])
        self.assertEqual(built.last_error, "LIST_TOOLS_FAILED: OSError: down")
        transport.list_error = None
        transport.tools = ["get_status"]
        transport.result = type("R", (), {"content": [Block(text='{"ok": true}')]})()
        self.assertTrue(built.call_tool("get_status", {})["ok"])

    def test_failed_or_empty_tools_list_never_dispatches(self):
        for transport in (FakeTransport(tools=()), FakeTransport(list_error=OSError("down"))):
            built = McpGateway(transport=transport)
            self.assertFalse(built.call_tool("move_joints_linear", {})["ok"])
            self.assertEqual(transport.calls, [])

    def test_protocol_error_overrides_success_payload(self):
        for flag in ("isError", "is_error"):
            result = type("Reply", (), {flag: True, "content": [Block(text='{"ok":true}')]})()
            built, transport = gateway(transport=FakeTransport(result=result))
            response = built.call_tool("get_status", {})
            self.assertFalse(response["ok"])
            self.assertEqual(response["error"]["kind"], "tool_error")

    def test_wrapped_payload_failure_overrides_wrapper_success(self):
        built, _ = gateway(transport=FakeTransport(result={"ok": True, "data": {"ok": False, "reason": "refused"}}))
        self.assertFalse(built.call_tool("get_status", {})["ok"])

    def test_blank_tool_name(self):
        built, _ = gateway()
        self.assertEqual(built.call_tool("", {})["error"]["kind"], "argument")


class LifecycleTest(unittest.TestCase):
    def test_close_delegates(self):
        built, transport = gateway()
        built.close()
        self.assertTrue(transport.closed)

    def test_tools_list_is_cached(self):
        built, transport = gateway(transport=FakeTransport(tools=("capabilities",)))
        self.assertEqual(built.list_tools(), ["capabilities"])
        transport.tools = []
        self.assertEqual(built._known_tools(), {"capabilities"})


class DriverContractTest(unittest.TestCase):
    """la 的 McpDriver 用同一个网关必须能完成只读探测，不需要第二套适配。"""

    TOOLS = ["capabilities", "get_status", "get_joint_state", "get_ee_state",
             "get_gripper_state", "arm", "disarm", "hold", "stop",
             "move_joints_linear", "move_pose_linear", "move_pose_global",
             "open_gripper", "close_gripper", "set_gripper"]

    def _gateway(self):
        import json

        class Item:
            def __init__(self, text):
                self.text, self.data, self.mimeType = text, None, "text/plain"

        class Result:
            def __init__(self, payload):
                self.content = [Item(json.dumps(payload))]

        class Transport:
            def list_tools_sync(inner_self):
                return list(DriverContractTest.TOOLS)

            def call_tool_sync(inner_self, name, arguments, timeout_s=None):
                if name == "capabilities":
                    return Result({"ok": True, "armed": False,
                                   "available_modes": ["pose", "joints"],
                                   "rate_hz": 30.0, "pose_frame": "world_root",
                                   "cameras": [], "interfaces": {}, "planning": {},
                                   "tools": list(DriverContractTest.TOOLS)})
                return Result({"ok": True, "name": name})

            def close(inner_self):
                pass

        return McpGateway(transport=Transport())

    def test_probe_and_capabilities(self):
        from zhike.execution.drivers import create_driver

        driver = create_driver({"protocol_version": "1.1", "mode": "mcp"}, None,
                               gateway=self._gateway())
        probe = driver.probe()
        self.assertTrue(probe["ok"], probe["detail"])
        self.assertEqual(probe["missing"], [])
        capabilities = driver.get_capabilities()
        self.assertTrue(capabilities["available"])
        self.assertEqual(capabilities["armed"], False)
        self.assertTrue(driver.transport().call("get_status", {})["ok"])


if __name__ == "__main__":
    unittest.main()
