"""MCP 8765 只读 smoke：initialize / tools/list / capabilities / get_status。

用途：真机现场先用它确认“MCP 通道真的存在且工具齐全”，再谈 txc 的 gateway 与运动。
**只读**：不调用 arm / move_* / gripper / stop；脚本本身不保存 token，只从参数或环境变量读。

用法：
    python -m zhike.execution.mcp_smoke --url http://127.0.0.1:8765/mcp
    $env:MCP_AUTH_TOKEN="..." ; python -m zhike.execution.mcp_smoke --url http://<pc-ip>:8765/mcp
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

REQUIRED_TOOLS = (
    "capabilities", "get_status", "get_joint_state", "get_ee_state", "get_gripper_state",
    "arm", "disarm", "stop", "hold", "move_joints_linear", "move_pose_linear",
    "move_pose_global", "open_gripper", "close_gripper", "set_gripper",
)


class SmokeError(RuntimeError):
    pass


def _parse_response(headers, body: bytes):
    """兼容 application/json 与 text/event-stream 两种返回。"""

    content_type = (headers.get("Content-Type") or "").lower()
    text = body.decode("utf-8", "replace")
    if "event-stream" in content_type:
        messages = []
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    messages.append(json.loads(payload))
        if not messages:
            raise SmokeError("SSE 响应没有 data 行")
        return messages[-1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SmokeError(f"响应不是 JSON: {text[:200]}") from exc


def _post(url: str, payload: dict, token: str | None, session_id: str | None,
          timeout: float, expect_body: bool = True) -> tuple[dict, str | None, object]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json, text/event-stream")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if session_id:
        request.add_header("Mcp-Session-Id", session_id)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if not expect_body:
                return {}, response.headers.get("Mcp-Session-Id"), response.headers
            return _parse_response(response.headers, body), response.headers.get("Mcp-Session-Id"), response.headers
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise SmokeError(f"HTTP {exc.code}: {body[:300]}") from exc
    except urllib.error.URLError as exc:
        raise SmokeError(f"连接失败: {exc.reason}") from exc


def smoke(url: str, token: str | None = None, timeout_s: float = 10.0) -> dict:
    """返回结构化结果；任何协议层错误都抛 SmokeError。"""

    init, session_id, _ = _post(url, {
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                   "clientInfo": {"name": "zhike-la-smoke", "version": "0.1"}},
    }, token, None, timeout_s)
    if "error" in init:
        raise SmokeError(f"initialize 失败: {init['error']}")

    _post(url, {"jsonrpc": "2.0", "method": "notifications/initialized"}, token,
          session_id, timeout_s, expect_body=False)

    listed, _, _ = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list",
                               "params": {}}, token, session_id, timeout_s)
    if "error" in listed:
        raise SmokeError(f"tools/list 失败: {listed['error']}")
    tools = [entry.get("name") for entry in (listed.get("result") or {}).get("tools") or []
             if isinstance(entry, dict)]
    missing = [name for name in REQUIRED_TOOLS if name not in tools]

    capabilities = None
    cap, _, _ = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                            "params": {"name": "capabilities", "arguments": {}}},
                      token, session_id, timeout_s)
    if "error" not in cap:
        content = (cap.get("result") or {}).get("content") or []
        text = next((item.get("text") for item in content if isinstance(item, dict)), None)
        if text:
            try:
                capabilities = json.loads(text)
            except json.JSONDecodeError:
                capabilities = {"raw": text[:500]}

    status_summary = None
    status, _, _ = _post(url, {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                               "params": {"name": "get_status", "arguments": {}}},
                         token, session_id, timeout_s)
    if "error" not in status:
        content = (status.get("result") or {}).get("content") or []
        text = next((item.get("text") for item in content if isinstance(item, dict)), None)
        if text:
            try:
                data = json.loads(text)
                status_summary = {
                    "armed": data.get("armed"),
                    "planning": data.get("planning"),
                    "last_plan_error": data.get("last_plan_error"),
                    "progress": (data.get("plan") or {}).get("progress"),
                }
            except (json.JSONDecodeError, AttributeError):
                status_summary = {"raw": text[:300]}

    return {
        "ok": not missing,
        "session_id": bool(session_id),
        "tools": tools,
        "missing": missing,
        "capabilities": capabilities,
        "status": status_summary,
    }


def render(report: dict) -> str:
    lines = ["## MCP 8765 只读检查", ""]
    lines.append(f"- 会话头（Mcp-Session-Id）：{'有' if report['session_id'] else '**没有**'}")
    lines.append(f"- 工具数：{len(report['tools'])}（必需 15 个）")
    if report["missing"]:
        lines.append(f"- **缺工具**：{report['missing']}")
    else:
        lines.append("- 必需工具：齐全")
    caps = report.get("capabilities") or {}
    if caps:
        lines.append(f"- capabilities：pose_frame={caps.get('pose_frame')}，"
                     f"armed={caps.get('armed')}，"
                     f"planning={(caps.get('planning') or {}).get('state')}")
    status = report.get("status") or {}
    if status:
        lines.append(f"- get_status：armed={status.get('armed')}，"
                     f"planning={status.get('planning')}，progress={status.get('progress')}")
    lines.append("")
    lines.append("> 本脚本只读：未调用 arm/move/gripper/stop。运动仍由 txc 的 gateway 负责。")
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mcp_smoke", description="MCP 8765 只读检查")
    parser.add_argument("--url", default="http://127.0.0.1:8765/mcp")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args(argv)
    token = os.environ.get("MCP_AUTH_TOKEN")
    try:
        report = smoke(args.url, token, args.timeout)
    except SmokeError as exc:
        print(f"失败：{exc}", file=sys.stderr)
        return 2
    print(render(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
