"""PhysBrain 直连适配：Ubuntu 本机通过 MCP Streamable HTTP 调用。

官方 PhysBrain 1.5 只公开 pb_capabilities / pb_locate（单目标定位），
不提供任务执行或轨迹规划。这里不会把定位结果说成已经执行任务。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path

MAX_IMAGE_BYTES = 16 * 1024 * 1024


class PhysBrainError(RuntimeError):
    """网络、鉴权、协议或工具调用失败。"""


def _content_text_and_images(result):
    texts, images = [], 0
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if text is not None:
            texts.append(str(text))
            continue
        if getattr(item, "data", None) is not None:
            images += 1
    return texts, images


class McpSdkTransport:
    """官方 mcp Python SDK 的最小封装；每次调用建立一个短会话。"""

    def __init__(self, url, token="", timeout_s=30.0):
        self.url = url
        self._token = token
        self.timeout_s = float(timeout_s)

    def _headers(self):
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _open(self):
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamablehttp_client as connect
        except ImportError:
            try:
                from mcp import ClientSession
                from mcp.client.streamable_http import streamable_http_client as connect
            except Exception as exc:  # noqa: BLE001
                raise PhysBrainError(
                    "PHYSBRAIN_SDK_MISSING: 先安装 mcp（见 ubuntu_edition/requirements-ubuntu.txt）"
                ) from exc
        return ClientSession, connect

    async def list_tools(self):
        ClientSession, connect = await self._open()
        try:
            async with connect(self.url, headers=self._headers()) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    listed = await session.list_tools()
            return [str(tool.name) for tool in getattr(listed, "tools", []) or []]
        except PhysBrainError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PhysBrainError(f"PHYSBRAIN_LIST_TOOLS_FAILED: {type(exc).__name__}: {exc}") from exc

    async def call_tool(self, name, arguments):
        ClientSession, connect = await self._open()
        try:
            async with connect(self.url, headers=self._headers()) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    called = await session.call_tool(name, dict(arguments))
        except PhysBrainError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PhysBrainError(f"PHYSBRAIN_CALL_FAILED: {name}: {type(exc).__name__}: {exc}") from exc
        texts, images = _content_text_and_images(called)
        text = "\n".join(texts).strip()
        data = None
        if text:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None
        ok = True
        if isinstance(data, dict) and data.get("ok") is False:
            ok = False
        return {"ok": ok, "data": data, "text": text, "image_blocks": images}

    def list_tools_sync(self):
        return asyncio.run(self.list_tools())

    def call_tool_sync(self, name, arguments):
        return asyncio.run(self.call_tool(name, arguments))


class PhysBrainClient:
    """对理解/规划结果做 PhysBrain 提交；默认 dry-run，只预览不联网。"""

    def __init__(self, config, transport=None, dry_run=None):
        self.config = config
        self.dry_run = config.dry_run if dry_run is None else bool(dry_run)
        self._transport = transport

    def _transport_or_create(self):
        if self._transport is None:
            token = self.config.token or os.environ.get(self.config.token_env, "")
            self._transport = McpSdkTransport(self.config.url, token=token,
                                              timeout_s=self.config.timeout_s)
        return self._transport

    def probe(self):
        if self.dry_run:
            return {"ok": True, "dry_run": True, "url": self.config.url,
                    "note": "dry-run 未联网；加 --live 才查询 pb_capabilities/tools"}
        transport = self._transport_or_create()
        capabilities = transport.call_tool_sync("pb_capabilities", {})
        tools = transport.list_tools_sync()
        return {"ok": bool(capabilities.get("ok")), "dry_run": False, "url": self.config.url,
                "capabilities": capabilities, "tools": tools}

    def locate(self, target, *, image_bytes=None, image_path=None):
        if not isinstance(target, str) or not target.strip() or len(target) > 500:
            raise PhysBrainError("PHYSBRAIN_TARGET_INVALID: 需要具体目标描述")
        if (image_bytes is None) == (image_path is None):
            raise PhysBrainError("PHYSBRAIN_IMAGE_REQUIRED: image_bytes 与 image_path 二选一")
        preview = {"tool": "pb_locate", "target": target.strip()}
        arguments = {"target": target.strip()}
        if image_bytes is not None:
            if not isinstance(image_bytes, (bytes, bytearray)) or not 0 < len(image_bytes) <= MAX_IMAGE_BYTES:
                raise PhysBrainError("PHYSBRAIN_IMAGE_INVALID: 需要 1..16MiB 图像字节")
            image_bytes = bytes(image_bytes)
            digest = hashlib.sha256(image_bytes).hexdigest()
            preview.update({"image_sha256": digest, "image_bytes": len(image_bytes), "image_form": "base64"})
            arguments["image_base64"] = base64.b64encode(image_bytes).decode("ascii")
        else:
            path = Path(image_path)
            if not path.is_file():
                raise PhysBrainError(f"PHYSBRAIN_IMAGE_NOT_FOUND: {path}")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            preview.update({"image_sha256": digest, "image_path": str(path), "image_form": "path"})
            arguments["image_path"] = str(path)
        if self.dry_run:
            return {"ok": True, "dry_run": True, "submitted": False,
                    "tool": "pb_locate", "arguments_preview": preview,
                    "execution_authorized": False}
        result = self._transport_or_create().call_tool_sync("pb_locate", arguments)
        return {"ok": bool(result.get("ok")), "dry_run": False, "submitted": True,
                "tool": "pb_locate", "target": target.strip(),
                "image": {"image_sha256": digest, "bytes": preview.get("image_bytes")},
                "result": result.get("data") if result.get("data") is not None else result.get("text"),
                "image_blocks": result.get("image_blocks", 0),
                "execution_authorized": False}

    def submit_goal(self, goal, *, image_bytes=None, image_path=None):
        """提交已规划的目标；pb_locate 只定位第一个目标，不执行整段任务。"""
        if not isinstance(goal, dict):
            raise PhysBrainError("GOAL_INVALID")
        instruction_zh = goal.get("instruction_zh")
        instruction_en = goal.get("instruction_en")
        if goal.get("status") != "task_ready":
            return {"ok": False, "submitted": False, "reason": "TASK_NOT_READY",
                    "goal_status": goal.get("status"), "execution_authorized": False,
                    "instruction_zh": instruction_zh, "instruction_en": instruction_en}
        item = goal.get("item") or {}
        target = goal.get("target") or {}
        phrase = target.get("target_description") or target.get("description")
        if not phrase:
            name = item.get("english_name") or item.get("display_name") or item.get("item_id")
            if not name:
                return {"ok": False, "submitted": False, "reason": "TARGET_MISSING",
                        "execution_authorized": False}
            phrase = f"the {name}"
        if image_bytes is None and image_path is None:
            return {"ok": False, "submitted": False, "reason": "IMAGE_REQUIRED",
                    "target": phrase, "instruction_zh": instruction_zh,
                    "instruction_en": instruction_en, "execution_authorized": False,
                    "note": "pb_locate 需要同帧图像；先取图再提交。"}
        result = self.locate(phrase, image_bytes=image_bytes, image_path=image_path)
        result.update({"goal_status": goal.get("status"), "quantity": goal.get("quantity"),
                       "instruction_zh": instruction_zh, "instruction_en": instruction_en,
                       "locates_one_instance": True,
                       "note": "官方 PhysBrain 1.5 只做单目标定位，不执行取放任务；"
                               "此结果不代表机器人运动授权。"})
        return result

    def call_tool(self, name, arguments=None, *, live=False):
        """显式调用已发现的工具；不猜测任务工具的参数结构。"""
        arguments = dict(arguments or {})
        if not isinstance(name, str) or not name.strip():
            raise PhysBrainError("PHYSBRAIN_TOOL_INVALID")
        if self.dry_run or not live:
            return {"ok": True, "dry_run": True, "submitted": False,
                    "tool": name, "arguments_preview": arguments,
                    "execution_authorized": False}
        transport = self._transport_or_create()
        tools = transport.list_tools_sync()
        if name not in tools:
            return {"ok": False, "submitted": False, "tool": name,
                    "reason": "TOOL_NOT_AVAILABLE", "tools": tools,
                    "execution_authorized": False}
        result = transport.call_tool_sync(name, arguments)
        return {"ok": bool(result.get("ok")), "dry_run": False, "submitted": True,
                "tool": name, "result": result.get("data") if result.get("data") is not None
                else result.get("text"), "image_blocks": result.get("image_blocks", 0),
                "execution_authorized": False}
