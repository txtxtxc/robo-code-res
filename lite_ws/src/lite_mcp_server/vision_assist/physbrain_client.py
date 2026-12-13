"""调用 physbrain_mcp 的薄客户端（MCP over Streamable HTTP 的同步封装）。

为什么不用 HTTP 直连 Ollama：physbrain_mcp 已经把"提示词、坐标解析、标注图、并发
上限"打包成 ``pb_locate``，这里只当普通 MCP 客户端去连它，协议、版本、鉴权全由
两端的 mcp 库处理；两服务都走 MCP，部署时只多一个端口。

设计约束（与仓库口径一致）：**从不抛异常**，失败一律返回
``{"ok": false, "reason": "..."}``；探活结果缓存 ``probe_cache_s`` 秒，避免
capabilities 被高频调用时反复连模型侧。
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import pathlib
import time
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

from .config import PhysbrainConfig


def _sync_run(coro) -> Any:
    """在同步上下文里跑协程：没有运行中的事件循环就 asyncio.run，
    否则（工具可能被异步框架直接调用）丢到独立线程里跑，避免嵌套循环冲突。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(asyncio.run, coro).result()


@asynccontextmanager
async def _connect(url: str, headers: dict[str, str], timeout: float):
    """兼容 mcp v1（streamablehttp_client, 三条流）与 v2（streamable_http_client, 两条流）。"""
    try:
        from mcp.client.streamable_http import (  # type: ignore  # v2
            create_mcp_http_client,
            streamable_http_client,
        )
    except Exception:
        from mcp.client.streamable_http import streamablehttp_client  # type: ignore  # v1

        async with streamablehttp_client(url, headers=headers) as got:
            yield got[0], got[1]
        return
    http_client = create_mcp_http_client(headers=headers, timeout=timeout)
    async with http_client:
        async with streamable_http_client(url, http_client=http_client) as got:
            yield got[0], got[1]


def _mime_of(block: Any) -> str:
    """v1 客户端块用 mimeType，v2 用 mime_type；两个都认。"""
    return str(getattr(block, "mimeType", None)
               or getattr(block, "mime_type", None)
               or "image/jpeg")


def _split_result(res: Any) -> dict:
    """把 CallToolResult 拆成 文本JSON / 原始文本 / 图片(base64)。"""
    texts: list[str] = []
    images: list[dict[str, str]] = []
    for block in getattr(res, "content", None) or []:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            texts.append(text)
            continue
        data = getattr(block, "data", None)
        if isinstance(data, str):
            images.append({"mime": _mime_of(block), "data": data})
        elif isinstance(data, (bytes, bytearray)):
            images.append({"mime": _mime_of(block),
                           "data": base64.b64encode(bytes(data)).decode("ascii")})
    payload: dict | None = None
    for text in texts:
        try:
            got = json.loads(text)
        except Exception:
            continue
        if isinstance(got, dict):
            payload = got
            break
    out: dict = {"payload": payload, "texts": texts, "images": images,
                 "is_error": bool(getattr(res, "isError", False))}
    if payload is None:
        out["error"] = "tool returned no JSON object"
    return out


async def _call_tool_async(url: str, headers: dict[str, str], timeout: float,
                           tool: str, arguments: dict) -> dict:
    async def inner() -> dict:
        async with _connect(url, headers, timeout) as (read, write):
            from mcp import ClientSession  # 延迟 import：只用这台服务时才加载

            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool(tool, arguments,
                                              read_timeout_seconds=timeout)
                return _split_result(res)

    return await asyncio.wait_for(inner(), timeout)


