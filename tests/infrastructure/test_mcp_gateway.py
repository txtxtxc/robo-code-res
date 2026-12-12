"""txc MCP 网关：返回形状必须与 la 的 McpTransport 解析约定一致，且永不抛业务异常。"""

from __future__ import annotations

import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from zhike.execution.drivers.mcp import _normalize  # noqa: E402
from zhike.infrastructure.mcp_gateway import (  # noqa: E402
    McpGateway, McpGatewayError)


DEFAULT_TOOLS = ("capabilities", "get_status", "get_joint_state", "arm",
               "move_joints_linear", "pb_locate")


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

    def test_no_token_or_url_written_to_repo(self):
        """真凭据只在运行时比对：测试文件自身不许出现 token 片段或现场地址。"""
        with open(os.path.join(REPO, "zhike", "infrastructure", "mcp_gateway.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertNotRegex(source, r"192\.168\.\d+\.\d+")
        # 只许 f"Bearer {self._token}"：带数字的长字面量就是真 token
        self.assertEqual([value for value in re.findall(r"Bearer\s+([A-Za-z0-9._-]{8,})", source)
                          if any(ch.isdigit() for ch in value)], [])
        for secret in [os.environ.get(name, "").strip()
                       for name in ("LITE_MCP_TOKEN", "PHYSBRAIN_MCP_TOKEN")]:
            if len(secret) >= 4:
                self.assertNotIn(secret, source)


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
