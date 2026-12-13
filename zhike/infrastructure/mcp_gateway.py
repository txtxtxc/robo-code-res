"""zhike.infrastructure.mcp_gateway —— 机器人 MCP 的统一网关（txc 拥有）。

只有一条工具通道、一套凭据来源、一种错误形状：`zhike/execution/drivers/mcp.py` 的
McpTransport 依赖 list_tools() / call_tool(name, arguments, timeout_s) / close()，
返回 `{"ok","data","images","raw_content","error"}`。地址与 token 一律来自参数或环境变量，
不写进仓库；业务拒绝（`{"ok": false, "reason": ...}`）保留在 data/error 里，不抛异常。
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import inspect
import json
import os

DEFAULT_URL_ENV = "LITE_MCP_URL"
DEFAULT_TOKEN_ENV = "LITE_MCP_TOKEN"
# la 的 mcp_smoke.py 与机器人侧文档用的是 MCP_AUTH_TOKEN；两个名字都认，省得现场改导出
FALLBACK_TOKEN_ENVS = ("MCP_AUTH_TOKEN",)


class McpGatewayError(RuntimeError):
    """构造期错误（缺地址、缺依赖）；运行期错误走返回值的 error 字段。"""


def _error(kind, message):
    return {"ok": False, "data": None, "images": [], "raw_content": [],
            "error": {"kind": kind, "message": str(message)}}


def _env_token(token_env):
    """按 LITE_MCP_TOKEN → MCP_AUTH_TOKEN 的顺序取 token；都空就返回空串（匿名）。"""
    for name in (token_env,) + FALLBACK_TOKEN_ENVS:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _describe(exc):
    """anyio/TaskGroup 会把真实原因包成 ExceptionGroup。

    不剥开的话现场只会看到 “unhandled errors in a TaskGroup (1 sub-exception)”，
    看不出是端口没起、token 不对还是超时——剥到最内层再报。
    """
    depth = 0
    while depth < 5 and getattr(exc, "exceptions", None):
        exc = exc.exceptions[0]
        depth += 1
    return f"{type(exc).__name__}: {exc}"


def _split_content(result):
    """把 CallToolResult 拆成文本与图像块，图像原样保留给 artifact_parser / ml。

    `get_camera_image` 这类工具直接返回裸 content 列表（不是 CallToolResult），两种都要吃下。
    """
    blocks = (result if isinstance(result, (list, tuple))
              else getattr(result, "content", None) or [])
    texts, images, raw = [], [], []
    for item in blocks:
        entry = {}
        text = getattr(item, "text", None)
        if text is not None:
            texts.append(str(text))
            entry = {"type": "text", "text": str(text)}
            raw.append(entry)
            continue
        data = getattr(item, "data", None)
        if data is not None:
            mime = (getattr(item, "mimeType", None) or getattr(item, "mime_type", None)
                    or "image/png")
            images.append({"data": str(data), "mime_type": str(mime)})
            raw.append({"type": "image", "mimeType": str(mime)})
    return texts, images, raw


def _adapt_tool_payload(name, payload):
    """真机字段 → la 读的字段；只补不删，原始 data 保持可见。

    真机 `get_joint_state` 回 `joints={name:{position,...}}`，la 的 probe 读 `positions`
    列表（probe.py:161）。缺这一层桥接，真机上一切正常也照样报 block。
    """
    data = payload.get("data")
    if name == "get_joint_state" and isinstance(data, dict):
        joints = data.get("joints")
        if isinstance(joints, dict) and not data.get("positions"):
            names = list(joints)

            def column(key):
                return [(joints[k] or {}).get(key) for k in names]

            data["names"] = names
            data["positions"] = column("position")
            data["velocities"] = column("velocity")
            data["efforts"] = column("effort")
            data["joint_dim"] = len(names)
    return payload


class McpSdkTransport:
    """官方 mcp SDK 的最小封装；每次调用建一个短会话，兼容 SDK 1.x 与 2.x。"""

    def __init__(self, url, token="", timeout_s=10.0):
        self.url = url
        self._token = token
        self.timeout_s = float(timeout_s)

    def _headers(self):
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _open(self):
        from mcp import ClientSession
        try:
            from mcp.client.streamable_http import streamablehttp_client as connect
            return ClientSession, connect
        except ImportError:
            pass
        try:
            from mcp.client.streamable_http import streamable_http_client as connect
        except Exception as exc:  # noqa: BLE001
            raise McpGatewayError(
                "MCP_SDK_MISSING: pip install mcp（本机已验证 mcp 2.3.0）") from exc
        return ClientSession, connect

    def _http_client(self):
        from mcp.client.streamable_http import create_mcp_http_client
        return create_mcp_http_client(headers=self._headers())

    async def _run(self, operation, timeout_s=None):
        ClientSession, connect = await self._open()
        limit = float(timeout_s or self.timeout_s)

        async def session():
            async with AsyncExitStack() as stack:
                parameters = inspect.signature(connect).parameters
                if "headers" in parameters:
                    connection = connect(self.url, headers=self._headers())
                elif "http_client" in parameters:
                    client = await stack.enter_async_context(self._http_client())
                    connection = connect(self.url, http_client=client)
                else:
                    raise McpGatewayError("MCP_SDK_UNSUPPORTED: transport signature")
                streams = await stack.enter_async_context(connection)
                sess = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
                await sess.initialize()
                return await operation(sess)

        return await asyncio.wait_for(session(), timeout=limit)

    def list_tools_sync(self):
        async def op(sess):
            listed = await sess.list_tools()
            return [str(tool.name) for tool in getattr(listed, "tools", []) or []]
        return asyncio.run(self._run(op))

    def call_tool_sync(self, name, arguments, timeout_s=None):
        async def op(sess):
            return await sess.call_tool(name, dict(arguments))
        return asyncio.run(self._run(op, timeout_s=timeout_s))


class McpGateway:
    """注入给 la 的网关；`transport=` 可换成任何提供 list_tools_sync/call_tool_sync 的对象。"""

    def __init__(self, url=None, token=None, *, token_env=DEFAULT_TOKEN_ENV,
                 url_env=DEFAULT_URL_ENV, timeout_s=10.0, transport=None):
        self.timeout_s = float(timeout_s)
        self._tools = None
        self.last_error = None
        if transport is not None:
            self._transport = transport
            self.url = url or "<injected>"
            return
        resolved = url or os.environ.get(url_env, "")
        if not resolved or not resolved.startswith(("http://", "https://")):
            raise McpGatewayError(
                f"MCP 地址未配置：传 url 或设置 {url_env}（形如 http://127.0.0.1:8765/mcp）")
        self.url = resolved
        self._token = token if token is not None else _env_token(token_env)
        self._transport = McpSdkTransport(resolved, token=self._token,
                                          timeout_s=self.timeout_s)

    def list_tools(self):
        """失败返回空表并记录 last_error，让 la 的 probe 报「缺少工具」而不是抛栈。"""
        try:
            tools = list(self._transport.list_tools_sync())
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"LIST_TOOLS_FAILED: {_describe(exc)}"
            return []
        self._tools = set(tools)
        return tools

    def call_tool(self, name, arguments=None, timeout_s=None):
        if not isinstance(name, str) or not name.strip():
            return _error("argument", "tool 名必须是非空字符串")
        known = self._known_tools()
        if not known:
            return _error("tools_unavailable", self.last_error or "tools/list 返回空工具表")
        if name not in known:
            return _error("unknown_tool", f"{name}: 不在 tools/list 中")
        try:
            result = self._transport.call_tool_sync(name, dict(arguments or {}),
                                                    timeout_s=timeout_s)
        except asyncio.TimeoutError:
            return _error("timeout", f"{name}: 超过 {timeout_s or self.timeout_s:g}s")
        except McpGatewayError:
            raise
        except Exception as exc:  # noqa: BLE001 - 网络/鉴权/协议错误一律结构化
            return _error("connection", f"{name}: {_describe(exc)}")
        tool_error = (result.get("isError") or result.get("is_error")) if isinstance(result, dict) else (
            getattr(result, "isError", False) or getattr(result, "is_error", False))
        if tool_error:
            return _error("tool_error", f"{name}: MCP isError=true")
        if isinstance(result, dict) and set(result) >= {"ok", "data"}:
            return _adapt_tool_payload(name, self._shape(name, result))
        texts, images, raw = _split_content(result)
        text = "\n".join(texts).strip()
        if not text:
            return {"ok": False, "data": None, "images": images, "raw_content": raw,
                    "error": {"kind": "protocol", "message": f"{name}: 空返回"}}
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return {"ok": False, "data": None, "images": images, "raw_content": raw,
                    "error": {"kind": "parse", "message": f"{name}: 文本不是 JSON: {exc}"}}
        if not isinstance(data, dict):
            return {"ok": False, "data": None, "images": images, "raw_content": raw,
                    "error": {"kind": "parse", "message": f"{name}: JSON 顶层不是对象"}}
        rejected = data.get("ok") is False
        return _adapt_tool_payload(name, {
            "ok": not rejected, "data": data, "images": images, "raw_content": raw,
            "error": {"kind": "tool_rejected",
                      "message": str(data.get("reason") or f"{name}: 工具拒绝")}
            if rejected else None})

    def close(self):
        close = getattr(self._transport, "close", None)
        if callable(close):
            close()

    def _known_tools(self):
        if self._tools is None:
            self.list_tools()
        return self._tools or set()

    @staticmethod
    def _shape(name, result):
        data = result.get("data")
        rejected = isinstance(data, dict) and data.get("ok") is False
        return {"ok": result.get("ok") is True and not rejected,
                "data": data if isinstance(data, dict) else None,
                "images": list(result.get("images") or []),
                "raw_content": list(result.get("raw_content") or []),
                "error": result.get("error") or ({"kind": "tool_rejected", "message": str(data.get("reason") or "工具拒绝")} if rejected else None)}
