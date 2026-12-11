"""Ubuntu 无界面运行时：语音文本/ASR 终稿 → 同帧取图 → ml 桥接。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from visual_language_agent.agent import UnderstandingAgent

from .camera import CameraError, make_camera_source
from .config import UbuntuConfig
from .vision import FileVisionProvider, VisionError


def _safe_name(value):
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or ""))[:48]
    return cleaned or "x"


@dataclass
class UbuntuRuntime:
    config: UbuntuConfig
    camera: object | None = None

    def __post_init__(self):
        if self.camera is None and self.config.camera.backend != "none":
            self.camera = make_camera_source(self.config.camera)

    def _save_frame(self, captured, snapshot):
        root_text = (self.config.frame_save_dir or "").strip()
        if not root_text:
            return None
        root = Path(root_text).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        name = (f"{_safe_name(snapshot.get('session_id'))}_"
                f"{_safe_name(snapshot.get('turn_id'))}_"
                f"{_safe_name(captured.frame['frame_id'])}.jpg")
        destination = root / name
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(captured.image_bytes)
        temporary.replace(destination)
        return str(destination)

    def _finish_visual_turn(self, agent, snapshot, *, vision_result=None, save_frame=True):
        if snapshot.get("state") != "waiting_vision":
            return snapshot
        if self.camera is None:
            snapshot["ubuntu"] = {"camera": {"status": "not_configured"},
                                  "note": "当前版本未配置取图；可先用文字明确物品"}
            return snapshot
        try:
            captured = self.camera.capture()
        except CameraError as exc:
            snapshot["ubuntu"] = {"camera": {"status": "error", "reason": str(exc)},
                                  "note": "未取到新帧；不会用旧帧代替"}
            return snapshot
        saved = self._save_frame(captured, snapshot) if save_frame else None
        info = {"camera": captured.metadata(), "saved_frame": saved, "vision": "pending"}
        if vision_result is not None:
            try:
                observation = FileVisionProvider(vision_result).observe(captured, snapshot)
                updated = agent.provide_vision(observation, frame=captured.frame,
                                               image_bytes=captured.image_bytes)
                info["vision"] = "provided"
                info["vision_result"] = str(vision_result)
                if updated.get("ignored_observation"):
                    info["vision"] = "ignored"
                    info["vision_error"] = updated["ignored_observation"]
                updated["ubuntu"] = info
                return updated
            except (VisionError, ValueError, KeyError, TypeError) as exc:
                info["vision"] = "error"
                info["vision_error"] = str(exc)
        snapshot["ubuntu"] = info
        return snapshot

    def understand_text(self, text, *, session_id, turn_id, order_version=0,
                        vision_result=None, save_frame=True):
        agent = UnderstandingAgent()
        snapshot = agent.start_turn(text, session_id=session_id, turn_id=turn_id,
                                    order_version=order_version)
        return self._finish_visual_turn(agent, snapshot, vision_result=vision_result,
                                        save_frame=save_frame)

    def understand_capture(self, capture, *, order_version=0, vision_result=None, save_frame=True):
        agent = UnderstandingAgent()
        snapshot = agent.start_capture(capture, order_version=order_version)
        return self._finish_visual_turn(agent, snapshot, vision_result=vision_result,
                                        save_frame=save_frame)
