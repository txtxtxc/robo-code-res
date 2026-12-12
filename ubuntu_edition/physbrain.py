"""PhysBrain 直连适配：Ubuntu 本机通过 MCP Streamable HTTP 调用。

当前比赛端点只开放 pb_capabilities / pb_locate 两个工具；模型本身具备的
场景描述、多目标、步骤规划等基础能力未在该端点开放，不能当作可用接口。
这里只做单目标定位，不会把定位结果说成已经执行任务。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import json
import os
from contextlib import AsyncExitStack
from pathlib import Path

MAX_IMAGE_BYTES = 12_000_000  # 官方限制：单张 12 MB，base64 前的原始字节
_MIME_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg"}


class PhysBrainError(RuntimeError):
    """网络、鉴权、协议或工具调用失败。"""


def _content_text_and_images(result):
    texts, images = [], []
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        if text is not None:
            texts.append(str(text))
            continue
        data = getattr(item, "data", None)
        if data is not None:
            mime = getattr(item, "mimeType", None) or getattr(item, "mime_type", None) or "image/png"
            images.append({"data": str(data), "mime_type": str(mime)})
    return texts, images


def _save_annotated_images(images, directory):
    """保存 pb_locate 标注图；未给目录时不静默丢弃。"""
    if not images or directory is None:
        return []
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    saved = []
    for index, image in enumerate(images):
        raw = _decode_annotated(image)
        mime = str(image.get("mime_type") or "image/png")
        suffix = _MIME_SUFFIX.get(mime.lower(), ".bin")
        digest = hashlib.sha256(raw).hexdigest()
        path = target / f"annotated-{digest[:12]}-{index}{suffix}"
        path.write_bytes(raw)
        saved.append({"path": str(path), "mime_type": mime,
                      "bytes": len(raw), "sha256": digest})
    return saved


def _decode_annotated(image):
    data = image.get("data") if isinstance(image, dict) else None
    if not isinstance(data, str) or not data.strip():
        raise PhysBrainError("PHYSBRAIN_ANNOTATED_INVALID: 标注图内容缺失")
    compact = "".join(data.split())
    if compact.startswith("data:") and "," in compact:
        compact = compact.split(",", 1)[1]
    try:
        raw = base64.b64decode(compact, validate=True)
    except (ValueError, TypeError) as exc:
        raise PhysBrainError("PHYSBRAIN_ANNOTATED_INVALID: 标注图不是有效 base64") from exc
    if not raw:
        raise PhysBrainError("PHYSBRAIN_ANNOTATED_INVALID: 标注图为空")
    return raw


class McpSdkTransport:
    """官方 mcp Python SDK 的最小封装；每次调用建立一个短会话。"""

    def __init__(self, url, token="", timeout_s=75.0):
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

    async def _run(self, operation, failure_code):
        ClientSession, connect = await self._open()

        async def run_session():
            async with AsyncExitStack() as stack:
                parameters = inspect.signature(connect).parameters
                if "headers" in parameters:
                    connection = connect(self.url, headers=self._headers())
                elif "http_client" in parameters:
                    client = await stack.enter_async_context(self._http_client())
                    connection = connect(self.url, http_client=client)
                else:
                    raise PhysBrainError("PHYSBRAIN_SDK_UNSUPPORTED: MCP transport signature")
                streams = await stack.enter_async_context(connection)
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
                await session.initialize()
                return await operation(session)

        try:
            return await asyncio.wait_for(run_session(), timeout=self.timeout_s)
        except asyncio.TimeoutError as exc:
            raise PhysBrainError(
                f"PHYSBRAIN_TIMEOUT: {failure_code} 超过 {self.timeout_s:g}s；"
                "冷启动可能需 30-60s，可先预热或调大 physbrain.timeout_s"
            ) from exc
        except PhysBrainError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PhysBrainError(f"{failure_code}: {type(exc).__name__}: {exc}") from exc

    def _http_client(self):
        # SDK 2.x moved request headers from connect() to its HTTP client.
        from mcp.client.streamable_http import create_mcp_http_client
        return create_mcp_http_client(headers=self._headers())

    async def list_tools(self):
        listed = await self._run(
            lambda session: session.list_tools(), "PHYSBRAIN_LIST_TOOLS_FAILED")
        return [str(tool.name) for tool in getattr(listed, "tools", []) or []]

    async def call_tool(self, name, arguments):
        called = await self._run(
            lambda session: session.call_tool(name, dict(arguments)),
            f"PHYSBRAIN_CALL_FAILED: {name}")
        texts, images = _content_text_and_images(called)
        text = "\n".join(texts).strip()
        data = None
        if text:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                data = None
        # A protocol-level tool error takes precedence over payload JSON.
        is_error = bool(getattr(called, "isError", False)
                        or getattr(called, "is_error", False))
        ok = not is_error
        if isinstance(data, dict) and data.get("ok") is False:
            ok = False
        return {"ok": ok, "is_error": is_error, "data": data, "text": text,
                "image_blocks": len(images), "images": images}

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

    def locate(self, target, *, image_bytes=None, image_path=None,
               server_image_path=None, annotated_dir=None):
        if not isinstance(target, str) or not target.strip() or len(target) > 500:
            raise PhysBrainError("PHYSBRAIN_TARGET_INVALID: 需要具体目标描述")
        provided = [value for value in (image_bytes, image_path, server_image_path)
                    if value is not None]
        if len(provided) != 1:
            raise PhysBrainError(
                "PHYSBRAIN_IMAGE_REQUIRED: image_bytes、image_path、server_image_path 三选一")
        preview = {"tool": "pb_locate", "target": target.strip()}
        arguments = {"target": target.strip()}
        digest = None
        if image_bytes is not None:
            if (not isinstance(image_bytes, (bytes, bytearray))
                    or not 0 < len(image_bytes) <= MAX_IMAGE_BYTES):
                raise PhysBrainError("PHYSBRAIN_IMAGE_INVALID: 需要 1..12MB 图像字节（base64 前）")
            image_bytes = bytes(image_bytes)
            digest = hashlib.sha256(image_bytes).hexdigest()
            preview.update({"image_sha256": digest, "image_bytes": len(image_bytes),
                            "image_form": "base64"})
            arguments["image_base64"] = base64.b64encode(image_bytes).decode("ascii")
        elif image_path is not None:
            path = Path(image_path)
            if not path.is_file():
                raise PhysBrainError(f"PHYSBRAIN_IMAGE_NOT_FOUND: {path}")
            size = path.stat().st_size
            if not 0 < size <= MAX_IMAGE_BYTES:
                raise PhysBrainError(
                    "PHYSBRAIN_IMAGE_INVALID: 本地图像必须为 1..12MB（base64 前）")
            image_bytes = path.read_bytes()
            digest = hashlib.sha256(image_bytes).hexdigest()
            preview.update({"image_sha256": digest, "image_bytes": len(image_bytes),
                            "image_path": str(path), "image_form": "base64_from_local_file"})
            arguments["image_base64"] = base64.b64encode(image_bytes).decode("ascii")
        else:
            path = server_image_path
            if not isinstance(path, str) or not path.startswith("/") or len(path) > 4096:
                raise PhysBrainError(
                    "PHYSBRAIN_SERVER_PATH_INVALID: 需要服务端绝对路径（如 /tmp/frame.jpg）")
            preview.update({"image_sha256": None, "image_path": path,
                            "image_form": "server_path",
                            "note": "image_path 只认服务端 /tmp；远程调用应改用 image_base64"})
            arguments["image_path"] = path
        if self.dry_run:
            return {"ok": True, "dry_run": True, "submitted": False,
                    "tool": "pb_locate", "arguments_preview": preview,
                    "execution_authorized": False}
        result = self._transport_or_create().call_tool_sync("pb_locate", arguments)
        data = result.get("data")
        images = result.get("images") or []
        annotated = _save_annotated_images(images, annotated_dir)
        retry_after_s = data.get("retry_after_s") if isinstance(data, dict) else None
        reason = str(data.get("reason", "")) if isinstance(data, dict) else ""
        return {"ok": bool(result.get("ok")), "dry_run": False, "submitted": True,
                "tool": "pb_locate", "target": target.strip(),
                "image": {"image_sha256": digest, "bytes": preview.get("image_bytes"),
                          "form": preview["image_form"]},
                "result": data if data is not None else result.get("text"),
                "image_blocks": len(images),
                "annotated_images": annotated,
                "annotated_note": None if annotated or not images else
                "PhysBrain 返回了标注图，但未指定 annotated_dir，未落盘复核",
                "retry_after_s": retry_after_s,
                "busy": retry_after_s is not None or "busy" in reason.lower(),
                "execution_authorized": False}

    def submit_goal(self, goal, *, image_bytes=None, image_path=None,
                    server_image_path=None, annotated_dir=None):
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
        if image_bytes is None and image_path is None and server_image_path is None:
            return {"ok": False, "submitted": False, "reason": "IMAGE_REQUIRED",
                    "target": phrase, "instruction_zh": instruction_zh,
                    "instruction_en": instruction_en, "execution_authorized": False,
                    "note": "pb_locate 需要同帧图像；先取图再提交。"}
        result = self.locate(phrase, image_bytes=image_bytes, image_path=image_path,
                             server_image_path=server_image_path,
                             annotated_dir=annotated_dir)
        result.update({"goal_status": goal.get("status"), "quantity": goal.get("quantity"),
                       "instruction_zh": instruction_zh, "instruction_en": instruction_en,
                       "locates_one_instance": True,
                       "note": "当前比赛端点只开放 pb_capabilities/pb_locate；"
                               "此结果只代表单目标定位，不代表完整任务已被 PhysBrain 接受"
                               "或机器人已投递。"})
        return result

    def call_tool(self, name, arguments=None, *, live=False, annotated_dir=None):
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
        images = result.get("images") or []
        annotated = _save_annotated_images(images, annotated_dir)
        return {"ok": bool(result.get("ok")), "dry_run": False, "submitted": True,
                "tool": name, "result": result.get("data") if result.get("data") is not None
                else result.get("text"), "image_blocks": len(images),
                "annotated_images": annotated,
                "execution_authorized": False}
