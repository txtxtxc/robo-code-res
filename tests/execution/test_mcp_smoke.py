"""mcp_smoke 只读检查：用本地假 MCP 服务验证握手与解析，不连真机。"""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from zhike.execution import mcp_smoke  # noqa: E402


class FakeMcp(BaseHTTPRequestHandler):
    tools = list(mcp_smoke.REQUIRED_TOOLS)
    sse_for_tools = False

    def log_message(self, *args):  # 静音
        pass

    def _send(self, payload, status=200, headers=None, content_type="application/json"):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        method = payload.get("method")
        if self.path != "/mcp":
            self._send({"error": "not found"}, 404)
            return
        if method == "initialize":
            self._send({"jsonrpc": "2.0", "id": payload.get("id"),
                        "result": {"protocolVersion": "2024-11-05"}},
                       headers={"Mcp-Session-Id": "sess-test-1"})
            return
        if method == "notifications/initialized":
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if method == "tools/list":
            result = {"tools": [{"name": name} for name in self.tools]}
            if self.sse_for_tools:
                line = ("data: " + json.dumps({"jsonrpc": "2.0", "id": payload.get("id"),
                                               "result": result}) + "\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(line)))
                self.end_headers()
                self.wfile.write(line)
            else:
                self._send({"jsonrpc": "2.0", "id": payload.get("id"), "result": result})
            return
        if method == "tools/call":
            name = (payload.get("params") or {}).get("name")
            if name == "capabilities":
                data = {"pose_frame": "world_root", "armed": False,
                        "planning": {"state": "idle"}}
            elif name == "get_status":
                data = {"armed": False, "planning": False, "last_plan_error": None,
                        "plan": {"progress": 1.0}}
            else:
                data = {"ok": False, "reason": "read-only smoke 不允许调用运动/arm 工具"}
            self._send({"jsonrpc": "2.0", "id": payload.get("id"),
                        "result": {"content": [{"type": "text",
                                                "text": json.dumps(data)}]}})
            return
        self._send({"jsonrpc": "2.0", "id": payload.get("id"),
                    "error": {"code": -32601, "message": "method not found"}})


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMcp)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/mcp"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_reports_ready(self):
        report = mcp_smoke.smoke(self.url)
        self.assertTrue(report["ok"])
        self.assertTrue(report["session_id"])
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["capabilities"]["pose_frame"], "world_root")
        self.assertIs(report["status"]["armed"], False)
        self.assertIn("只读检查", mcp_smoke.render(report))

    def test_detects_missing_tool(self):
        FakeMcp.tools = [name for name in mcp_smoke.REQUIRED_TOOLS if name != "stop"]
        try:
            report = mcp_smoke.smoke(self.url)
            self.assertFalse(report["ok"])
            self.assertEqual(report["missing"], ["stop"])
        finally:
            FakeMcp.tools = list(mcp_smoke.REQUIRED_TOOLS)

    def test_parses_sse_response(self):
        FakeMcp.sse_for_tools = True
        try:
            report = mcp_smoke.smoke(self.url)
            self.assertTrue(report["ok"])
            self.assertEqual(len(report["tools"]), len(mcp_smoke.REQUIRED_TOOLS))
        finally:
            FakeMcp.sse_for_tools = False

    def test_connection_error_is_structured(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMcp)
        port = server.server_port
        server.server_close()
        with self.assertRaises(mcp_smoke.SmokeError):
            mcp_smoke.smoke(f"http://127.0.0.1:{port}/mcp", timeout_s=2)


if __name__ == "__main__":
    unittest.main()
