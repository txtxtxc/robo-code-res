"""配置：一份 YAML + 环境变量覆盖。

设计口径与 physbrain_mcp 一致：会随赛场变化的量都进配置（端口、token、physbrain
地址、沙箱目录、guard 决策文件、mediapipe 依赖目录），代码里不留硬编码。
环境变量优先级最高：

    VISION_ASSIST_CONFIG            配置文件路径（默认 config/vision_assist.yaml）
    VISION_ASSIST_HOST/PORT         监听地址与端口
    VISION_ASSIST_MCP_TOKEN         Bearer token（逗号分隔可给多个）
    VISION_ASSIST_PHYSBRAIN_URL     physbrain_mcp 的 MCP 地址
    VISION_ASSIST_PHYSBRAIN_TOKEN   连 physbrain 用的 Bearer token
                                    （未设时回退到 PHYSBRAIN_MCP_URL / PHYSBRAIN_MCP_TOKEN，
                                     与 physbrain 自带的联调变量同名，部署时只配一份）
    VISION_ASSIST_IMAGE_ALLOW_DIRS  图片读写的沙箱目录（冒号分隔）
    VISION_ASSIST_GUARD_DECISION_FILE  guard/1 决策文件路径（只读）
    VISION_ASSIST_MEDIAPIPE_DEPS    mediapipe 隔离依赖目录（--target 安装的那个）
    VISION_ASSIST_TASK_MODEL        hand_landmarker.task 模型路径
"""

from __future__ import annotations

import os
import pathlib
from dataclasses import dataclass, field

DEFAULT_CONFIG = pathlib.Path(__file__).resolve().parent.parent / "config" / "vision_assist.yaml"


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8810
    path: str = "/mcp"
    tokens: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()


@dataclass
class PhysbrainConfig:
    """连 physbrain_mcp 的客户端参数（不是本服务的监听参数）。"""

    url: str = "http://127.0.0.1:8800/mcp"
    token: str = ""
    timeout_s: float = 90.0        # pb_locate 在 2B 模型上通常 2-6 s，留足排队时间
    probe_timeout_s: float = 8.0   # 探活：还要等 physbrain 内部对 Ollama 的 5 s 连接超时
    probe_cache_s: float = 15.0


@dataclass
class ImagesConfig:
    allow_dirs: tuple[str, ...] = ("/tmp",)
    max_width: int = 960           # 处理前统一缩到这个宽度以内（与 attach 模块默认口径一致）


@dataclass
class GuardConfig:
    decision_file: str = "/tmp/guard_decision.json"
    stale_after_s: float = 10.0    # 决策文件超过这个年龄就标记 stale（30 fps 下 10 s 已很宽）


@dataclass
class MediapipeConfig:
    deps_dir: str = ""             # 隔离安装 mediapipe 的 --target 目录；空=用系统环境
    task_model: str = ""           # 空=自动找 attach/models/hand_landmarker.task


@dataclass
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    physbrain: PhysbrainConfig = field(default_factory=PhysbrainConfig)
    images: ImagesConfig = field(default_factory=ImagesConfig)
    guard: GuardConfig = field(default_factory=GuardConfig)
    mediapipe: MediapipeConfig = field(default_factory=MediapipeConfig)


def _defaults() -> Config:
    return Config()


def _split_dirs(value: str) -> tuple[str, ...]:
    return tuple(d for d in (part.strip() for part in value.split(":")) if d)


def load_config(path: str | os.PathLike | None = None) -> Config:
    """读 YAML，应用环境变量覆盖。缺文件时用内置默认值（不报错，便于快速试跑）。"""
    cfg = _defaults()
    target = pathlib.Path(path or os.environ.get("VISION_ASSIST_CONFIG", DEFAULT_CONFIG))

    if target.is_file():
        import yaml

        raw = yaml.safe_load(target.read_text()) or {}
        srv = raw.get("server") or {}
        cfg.server = ServerConfig(
            host=str(srv.get("host", cfg.server.host)),
            port=int(srv.get("port", cfg.server.port)),
            path=str(srv.get("path", cfg.server.path)),
            tokens=tuple(str(t) for t in (srv.get("tokens") or ()) if str(t).strip()),
            allowed_hosts=tuple(str(h) for h in (srv.get("allowed_hosts") or ()) if str(h).strip()),
        )
        pb = raw.get("physbrain") or {}
        cfg.physbrain = PhysbrainConfig(
            url=str(pb.get("url", cfg.physbrain.url)).rstrip("/"),
            token=str(pb.get("token", cfg.physbrain.token)),
            timeout_s=float(pb.get("timeout_s", cfg.physbrain.timeout_s)),
            probe_timeout_s=float(pb.get("probe_timeout_s", cfg.physbrain.probe_timeout_s)),
            probe_cache_s=float(pb.get("probe_cache_s", cfg.physbrain.probe_cache_s)),
        )
        im = raw.get("images") or {}
        cfg.images = ImagesConfig(
            allow_dirs=tuple(str(d) for d in (im.get("allow_dirs") or cfg.images.allow_dirs)
                             if str(d).strip()),
            max_width=int(im.get("max_width", cfg.images.max_width)),
        )
        gd = raw.get("guard") or {}
        cfg.guard = GuardConfig(
            decision_file=str(gd.get("decision_file", cfg.guard.decision_file)),
            stale_after_s=float(gd.get("stale_after_s", cfg.guard.stale_after_s)),
        )
        mp = raw.get("mediapipe") or {}
        cfg.mediapipe = MediapipeConfig(
            deps_dir=str(mp.get("deps_dir", cfg.mediapipe.deps_dir) or ""),
            task_model=str(mp.get("task_model", cfg.mediapipe.task_model) or ""),
        )

    # --- 环境变量覆盖（最高优先级）---
    if host := os.environ.get("VISION_ASSIST_HOST"):
        cfg.server.host = host
    if port := os.environ.get("VISION_ASSIST_PORT"):
        cfg.server.port = int(port)
    env_tokens = [t.strip() for t in os.environ.get("VISION_ASSIST_MCP_TOKEN", "").split(",")
                  if t.strip()]
    if env_tokens:
        cfg.server.tokens = tuple(env_tokens)
    url = (os.environ.get("VISION_ASSIST_PHYSBRAIN_URL")
           or os.environ.get("PHYSBRAIN_MCP_URL"))
    if url:
        cfg.physbrain.url = url.rstrip("/")
    token = (os.environ.get("VISION_ASSIST_PHYSBRAIN_TOKEN")
             or os.environ.get("PHYSBRAIN_MCP_TOKEN"))
    if token:
        cfg.physbrain.token = token
    if dirs := os.environ.get("VISION_ASSIST_IMAGE_ALLOW_DIRS"):
        cfg.images.allow_dirs = _split_dirs(dirs)
    if decision := os.environ.get("VISION_ASSIST_GUARD_DECISION_FILE"):
        cfg.guard.decision_file = decision
    if deps := os.environ.get("VISION_ASSIST_MEDIAPIPE_DEPS"):
        cfg.mediapipe.deps_dir = deps
    if model := os.environ.get("VISION_ASSIST_TASK_MODEL"):
        cfg.mediapipe.task_model = model
    return cfg
