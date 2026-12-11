"""Ubuntu 遥操版运行层。

共享理解核心仍在 ``visual_language_agent``；本包只提供 Ubuntu 平台适配：
ROS 2 同帧取图、ml 结果桥接、PhysBrain MCP 直连和无界面入口。
"""

from .camera import (
    CameraError,
    CapturedFrame,
    FileFrameSource,
    Ros2FrameSource,
    Ros2TopicFrameSource,
    build_frame,
    jpeg_size,
    make_camera_source,
)
from .config import CameraConfig, ConfigError, PhysBrainConfig, UbuntuConfig, load_config
from .physbrain import McpSdkTransport, PhysBrainClient, PhysBrainError
from .pipeline import UbuntuRuntime
from .vision import FileVisionProvider, VisionError

__all__ = [
    "CameraConfig",
    "CameraError",
    "CapturedFrame",
    "ConfigError",
    "FileFrameSource",
    "FileVisionProvider",
    "McpSdkTransport",
    "PhysBrainClient",
    "PhysBrainConfig",
    "PhysBrainError",
    "Ros2FrameSource",
    "Ros2TopicFrameSource",
    "UbuntuConfig",
    "UbuntuRuntime",
    "VisionError",
    "build_frame",
    "jpeg_size",
    "load_config",
    "make_camera_source",
]
