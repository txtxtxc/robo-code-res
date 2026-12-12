"""Ubuntu 遥操版配置；端点和相机名可改，凭据只从环境变量读取。"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path

CAMERA_BACKENDS = ("mcp", "ros2_service", "ros2_topic", "file", "none")
CAMERA_NAMES = ("head", "wrist_left", "wrist_right", "left", "right")


class ConfigError(ValueError):
    """配置缺项或取值不合法。"""


@dataclass(frozen=True)
class CameraConfig:
    backend: str = "ros2_service"
    camera: str = "head"
    service: str = "/lite_vision/frame/capture"
    topic: str = ""
    timeout_s: float = 2.0
    directory: str = ""
    mcp_url: str = "http://127.0.0.1:8765/mcp"
    mcp_token_env: str = "LITE_MCP_TOKEN"
    max_width: int = 1280
    quality: int = 85
    max_age_s: float = 5.0


@dataclass(frozen=True)
class PhysBrainConfig:
    url: str = "http://127.0.0.1:8800/mcp"
    token: str = ""
    token_env: str = "PHYSBRAIN_MCP_TOKEN"
    timeout_s: float = 75.0
    dry_run: bool = True


@dataclass(frozen=True)
class UbuntuConfig:
    camera: CameraConfig = CameraConfig()
    physbrain: PhysBrainConfig = PhysBrainConfig()
    frame_save_dir: str = "runtime/ubuntu_edition/frames"


def _require_mapping(value, name):
    if not isinstance(value, dict):
        raise ConfigError(f"{name} 必须是对象")
    return value


def _check_keys(value, allowed, name):
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        raise ConfigError(f"{name} 含未知字段: {', '.join(unknown)}")


def _check_timeout(value, name):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 120:
        raise ConfigError(f"{name} 必须是 0..120 的有限数")


def camera_config_from_dict(raw):
    raw = _require_mapping(raw, "camera")
    _check_keys(raw, ("backend", "camera", "service", "topic", "timeout_s", "directory",
                      "mcp_url", "mcp_token_env", "max_width", "quality", "max_age_s"),
                "camera")
    backend = raw.get("backend", "ros2_service")
    if backend not in CAMERA_BACKENDS:
        raise ConfigError("camera.backend 只能是 " + ", ".join(CAMERA_BACKENDS))
    camera = raw.get("camera", "head")
    if not isinstance(camera, str) or not camera.strip() or len(camera) > 64:
        raise ConfigError("camera.camera 必须是非空字符串")
    if camera not in CAMERA_NAMES:
        raise ConfigError("camera.camera 只能是 " + ", ".join(CAMERA_NAMES))
    service = raw.get("service", "/lite_vision/frame/capture")
    if not isinstance(service, str) or not service.startswith("/"):
        raise ConfigError("camera.service 必须是 ROS 2 绝对服务名")
    topic = raw.get("topic", "")
    if not isinstance(topic, str):
        raise ConfigError("camera.topic 必须是字符串")
    if topic and not topic.startswith("/"):
        raise ConfigError("camera.topic 必须是 ROS 2 绝对话题名或留空")
    timeout_s = raw.get("timeout_s", 2.0)
    _check_timeout(timeout_s, "camera.timeout_s")
    directory = raw.get("directory", "")
    if not isinstance(directory, str):
        raise ConfigError("camera.directory 必须是字符串")
    if backend == "file" and not directory.strip():
        raise ConfigError("camera.backend=file 时必须提供 directory")
    mcp_url = raw.get("mcp_url", "http://127.0.0.1:8765/mcp")
    if not isinstance(mcp_url, str) or not mcp_url.startswith(("http://", "https://")):
        raise ConfigError("camera.mcp_url 必须是 http(s) 地址")
    mcp_token_env = raw.get("mcp_token_env", "LITE_MCP_TOKEN")
    if not isinstance(mcp_token_env, str) or not mcp_token_env.strip():
        raise ConfigError("camera.mcp_token_env 必须是非空环境变量名")
    max_width = raw.get("max_width", 1280)
    if type(max_width) is not int or not 0 <= max_width <= 4096:
        raise ConfigError("camera.max_width 必须是 0..4096 的整数（0=原图）")
    quality = raw.get("quality", 85)
    if type(quality) is not int or not 1 <= quality <= 95:
        raise ConfigError("camera.quality 必须是 1..95 的整数")
    max_age_s = raw.get("max_age_s", 5.0)
    if type(max_age_s) not in (int, float) or not math.isfinite(max_age_s) or max_age_s <= 0:
        raise ConfigError("camera.max_age_s 必须是正数秒")
    return CameraConfig(backend=backend, camera=camera, service=service, topic=topic,
                        timeout_s=float(timeout_s), directory=directory, mcp_url=mcp_url,
                        mcp_token_env=mcp_token_env, max_width=max_width,
                        quality=quality, max_age_s=float(max_age_s))


def physbrain_config_from_dict(raw):
    raw = _require_mapping(raw, "physbrain")
    _check_keys(raw, ("url", "token", "token_env", "timeout_s", "dry_run"), "physbrain")
    url = raw.get("url", "http://127.0.0.1:8800/mcp")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ConfigError("physbrain.url 必须是 http(s) 地址")
    token = raw.get("token", "")
    if not isinstance(token, str):
        raise ConfigError("physbrain.token 必须是字符串；建议留空并从环境变量读取")
    token_env = raw.get("token_env", "PHYSBRAIN_MCP_TOKEN")
    if not isinstance(token_env, str) or not token_env.strip():
        raise ConfigError("physbrain.token_env 必须是非空环境变量名")
    timeout_s = raw.get("timeout_s", 30.0)
    _check_timeout(timeout_s, "physbrain.timeout_s")
    dry_run = raw.get("dry_run", True)
    if type(dry_run) is not bool:
        raise ConfigError("physbrain.dry_run 必须是布尔值")
    return PhysBrainConfig(url=url, token=token, token_env=token_env,
                           timeout_s=float(timeout_s), dry_run=dry_run)


def load_config(path=None):
    """读取 JSON 配置；不给路径时返回全默认值（dry-run、ROS 2 服务取图）。"""
    if path is None:
        return UbuntuConfig()
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise ConfigError(f"无法读取配置 {source}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置不是合法 JSON: {exc}") from exc
    raw = _require_mapping(raw, "config")
    _check_keys(raw, ("camera", "physbrain", "frame_save_dir"), "config")
    camera = camera_config_from_dict(raw["camera"]) if "camera" in raw else CameraConfig()
    physbrain = physbrain_config_from_dict(raw["physbrain"]) if "physbrain" in raw else PhysBrainConfig()
    frame_save_dir = raw.get("frame_save_dir", "runtime/ubuntu_edition/frames")
    if not isinstance(frame_save_dir, str):
        raise ConfigError("frame_save_dir 必须是字符串")
    return UbuntuConfig(camera=camera, physbrain=physbrain, frame_save_dir=frame_save_dir)


def public_config(config):
    """用于日志/CLI 展示，绝不回显 token 明文。"""
    data = asdict(config)
    if data["physbrain"].get("token"):
        data["physbrain"]["token"] = "***"
    return data
