"""语言 Agent 与菜单定位之间的同帧接口（传输无关，纯字典）。

一次回合的数据流：
    frame = link.ingest(图片路径)          # 不可变帧文件 + frame_id/sha256/宽高
    raw   = link.resolve(frame)            # 契约：status/tip_reliable/target_name/target_id/tip_px
    observation = observation_from_ml(raw, frame, pending)
    agent.provide_vision(observation, frame=frame, image_bytes=link.frame_bytes(frame))

约定：
- tip_px 属于帧图像本身的原生像素坐标；这里不做缩放，帧分辨率与会话不一致时报 error。
- 没手/没指到 = unknown（让用户重指）；模型缺失/图片损坏/校准失效 = error（硬故障不伪装成没手）。
- 相机源可插拔：今天用照片走 ingest()；接相机后由采集循环把每帧交给 ingest()，
  frames_between() 按说话时间区间取帧。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
from collections import OrderedDict

from . import menu_locator as ml   # 先导入：它会注入 .pydeps，之后才能导入 numpy/Pillow

import numpy as np
from PIL import Image

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_STORE = os.path.join(_REPO_ROOT, "runtime", "vision", "frames")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp")


class VisionLink:
    """一个实例对应一场演示/一个会话；线程安全不在本层承诺，调用方串行使用。"""

    def __init__(self, session, *, frame_store_dir: str | None = None,
                 camera_id: str = "photo", max_frames: int = 256):
        if isinstance(session, str):
            with open(session, encoding="utf-8") as fh:
                session = json.load(fh)
        if not isinstance(session, dict) or not session.get("ok"):
            raise ValueError("VISION_SESSION_INVALID")
        size = session.get("img_size")
        if not isinstance(size, list) or len(size) != 2 or not all(isinstance(v, int) for v in size):
            raise ValueError("VISION_SESSION_INVALID: img_size")
        self._session = session
        self._camera_id = str(camera_id)
        self._store = os.path.abspath(frame_store_dir or DEFAULT_STORE)
        os.makedirs(self._store, exist_ok=True)
        self._frames: OrderedDict[str, dict] = OrderedDict()
        self._max_frames = int(max_frames)

    # ---------------------------------------------------------------- 帧

    def ingest(self, image_path: str, *, camera_id: str | None = None,
               captured_at_ms: int | None = None) -> dict:
        """读入一张图，登记为不可变帧；返回的字典可直接给 Agent 的 bind_frame。"""
        src = os.path.abspath(image_path)
        with open(src, "rb") as fh:
            data = fh.read()
        if not data:
            raise ValueError("VISION_IMAGE_EMPTY: " + src)
        digest = hashlib.sha256(data).hexdigest()
        width, height = Image.open(io.BytesIO(data)).size   # 解码失败会抛异常
        ext = os.path.splitext(src)[1].lower()
        if ext not in IMAGE_EXTS:
            ext = ".img"
        frame_id = uuid.uuid4().hex
        dest = os.path.join(self._store, frame_id + ext)
        with open(dest, "wb") as fh:
            fh.write(data)
        frame = {
            "frame_id": frame_id,
            "camera_id": str(camera_id or self._camera_id),
            "captured_at_ms": int(captured_at_ms) if captured_at_ms is not None
            else int(os.path.getmtime(src) * 1000),
            "image_path": dest,
            "image_sha256": digest,
            "width": int(width),
            "height": int(height),
        }
        self._frames[frame_id] = frame
        while len(self._frames) > self._max_frames:
            self._frames.popitem(last=False)   # 只淘汰索引；文件保留，语言侧可能还持有该帧
        return dict(frame)

    def frame_bytes(self, frame: dict) -> bytes:
        with open(frame["image_path"], "rb") as fh:
            data = fh.read()
        if hashlib.sha256(data).hexdigest() != frame["image_sha256"]:
            raise ValueError("VISION_FRAME_TAMPERED: " + frame["frame_id"])
        return data

    def frames_between(self, start_ms: int, end_ms: int) -> list[dict]:
        """按拍摄时间取帧（接相机后的主入口）；照片帧用文件修改时间。"""
        return [dict(f) for f in self._frames.values()
                if start_ms <= f["captured_at_ms"] <= end_ms]

    def latest_frame(self) -> dict | None:
        if not self._frames:
            return None
        return dict(next(reversed(self._frames.values())))

    # ---------------------------------------------------------------- 判定

    def resolve(self, frame: dict, reference: dict | None = None) -> dict:
        """在 frame 上跑菜单定位+指尖判定，返回 Agent 契约字典。

        reference 暂不参与判定：排序、左右、外观条件仍由 Agent 侧澄清，
        这里不假装验证了它们。
        """
        try:
            img = self._decode(frame)
        except (OSError, ValueError) as exc:
            return self._error("VISION_IMAGE_UNREADABLE: " + str(exc))
        sw, sh = self._session["img_size"]
        if frame["width"] != sw or frame["height"] != sh:
            return self._error(
                f"VISION_FRAME_SIZE_MISMATCH: frame {frame['width']}x{frame['height']} "
                f"!= session {sw}x{sh}")
        return self._normalize(ml.judge_with_session(img, self._session))

    def _decode(self, frame: dict) -> np.ndarray:
        img = Image.open(io.BytesIO(self.frame_bytes(frame))).convert("RGB")
        arr = np.asarray(img)
        if arr.shape[1] != frame["width"] or arr.shape[0] != frame["height"]:
            raise ValueError("FRAME_DECODE_SIZE_MISMATCH")
        return arr

    @staticmethod
    def _error(reason: str) -> dict:
        return {"status": "error", "tip_reliable": False, "reason": reason}

    @staticmethod
    def _normalize(result: dict) -> dict:
        status = result.get("status")
        if status not in ("unique", "ambiguous", "unknown", "error"):
            return VisionLink._error(f"VISION_RESULT_INVALID: {status!r}")
        if status == "error":
            return VisionLink._error(result.get("reason", "vision error"))
        out = {
            "status": status,
            "tip_reliable": result.get("tip_reliable") is True,
            "target_name": result.get("brand", result.get("target_name")),
            "target_id": result.get("card_id", result.get("target_id")),
            "reason": result.get("reason", ""),
        }
        tip = result.get("tip_px")
        if isinstance(tip, (list, tuple)) and len(tip) == 2:
            out["tip_px"] = [int(round(tip[0])), int(round(tip[1]))]
        if result.get("tip_warning"):
            out["tip_warning"] = result["tip_warning"]
        evidence = {k: result[k] for k in
                    ("hit", "card_pos_from", "dist", "limit", "tip_to_card_px", "limit_px")
                    if k in result}
        if evidence:
            out["evidence"] = evidence
        return out

    def close(self) -> None:
        self._frames.clear()
