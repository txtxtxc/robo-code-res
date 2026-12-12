"""Prime-lite camera frames for the voice handoff.

The official ``get_camera_image`` MCP tool returns one JPEG plus metadata for
one camera. This module turns that into immutable frames (``frame_id`` +
``image_sha256`` + actual JPEG size), keeps a bounded local cache for the
controller page, and never substitutes a stale frame when capture fails.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import threading
import time
from collections import OrderedDict

DEFAULT_MCP_URL = "http://127.0.0.1:8765/mcp"
ALLOWED_CAMERAS = ("head", "wrist_left", "wrist_right")
_CAMERA_ALIASES = {"left": "wrist_left", "right": "wrist_right"}
MAX_IMAGE_BYTES = 16 * 1024 * 1024
_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class CameraError(RuntimeError):
    def __init__(self, message: str, kind: str = "camera_unavailable", status: int = 503):
        super().__init__(message)
        self.kind = kind
        self.status = status


def normalize_camera(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise CameraError("camera 必须是非空字符串", "camera_invalid", 400)
    value = name.strip().lower()
    value = _CAMERA_ALIASES.get(value, value)
    if value not in ALLOWED_CAMERAS:
        raise CameraError(
            "camera 只能是 head / wrist_left / wrist_right（或 left / right）",
            "camera_invalid", 400)
    return value


def jpeg_size(data: bytes) -> tuple[int, int]:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4 or bytes(data[:2]) != b"\xff\xd8":
        raise CameraError("JPEG_INVALID: 缺少 SOI", "camera_frame_invalid", 502)
    view = bytes(data)
    index = 2
    total = len(view)
    while index + 3 < total:
        if view[index] != 0xFF:
            index += 1
            continue
        while index < total and view[index] == 0xFF:
            index += 1
        if index >= total:
            break
        marker = view[index]
        index += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        if index + 1 >= total:
            break
        length = int.from_bytes(view[index:index + 2], "big")
        if length < 2 or index + length > total:
            raise CameraError("JPEG_INVALID: 段长度越界", "camera_frame_invalid", 502)
        if marker in _SOF_MARKERS:
            if length < 7:
                raise CameraError("JPEG_INVALID: SOF 段过短", "camera_frame_invalid", 502)
            height = int.from_bytes(view[index + 3:index + 5], "big")
            width = int.from_bytes(view[index + 5:index + 7], "big")
            if width <= 0 or height <= 0:
                raise CameraError("JPEG_INVALID: SOF 宽高为 0", "camera_frame_invalid", 502)
            return width, height
        index += length
    raise CameraError("JPEG_INVALID: 未找到 SOF 宽高", "camera_frame_invalid", 502)


def _result_parts(result):
    blocks = getattr(result, "content", None)
    if blocks is None and isinstance(result, (list, tuple)):
        blocks = result
    if not blocks:
        raise CameraError("CAMERA_MCP_EMPTY: 工具没有返回内容", "camera_protocol", 502)
    texts, images = [], []
    for block in blocks:
        kind = getattr(block, "type", None)
        if kind == "text":
            value = getattr(block, "text", None)
            if value is not None:
                texts.append(str(value))
        elif kind == "image":
            data = getattr(block, "data", None)
            mime = (getattr(block, "mime_type", None)
                    or getattr(block, "mimeType", None) or "")
            if not isinstance(data, str) or not data:
                raise CameraError("CAMERA_MCP_IMAGE_INVALID: 图像块缺少 base64", "camera_protocol", 502)
            if mime and mime != "image/jpeg":
                raise CameraError(
                    f"CAMERA_MCP_IMAGE_INVALID: 只接受 JPEG，收到 {mime}", "camera_protocol", 502)
            try:
                images.append(base64.b64decode(data, validate=True))
            except (ValueError, TypeError) as exc:
                raise CameraError(
                    f"CAMERA_MCP_IMAGE_INVALID: base64 无效: {exc}", "camera_protocol", 502) from exc
    if not texts:
        raise CameraError("CAMERA_MCP_EMPTY: 缺少元数据文本", "camera_protocol", 502)
    try:
        metadata = json.loads("\n".join(texts))
    except json.JSONDecodeError as exc:
        raise CameraError(
            f"CAMERA_MCP_METADATA_INVALID: {exc}", "camera_protocol", 502) from exc
    if not isinstance(metadata, dict):
        raise CameraError("CAMERA_MCP_METADATA_INVALID: 顶层必须是对象", "camera_protocol", 502)
    return metadata, images


def mcp_call(url: str, token: str, name: str, arguments: dict, timeout_s: float):
    try:
        import anyio
        from mcp import ClientSession
        from mcp.client.streamable_http import (
            create_mcp_http_client, streamable_http_client)
    except Exception as exc:  # noqa: BLE001
        raise CameraError(
            "MCP_SDK_UNAVAILABLE: 需要安装 mcp（本机验证 2.3.0）；"
            + f"{type(exc).__name__}: {exc}", "camera_mcp_unavailable", 503) from exc

    async def run():
        headers = {"Authorization": f"Bearer {token}"} if token else None
        with anyio.fail_after(timeout_s):
            if headers:
                client = create_mcp_http_client(headers=headers)
                async with client:
                    async with streamable_http_client(url, http_client=client) as streams:
                        async with ClientSession(streams[0], streams[1]) as session:
                            await session.initialize()
                            return await session.call_tool(name, dict(arguments))
            async with streamable_http_client(url) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    return await session.call_tool(name, dict(arguments))

    try:
        return anyio.run(run)
    except TimeoutError as exc:
        raise CameraError(
            f"CAMERA_MCP_TIMEOUT: {name} 超过 {timeout_s:g}s", "camera_timeout", 504) from exc
    except CameraError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise CameraError(
            f"CAMERA_MCP_ERROR: {type(exc).__name__}: {exc}", "camera_mcp_unavailable", 503) from exc


class CameraBridge:
    """One MCP call = one camera's newest frame; cache keeps metadata + JPEG."""

    def __init__(self, url=None, token="", token_env="LITE_MCP_TOKEN", *,
                 timeout_s=5.0, max_width=960, quality=85, max_age_s=5.0,
                 max_frames=120, max_bytes=96 * 1024 * 1024, caller=None, clock=None):
        self.url = str(url or os.environ.get("ATLAS_CAMERA_MCP_URL")
                       or os.environ.get("LITE_MCP_URL") or DEFAULT_MCP_URL)
        if not self.url.startswith(("http://", "https://")):
            raise CameraError("CAMERA_MCP_URL_INVALID: 需要 http(s) 地址", "camera_config", 400)
        if not isinstance(token, str):
            raise CameraError("CAMERA_TOKEN_INVALID: token 必须是字符串", "camera_config", 400)
        if token_env and not token:
            token = (os.environ.get(token_env, "")
                     or os.environ.get("MCP_AUTH_TOKEN", ""))
        if type(max_width) is not int or not 0 <= max_width <= 4096:
            raise CameraError("max_width 必须是 0..4096 的整数", "camera_config", 400)
        if type(quality) is not int or not 1 <= quality <= 95:
            raise CameraError("quality 必须是 1..95 的整数", "camera_config", 400)
        if type(max_age_s) not in (int, float) or not math.isfinite(max_age_s) or max_age_s <= 0:
            raise CameraError("max_age_s 必须是正数秒", "camera_config", 400)
        self.token = token
        self.timeout_s = float(timeout_s)
        self.max_width = max_width
        self.quality = quality
        self.max_age_s = float(max_age_s)
        self.max_frames = int(max_frames)
        self.max_bytes = int(max_bytes)
        self._caller = caller
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._mcp_lock = threading.Lock()
        self._cache_lock = threading.RLock()
        self._frames: OrderedDict[str, dict] = OrderedDict()
        self._latest: dict[str, str] = {}
        self._pinned: set[str] = set()
        self.status = "idle"
        self.last_error: str | None = None
        self.last_capture_at_ms: int | None = None
        self.last_latency_ms: float | None = None
        self.last_trigger: str | None = None
        self._cache_bytes = 0

    # ------------------------------------------------------------- capture

    def _call_tool(self, name, arguments):
        if self._caller is not None:
            return self._caller(name, arguments, self.timeout_s)
        return mcp_call(self.url, self.token, name, arguments, self.timeout_s)

    def capture(self, camera="head", *, trigger="manual") -> list[dict]:
        camera = normalize_camera(camera)
        arguments = {"camera": camera, "max_width": self.max_width,
                     "quality": self.quality}
        started = time.monotonic()
        try:
            with self._mcp_lock:
                result = self._call_tool("get_camera_image", arguments)
            if getattr(result, "is_error", False) or getattr(result, "isError", False):
                raise CameraError("CAMERA_MCP_TOOL_ERROR: get_camera_image 返回错误",
                                  "camera_mcp_unavailable", 502)
            metadata, images = _result_parts(result)
            if metadata.get("ok") is False:
                reason = metadata.get("reason") or metadata.get("error") or "工具拒绝"
                raise CameraError(f"CAMERA_MCP_FAILED: {reason}",
                                  "camera_mcp_unavailable", 503)
            entries = metadata.get("images")
            if not isinstance(entries, list):
                raise CameraError(
                    f"CAMERA_MCP_FAILED: 没有 images 字段，errors={metadata.get('errors')!r}",
                    "camera_protocol", 502)
            if len(entries) != 1 or len(images) != 1:
                raise CameraError(
                    f"CAMERA_MCP_COUNT_MISMATCH: 请求 {camera}，"
                    f"元数据 {len(entries)} 张、图像块 {len(images)} 张；一次只取单路",
                    "camera_protocol", 502)
            entry = entries[0]
            if not isinstance(entry, dict):
                raise CameraError("CAMERA_MCP_METADATA_INVALID: images[0] 必须是对象",
                                  "camera_protocol", 502)
            reported = normalize_camera(entry.get("camera") or camera)
            if reported != camera:
                raise CameraError(
                    f"CAMERA_MISMATCH: 工具返回 {reported}，请求 {camera}",
                    "camera_protocol", 502)
            age_s = entry.get("age_s")
            if type(age_s) not in (int, float) or not math.isfinite(age_s) or age_s < 0:
                raise CameraError("CAMERA_MCP_METADATA_INVALID: age_s 缺失或无效",
                                  "camera_protocol", 502)
            if age_s > self.max_age_s:
                raise CameraError(
                    f"CAMERA_STALE_FRAME: 最新帧已 {age_s:.2f}s 旧，超过 {self.max_age_s:g}s",
                    "camera_stale", 409)
            raw = images[0]
            if not 0 < len(raw) <= MAX_IMAGE_BYTES:
                raise CameraError("CAMERA_MCP_IMAGE_INVALID: JPEG 字节数越界",
                                  "camera_protocol", 502)
            expected = entry.get("bytes")
            if expected is not None and expected != len(raw):
                raise CameraError(
                    "CAMERA_MCP_BYTES_MISMATCH: 元数据 "
                    f"{expected}，实际 {len(raw)}", "camera_protocol", 502)
            width, height = jpeg_size(raw)
            reported_width = entry.get("width")
            reported_height = entry.get("height")
            if reported_width not in (None, width) or reported_height not in (None, height):
                raise CameraError(
                    f"FRAME_SIZE_MISMATCH: 服务报告 {reported_width}x{reported_height}，"
                    f"JPEG 为 {width}x{height}", "camera_protocol", 502)
            digest = hashlib.sha256(raw).hexdigest()
            received_at = self._clock()
            captured_at = received_at - int(round(float(age_s) * 1000))
            frame = {
                "frame_id": f"mcp-{camera}@{digest[:12]}",
                "camera_id": camera,
                "image_sha256": digest,
                "width": width,
                "height": height,
                "mime": "image/jpeg",
                "bytes": len(raw),
                "captured_at_ms": captured_at,
                "received_at_ms": received_at,
                "age_s": round(float(age_s), 3),
                "latency_ms": entry.get("latency_ms"),
                "source_width": entry.get("source_width"),
                "source_height": entry.get("source_height"),
                "quality": entry.get("quality"),
                "trigger": trigger,
                "content_verification": "sha256_verified",
            }
            saved = self._store(frame, raw)
            latency = (time.monotonic() - started) * 1000
            with self._cache_lock:
                self.status = "ready"
                self.last_error = None
                self.last_capture_at_ms = received_at
                self.last_latency_ms = round(latency, 1)
                self.last_trigger = trigger
            return [saved]
        except CameraError as exc:
            with self._cache_lock:
                self.status = "error" if self.status != "ready" else self.status
                self.last_error = f"{exc.kind}: {exc}"
            raise
        except Exception as exc:  # noqa: BLE001
            with self._cache_lock:
                self.status = "error"
                self.last_error = f"camera_internal: {type(exc).__name__}: {exc}"
            raise CameraError(
                f"CAMERA_INTERNAL: {type(exc).__name__}: {exc}",
                "camera_internal", 500) from exc

    def capture_all(self, cameras=ALLOWED_CAMERAS, *, trigger="manual") -> dict:
        frames, errors = [], []
        for camera in cameras:
            try:
                frames.extend(self.capture(camera, trigger=trigger))
            except CameraError as exc:
                errors.append({"camera": camera, "error": str(exc), "kind": exc.kind})
        if not frames:
            raise CameraError(
                "所有相机取图失败：" + "; ".join(e["error"] for e in errors),
                "camera_unavailable", 503)
        return {"frames": [public_frame(frame) for frame in frames], "errors": errors}

    # --------------------------------------------------------------- cache

    def _store(self, frame: dict, raw: bytes) -> dict:
        frame = dict(frame)
        frame["_image"] = raw
        with self._cache_lock:
            existing = self._frames.get(frame["frame_id"])
            if existing is not None:
                self._cache_bytes -= existing["bytes"]
                self._frames.pop(frame["frame_id"], None)
            self._frames[frame["frame_id"]] = frame
            self._latest[frame["camera_id"]] = frame["frame_id"]
            self._cache_bytes += frame["bytes"]
            while len(self._frames) > self.max_frames or self._cache_bytes > self.max_bytes:
                removed = False
                for frame_id, old in self._frames.items():
                    if frame_id in self._pinned:
                        continue
                    self._frames.pop(frame_id, None)
                    self._cache_bytes -= old["bytes"]
                    removed = True
                    break
                if not removed:
                    break
        return frame

    def get(self, frame_id: str) -> dict | None:
        if not isinstance(frame_id, str):
            return None
        with self._cache_lock:
            frame = self._frames.get(frame_id)
            return dict(frame) if frame is not None else None

    def latest(self, camera="head", *, max_age_s: float | None = None) -> dict | None:
        camera = normalize_camera(camera)
        with self._cache_lock:
            frame_id = self._latest.get(camera)
            frame = self._frames.get(frame_id) if frame_id else None
            if frame is None:
                return None
            if max_age_s is not None and self._clock() - frame["captured_at_ms"] > max_age_s * 1000:
                return None
            return dict(frame)

    def frame_near(self, at_ms: int, camera="head", *, window_ms=2500) -> dict | None:
        camera = normalize_camera(camera)
        with self._cache_lock:
            candidates = [
                frame for frame in self._frames.values()
                if frame["camera_id"] == camera
                and abs(frame["captured_at_ms"] - int(at_ms)) <= window_ms
            ]
        if not candidates:
            return None
        candidates.sort(key=lambda frame: (abs(frame["captured_at_ms"] - int(at_ms)),
                                           frame["captured_at_ms"]))
        return dict(candidates[0])

    def pin(self, frame_id: str, pinned: bool = True) -> None:
        with self._cache_lock:
            if pinned:
                self._pinned.add(frame_id)
            else:
                self._pinned.discard(frame_id)

    def snapshot(self) -> dict:
        with self._cache_lock:
            recent = [public_frame(frame) for frame in reversed(list(self._frames.values()))][:12]
            latest = {}
            for camera in ALLOWED_CAMERAS:
                frame_id = self._latest.get(camera)
                frame = self._frames.get(frame_id) if frame_id else None
                if frame is not None:
                    latest[camera] = public_frame(frame)
            return {
                "status": self.status,
                "mcp_url": self.url,
                "last_error": self.last_error,
                "last_capture_at_ms": self.last_capture_at_ms,
                "last_latency_ms": self.last_latency_ms,
                "last_trigger": self.last_trigger,
                "cameras": list(ALLOWED_CAMERAS),
                "max_age_s": self.max_age_s,
                "cache": {
                    "frames": len(self._frames),
                    "bytes": self._cache_bytes,
                    "pinned": len(self._pinned),
                    "max_frames": self.max_frames,
                    "max_bytes": self.max_bytes,
                },
                "latest": latest,
                "recent": recent,
            }


def public_frame(frame: dict) -> dict:
    data = {key: value for key, value in frame.items() if not key.startswith("_")}
    data["url"] = "/api/camera/frame?frame_id=" + frame["frame_id"]
    return data
