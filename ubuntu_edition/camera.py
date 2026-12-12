"""Ubuntu 取图适配：同帧 JPEG、唯一 frame_id 与内容哈希。

优先使用遥操主机上的 ``lite_frame_service``（ROS 2 服务）；也支持官方
prime-lite MCP 的 ``get_camera_image``、直接订阅压缩图像话题以及读取离线快照
目录。不打开 /dev/video*，不抢占遥操或采集进程。
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import time

MAX_IMAGE_BYTES = 16 * 1024 * 1024
DEFAULT_MCP_URL = "http://127.0.0.1:8765/mcp"
DEFAULT_TOPICS = {
    "head": "/deepcybo/lite/camera/head/image_raw/compressed",
    "left": "/deepcybo/lite/camera/wrist_left/image_raw/compressed",
    "right": "/deepcybo/lite/camera/wrist_right/image_raw/compressed",
    "wrist_left": "/deepcybo/lite/camera/wrist_left/image_raw/compressed",
    "wrist_right": "/deepcybo/lite/camera/wrist_right/image_raw/compressed",
}
_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class CameraError(RuntimeError):
    """取图失败；调用方不得用旧帧冒充本次结果。"""


@dataclass(frozen=True)
class CapturedFrame:
    image_bytes: bytes
    frame: dict
    source: str = ""
    stamp_s: float | None = None
    detail: str = ""

    def metadata(self):
        data = dict(self.frame)
        data.update({"source": self.source, "stamp_s": self.stamp_s,
                     "bytes": len(self.image_bytes), "detail": self.detail})
        return data


def jpeg_size(data):
    """从 JPEG SOF 读宽高，不依赖 OpenCV/Pillow，也不解码像素。"""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4 or bytes(data[:2]) != b"\xff\xd8":
        raise CameraError("JPEG_INVALID: 缺少 SOI")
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
            raise CameraError("JPEG_INVALID: 段长度越界")
        if marker in _SOF_MARKERS:
            if length < 7:
                raise CameraError("JPEG_INVALID: SOF 段过短")
            height = int.from_bytes(view[index + 3:index + 5], "big")
            width = int.from_bytes(view[index + 5:index + 7], "big")
            if width <= 0 or height <= 0:
                raise CameraError("JPEG_INVALID: SOF 宽高为 0")
            return width, height
        index += length
    raise CameraError("JPEG_INVALID: 未找到 SOF 宽高")


def build_frame(image_bytes, camera, *, frame_id=None, width=None, height=None):
    """构造与 ``visual_language_agent.frames.bind_frame`` 兼容的帧元数据。"""
    if not isinstance(image_bytes, (bytes, bytearray)) or not 0 < len(image_bytes) <= MAX_IMAGE_BYTES:
        raise CameraError("FRAME_INVALID: 需要 1..16MiB JPEG 字节")
    data = bytes(image_bytes)
    parsed_width, parsed_height = jpeg_size(data)
    actual_width = parsed_width if width in (None, 0) else width
    actual_height = parsed_height if height in (None, 0) else height
    for name, value in (("width", actual_width), ("height", actual_height)):
        if type(value) is not int or not 0 < value <= 16384:
            raise CameraError(f"FRAME_INVALID: {name}")
    if (actual_width, actual_height) != (parsed_width, parsed_height):
        raise CameraError(
            f"FRAME_SIZE_MISMATCH: 服务报告 {actual_width}x{actual_height}，JPEG 为 "
            f"{parsed_width}x{parsed_height}；缩放/转码后必须重新生成元数据"
        )
    digest = hashlib.sha256(data).hexdigest()
    base = frame_id if isinstance(frame_id, str) and frame_id.strip() else "frame"
    unique_id = f"{base.strip()}@{digest[:12]}"[:128]
    if not isinstance(camera, str) or not camera.strip():
        raise CameraError("FRAME_INVALID: camera_id")
    return {"frame_id": unique_id, "camera_id": camera.strip(),
            "image_sha256": digest, "width": actual_width, "height": actual_height}


def _positive_timeout(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 60:
        raise CameraError("CAMERA_TIMEOUT_INVALID: 需要 0..60 秒")
    return float(value)


class FileFrameSource:
    """离线快照：目录中 latest.json + JPEG，供 Codex/无 ROS 环境验证。"""

    def __init__(self, directory, camera="head"):
        self.directory = Path(directory)
        self.camera = camera

    def _latest_file(self):
        candidates = [p for p in self.directory.iterdir()
                      if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg")]
        if not candidates:
            raise CameraError(f"CAMERA_EMPTY: {self.directory} 中没有 JPEG 快照")
        return max(candidates, key=lambda p: (p.stat().st_mtime, p.name))

    def capture(self):
        if not self.directory.is_dir():
            raise CameraError(f"CAMERA_DIR_NOT_FOUND: {self.directory}")
        manifest = {}
        manifest_path = self.directory / "latest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                raise CameraError(f"CAMERA_MANIFEST_INVALID: {exc}") from exc
            if not isinstance(manifest, dict):
                raise CameraError("CAMERA_MANIFEST_INVALID: 顶层必须是对象")
        file_name = manifest.get("file")
        if file_name:
            if not isinstance(file_name, str) or Path(file_name).name != file_name:
                raise CameraError("CAMERA_MANIFEST_INVALID: file 只能是文件名")
            path = self.directory / file_name
        else:
            path = self._latest_file()
        if not path.is_file() or path.suffix.lower() not in (".jpg", ".jpeg"):
            raise CameraError(f"CAMERA_FILE_INVALID: {path}")
        try:
            image_bytes = path.read_bytes()
        except OSError as exc:
            raise CameraError(f"CAMERA_READ_FAILED: {exc}") from exc
        if manifest.get("image_sha256"):
            digest = hashlib.sha256(image_bytes).hexdigest()
            if str(manifest["image_sha256"]).lower() != digest:
                raise CameraError("CAMERA_HASH_MISMATCH: 快照内容与 manifest 不一致")
        camera = manifest.get("camera") or self.camera
        if camera != self.camera:
            raise CameraError(f"CAMERA_MISMATCH: manifest 相机 {camera}，请求 {self.camera}")
        frame = build_frame(image_bytes, camera,
                            frame_id=manifest.get("frame_id") or path.stem,
                            width=manifest.get("width"), height=manifest.get("height"))
        stamp = manifest.get("stamp_s")
        if type(stamp) not in (int, float) or not math.isfinite(stamp):
            stamp = path.stat().st_mtime
        return CapturedFrame(image_bytes=image_bytes, frame=frame, source="file",
                             stamp_s=float(stamp), detail=str(path))


class Ros2FrameSource:
    """调用 lite_frame_service 的 CaptureFrame 服务，取得最新同帧 JPEG。"""

    def __init__(self, service="/lite_vision/frame/capture", camera="head", timeout_s=2.0):
        self.service = service
        self.camera = camera
        self.timeout_s = _positive_timeout(timeout_s)

    def capture(self):
        try:
            import rclpy
            from lite_vision_interfaces.srv import CaptureFrame
        except Exception as exc:  # noqa: BLE001 - 缺 ROS 2/接口包都要明确报错
            raise CameraError(
                "ROS2_UNAVAILABLE: 需要 source /opt/ros/<distro>/setup.bash 并构建 "
                "lite_vision_interfaces；" + f"{type(exc).__name__}: {exc}"
            ) from exc
        initialized = bool(rclpy.ok())
        node = None
        try:
            if not initialized:
                rclpy.init()
            node = rclpy.create_node("ubuntu_language_camera")
            client = node.create_client(CaptureFrame, self.service)
            if not client.wait_for_service(timeout_sec=self.timeout_s):
                raise CameraError(f"CAMERA_SERVICE_UNAVAILABLE: {self.service}")
            request = CaptureFrame.Request()
            request.camera = self.camera
            request.timeout_s = float(self.timeout_s)
            request.save_file = False
            request.save_path = ""
            future = client.call_async(request)
            rclpy.spin_until_future_complete(node, future, timeout_sec=self.timeout_s + 1.0)
            response = future.result()
            if response is None:
                raise CameraError("CAMERA_SERVICE_TIMEOUT: 未在期限内返回")
            if not response.ok:
                raise CameraError("CAMERA_SERVICE_FAILED: " + str(response.message or "unknown"))
            image_bytes = bytes(response.image)
            if not image_bytes:
                raise CameraError("CAMERA_EMPTY: 服务返回空图像")
            frame = build_frame(image_bytes, str(response.camera or self.camera),
                                frame_id=str(response.frame_id or "frame"),
                                width=int(response.width or 0), height=int(response.height or 0))
            return CapturedFrame(image_bytes=image_bytes, frame=frame, source="ros2_service",
                                 stamp_s=float(response.stamp_s or 0.0),
                                 detail=str(response.message or ""))
        except CameraError:
            raise
        except Exception as exc:  # noqa: BLE001 - ROS 2 异常转结构化错误
            raise CameraError(f"CAMERA_ROS2_ERROR: {type(exc).__name__}: {exc}") from exc
        finally:
            if node is not None:
                try:
                    node.destroy_node()
                except Exception:  # noqa: BLE001
                    pass
            if not initialized:
                try:
                    rclpy.shutdown()
                except Exception:  # noqa: BLE001
                    pass


class Ros2TopicFrameSource:
    """直接订阅 teleop/采集侧已发布的压缩图像话题。"""

    def __init__(self, topic="", camera="head", timeout_s=2.0):
        resolved = topic or DEFAULT_TOPICS.get(camera, "")
        if not resolved.startswith("/"):
            raise CameraError("CAMERA_TOPIC_INVALID: 需要 ROS 2 绝对话题名")
        self.topic = resolved
        self.camera = camera
        self.timeout_s = _positive_timeout(timeout_s)

    def capture(self):
        try:
            import rclpy
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import CompressedImage
        except Exception as exc:  # noqa: BLE001
            raise CameraError(
                "ROS2_UNAVAILABLE: 需要 source /opt/ros/<distro>/setup.bash；"
                + f"{type(exc).__name__}: {exc}"
            ) from exc
        initialized = bool(rclpy.ok())
        node = None
        try:
            if not initialized:
                rclpy.init()
            node = rclpy.create_node("ubuntu_language_camera_topic")
            received = []
            node.create_subscription(CompressedImage, self.topic,
                                     lambda message: received.append(message),
                                     qos_profile_sensor_data)
            deadline = time.monotonic() + self.timeout_s
            while not received and time.monotonic() < deadline:
                rclpy.spin_once(node, timeout_sec=min(0.1, max(0.0, deadline - time.monotonic())))
            if not received:
                raise CameraError(f"CAMERA_TOPIC_TIMEOUT: {self.topic} 在期限内没有新帧")
            message = received[0]
            image_bytes = bytes(message.data)
            if not image_bytes:
                raise CameraError("CAMERA_EMPTY: 话题帧为空")
            stamp = message.header.stamp
            stamp_s = float(stamp.sec) + float(stamp.nanosec) / 1e9 if stamp else None
            base_id = str(message.header.frame_id or self.camera)
            frame = build_frame(image_bytes, self.camera, frame_id=base_id)
            return CapturedFrame(image_bytes=image_bytes, frame=frame, source="ros2_topic",
                                 stamp_s=stamp_s, detail=self.topic)
        except CameraError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CameraError(f"CAMERA_ROS2_ERROR: {type(exc).__name__}: {exc}") from exc
        finally:
            if node is not None:
                try:
                    node.destroy_node()
                except Exception:  # noqa: BLE001
                    pass
            if not initialized:
                try:
                    rclpy.shutdown()
                except Exception:  # noqa: BLE001
                    pass


def _mcp_result_parts(result):
    """拆出 get_camera_image 的文本元数据与图像块，不依赖 SDK 的具体类型。"""
    blocks = getattr(result, "content", None)
    if blocks is None and isinstance(result, (list, tuple)):
        blocks = result
    if not blocks:
        raise CameraError("CAMERA_MCP_EMPTY: 工具没有返回内容")
    texts = []
    images = []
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
                raise CameraError("CAMERA_MCP_IMAGE_INVALID: 图像块缺少 base64")
            if mime and mime != "image/jpeg":
                raise CameraError(f"CAMERA_MCP_IMAGE_INVALID: 只接受 JPEG，收到 {mime}")
            try:
                images.append(base64.b64decode(data, validate=True))
            except (ValueError, TypeError) as exc:
                raise CameraError(f"CAMERA_MCP_IMAGE_INVALID: base64 无效: {exc}") from exc
    if not texts:
        raise CameraError("CAMERA_MCP_EMPTY: 缺少元数据文本")
    try:
        metadata = json.loads("\n".join(texts))
    except json.JSONDecodeError as exc:
        raise CameraError(f"CAMERA_MCP_METADATA_INVALID: {exc}") from exc
    if not isinstance(metadata, dict):
        raise CameraError("CAMERA_MCP_METADATA_INVALID: 顶层必须是对象")
    return metadata, images


def _mcp_call(url, token, name, arguments, timeout_s):
    """Call one prime-lite MCP tool. Imported lazily so file sources stay SDK-free."""
    try:
        import anyio
        from mcp import ClientSession
        from mcp.client.streamable_http import (
            create_mcp_http_client, streamable_http_client)
    except Exception as exc:  # noqa: BLE001 - 缺 mcp/anyio 必须明确报错
        raise CameraError(
            "MCP_SDK_UNAVAILABLE: 需要安装 mcp（本机验证 2.3.0）；"
            + f"{type(exc).__name__}: {exc}"
        ) from exc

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
        raise CameraError(f"CAMERA_MCP_TIMEOUT: {name} 超过 {timeout_s:g}s") from exc
    except CameraError:
        raise
    except Exception as exc:  # noqa: BLE001 - 网络/鉴权/协议错误统一结构化
        raise CameraError(f"CAMERA_MCP_ERROR: {type(exc).__name__}: {exc}") from exc


class McpFrameSource:
    """官方 prime-lite ``get_camera_image`` 的最新帧适配。

    每次 ``capture()`` 是一次独立的 MCP 调用；工具只缓存持续视频流的**最新帧**，
    因此返回的 ``age_s`` 是画面真实年龄，服务缺失/流停住会失败，不会拿旧帧冒充。
    一个实例只取一个相机；需要三路时分别调用。
    """

    def __init__(self, url=DEFAULT_MCP_URL, camera="head", *,
                 token="", token_env="LITE_MCP_TOKEN", timeout_s=5.0,
                 max_width=1280, quality=85, max_age_s=5.0, caller=None):
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise CameraError("CAMERA_MCP_URL_INVALID: 需要 http(s) MCP 地址")
        if camera not in DEFAULT_TOPICS:
            raise CameraError(f"CAMERA_NAME_INVALID: {camera}")
        if type(max_width) is not int or not 0 <= max_width <= 4096:
            raise CameraError("CAMERA_MAX_WIDTH_INVALID: 需要 0..4096 的整数（0=原图）")
        if type(quality) is not int or not 1 <= quality <= 95:
            raise CameraError("CAMERA_QUALITY_INVALID: 需要 1..95 的整数")
        if type(max_age_s) not in (int, float) or not math.isfinite(max_age_s) or max_age_s <= 0:
            raise CameraError("CAMERA_MAX_AGE_INVALID: 需要正数秒")
        if not isinstance(token, str):
            raise CameraError("CAMERA_TOKEN_INVALID: token 必须是字符串")
        if token_env:
            token = token or os.environ.get(token_env, "") or os.environ.get("MCP_AUTH_TOKEN", "")
        self.url = url
        self.camera = camera
        self.timeout_s = _positive_timeout(timeout_s)
        self.max_width = max_width
        self.quality = quality
        self.max_age_s = float(max_age_s)
        self._token = token
        self._caller = caller

    def _call_tool(self, name, arguments):
        if self._caller is not None:
            return self._caller(name, arguments, self.timeout_s)
        return _mcp_call(self.url, self._token, name, arguments, self.timeout_s)

    def capture(self):
        arguments = {"camera": self.camera, "max_width": self.max_width,
                     "quality": self.quality}
        result = self._call_tool("get_camera_image", arguments)
        if getattr(result, "is_error", False) or getattr(result, "isError", False):
            raise CameraError("CAMERA_MCP_TOOL_ERROR: get_camera_image 返回错误")
        metadata, images = _mcp_result_parts(result)
        if metadata.get("ok") is False:
            reason = metadata.get("reason") or metadata.get("error") or "工具拒绝"
            raise CameraError(f"CAMERA_MCP_FAILED: {reason}")
        entries = metadata.get("images")
        if not isinstance(entries, list):
            errors = metadata.get("errors")
            raise CameraError(f"CAMERA_MCP_FAILED: 没有 images 字段，errors={errors!r}")
        if len(entries) != 1 or len(images) != 1:
            raise CameraError(
                f"CAMERA_MCP_COUNT_MISMATCH: 请求 {self.camera}，"
                f"元数据 {len(entries)} 张、图像块 {len(images)} 张；一个实例只取单路")
        entry = entries[0]
        if not isinstance(entry, dict):
            raise CameraError("CAMERA_MCP_METADATA_INVALID: images[0] 必须是对象")
        reported_camera = entry.get("camera") or self.camera
        if reported_camera != self.camera:
            raise CameraError(
                f"CAMERA_MISMATCH: 工具返回 {reported_camera}，请求 {self.camera}")
        age_s = entry.get("age_s")
        if type(age_s) not in (int, float) or not math.isfinite(age_s) or age_s < 0:
            raise CameraError("CAMERA_MCP_METADATA_INVALID: age_s 缺失或无效")
        if age_s > self.max_age_s:
            raise CameraError(
                f"CAMERA_STALE_FRAME: 最新帧已 {age_s:.2f}s 旧，超过 {self.max_age_s:g}s")
        image_bytes = images[0]
        expected_bytes = entry.get("bytes")
        if expected_bytes is not None and expected_bytes != len(image_bytes):
            raise CameraError(
                "CAMERA_MCP_BYTES_MISMATCH: 元数据 "
                f"{expected_bytes}，实际 {len(image_bytes)}")
        width = entry.get("width")
        height = entry.get("height")
        frame = build_frame(image_bytes, self.camera, frame_id=f"mcp-{self.camera}",
                            width=width, height=height)
        latency_ms = entry.get("latency_ms")
        detail = (f"age_s={age_s:.3f}; latency_ms={latency_ms!r}; "
                  f"quality={entry.get('quality')!r}; source="
                  f"{entry.get('source_width')}x{entry.get('source_height')}")
        return CapturedFrame(image_bytes=image_bytes, frame=frame, source="mcp",
                             stamp_s=time.time() - float(age_s), detail=detail)


def make_camera_source(config):
    if config.backend == "none":
        return None
    if config.backend == "file":
        return FileFrameSource(config.directory, config.camera)
    if config.backend == "ros2_service":
        return Ros2FrameSource(config.service, config.camera, config.timeout_s)
    if config.backend == "ros2_topic":
        return Ros2TopicFrameSource(config.topic, config.camera, config.timeout_s)
    if config.backend == "mcp":
        token = os.environ.get(config.mcp_token_env, "") or os.environ.get("MCP_AUTH_TOKEN", "")
        return McpFrameSource(
            config.mcp_url, config.camera, token=token, token_env="",
            timeout_s=config.timeout_s, max_width=config.max_width,
            quality=config.quality, max_age_s=config.max_age_s)
    raise CameraError(f"CAMERA_BACKEND_UNKNOWN: {config.backend}")
