"""ml 结果桥接：结果文件必须回传它实际分析的同一帧。"""
from __future__ import annotations

import json
from pathlib import Path

from visual_language_agent.frames import observation_from_ml


class VisionError(RuntimeError):
    """ml 结果缺失、格式错误或与本次取帧不一致。"""


class FileVisionProvider:
    """读取 ml/Codex 写出的结果 JSON，并绑定到本次捕获的原始帧。

    期望格式::

        {"frame": {"frame_id": "...", "image_sha256": "...", "camera_id": "head",
                    "width": 1280, "height": 720},
         "result": {"status": "unique", "target_name": "雪碧", "target_id": 2,
                    "tip_reliable": true, "tip_px": [640, 360]}}

    不提供 frame 回显时拒绝，避免把“另一张图”的结果冒充同帧证据。
    """

    def __init__(self, path):
        self.path = Path(path)

    def _read(self):
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            raise VisionError(f"VISION_RESULT_NOT_FOUND: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise VisionError(f"VISION_RESULT_INVALID: {exc}") from exc
        if not isinstance(payload, dict):
            raise VisionError("VISION_RESULT_INVALID: 顶层必须是对象")
        frame = payload.get("frame")
        if not isinstance(frame, dict):
            raise VisionError("VISION_FRAME_MISSING: 结果必须回传 frame_id 和 image_sha256")
        raw = payload.get("result", payload)
        if not isinstance(raw, dict):
            raise VisionError("VISION_RESULT_INVALID: result 必须是对象")
        if raw.get("status") not in ("unique", "ambiguous", "unknown", "error"):
            raise VisionError("VISION_RESULT_INVALID: status")
        return frame, raw

    @staticmethod
    def _verify_frame(expected, received):
        for key in ("frame_id", "image_sha256"):
            if not received.get(key):
                raise VisionError(f"VISION_FRAME_MISSING: {key}")
            if received[key] != expected[key]:
                raise VisionError(f"VISION_FRAME_MISMATCH: {key}")
        for key in ("camera_id", "width", "height"):
            if key in received and received[key] != expected[key]:
                raise VisionError(f"VISION_FRAME_MISMATCH: {key}")

    def observe(self, captured, pending):
        received_frame, raw = self._read()
        self._verify_frame(captured.frame, received_frame)
        try:
            return observation_from_ml(raw, captured.frame, pending)
        except (ValueError, KeyError, TypeError) as exc:
            raise VisionError(f"VISION_BIND_FAILED: {exc}") from exc