class PhysbrainClient:
    """一个进程内复用的客户端：每次调用临时建会话（physbrain 侧并发上限是 1，
    常连反而占着队列），探活结果短期缓存。"""

    def __init__(self, cfg: PhysbrainConfig) -> None:
        self.cfg = cfg
        self._probe: dict | None = None
        self._probe_ts = 0.0
        self._same_host = urlparse(cfg.url).hostname in ("127.0.0.1", "localhost", "::1")

    def _headers(self) -> dict[str, str]:
        if self.cfg.token:
            return {"Authorization": f"Bearer {self.cfg.token}"}
        return {}

    def _call(self, tool: str, arguments: dict, *, timeout: float | None = None) -> dict:
        timeout = float(timeout or self.cfg.timeout_s)
        try:
            return _sync_run(_call_tool_async(self.cfg.url, self._headers(), timeout,
                                              tool, arguments))
        except asyncio.TimeoutError:
            return {"payload": None, "texts": [], "images": [], "is_error": True,
                    "error": f"timeout after {timeout:.0f}s talking to {self.cfg.url}"}
        except Exception as exc:
            return {"payload": None, "texts": [], "images": [], "is_error": True,
                    "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------ 探活
    def probe(self, *, max_age_s: float | None = None) -> dict:
        """capabilities 探活（带缓存）。返回 {reachable, error|capability, age_s}。"""
        max_age = self.cfg.probe_cache_s if max_age_s is None else float(max_age_s)
        if self._probe is not None and (time.time() - self._probe_ts) < max_age:
            return {**self._probe, "cached": True,
                    "age_s": round(time.time() - self._probe_ts, 1)}
        got = self._call("pb_capabilities", {}, timeout=self.cfg.probe_timeout_s)
        payload = got.get("payload") or {}
        if payload.get("ok"):
            cap = payload.get("capability") or {}
            result = {
                "reachable": True,
                "capability": cap.get("name"),
                "tools": payload.get("tools"),
                "model": payload.get("model"),
                "url": self.cfg.url,
            }
        else:
            result = {
                "reachable": False,
                "url": self.cfg.url,
                "error": payload.get("reason") or got.get("error") or "no response",
            }
        self._probe, self._probe_ts = result, time.time()
        return {**result, "cached": False, "age_s": 0.0}

    # ------------------------------------------------------------------ 定位
    def locate(self, target: str, *, image_path: str = "",
               image_base64: str = "", timeout_s: float | None = None) -> dict:
        """调 pb_locate。返回 physbrain 的 JSON（ok/point_pixels/...），附加
        ``_images``（标注图的 base64 列表，供直接内联转发）。

        image_path 由 physbrain 服务端自己打开，跨机部署时那头读不到我们的文件，
        所以非本机地址一律在这里读文件改走 image_base64。"""
        if image_path and not self._same_host:
            try:
                image_base64 = base64.b64encode(
                    pathlib.Path(image_path).read_bytes()).decode("ascii")
            except OSError as exc:
                return {"ok": False, "target": target,
                        "reason": f"cannot read local image {image_path}: {exc}"}
            image_path = ""
        args: dict[str, Any] = {"target": target}
        if image_path:
            args["image_path"] = image_path
        elif image_base64:
            args["image_base64"] = image_base64
        else:
            return {"ok": False, "reason": "locate needs image_path or image_base64"}
        got = self._call("pb_locate", args, timeout=timeout_s or self.cfg.timeout_s)
        payload = got.get("payload")
        if payload is None:
            return {"ok": False,
                    "reason": got.get("error") or "physbrain returned no JSON",
                    "target": target}
        if got.get("images"):
            payload["_images"] = [img["data"] for img in got["images"]]
        return payload

    def locate_point(self, target: str, *, image_path: str = "",
                     timeout_s: float | None = None) -> dict:
        """只要点：返回 {ok, point_pixels, image:{width,height}, reason}。"""
        res = self.locate(target, image_path=image_path, timeout_s=timeout_s)
        if not res.get("ok"):
            return {"ok": False, "reason": res.get("reason", "locate failed"),
                    "target": target}
        return {"ok": True, "target": target,
                "point_pixels": res.get("point_pixels"),
                "image": res.get("image"),
                "raw": res.get("raw")}
