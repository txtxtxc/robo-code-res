#!/usr/bin/env python3
"""手部关键点 / 点状图 —— 独立可运行入口。

它回答的问题：画面里有几只人手、每只手的 21 个关键点分别在哪、骨架长什么样。
汇报、调试、以及"人是否伸手进入工作区"这类判断都可以直接吃它的输出。

为什么单独一个模块
    - 菜单判定只需要第 8 号点（食指指尖），其余 20 个点它拿完就丢；
      这里把**全部关键点**透出来，供 UI 画点/画骨架、供安全逻辑判断"有没有手"。
    - 独立跑、独立测：不依赖会话配置、不依赖菜单卡，任何一张有手的图都能用。

用法
    python3 zhike/vision/hand_vis.py --image 有手的图.jpg --debug 骨架.png
    python3 zhike/vision/hand_vis.py --image 有手的图.jpg --compact        # 给程序消费
    python3 zhike/vision/hand_vis.py --image 有手的图.jpg --hands 4        # 最多找 4 只手
    python3 zhike/vision/hand_vis.py --selfcheck                          # 不需要数据

契约（schema = "hand/1"）
    {"ok": true, "schema": "hand/1", "img_size": [w, h], "n_hands": 1,
     "hands": [{"index": 0, "handedness": "Right", "score": 0.97,
                "landmarks_norm": [[x, y, z], ... 21 个],
                "landmarks_px":   [[u, v], ... 21 个],
                "tip_px": [815, 331], "bbox": [x0,y0,x1,y1], "bbox_norm": [..]}],
     "warnings": []}
    关键点编号（MediaPipe 约定）：0 腕 → 4 拇指尖 → 8 食指尖 → 12 中指尖 → 16 无名指尖 → 20 小指尖。
    退出码：0 正常（即使没检测到手，也是 ok=true / n_hands=0）；2 参数错误；3 依赖缺失。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.dirname(os.path.dirname(HERE))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from menu_locator import (          # noqa: E402
        DEFAULT_OCCLUSION, _IMPORT_ERROR, _ascii_safe_path, _find_task_model,
        _load_downscaled,
    )
except Exception as _exc:
    print(json.dumps({"ok": False, "schema": "hand/1",
                      "reason": f"无法加载视觉模块: {type(_exc).__name__}: {_exc}"},
                     ensure_ascii=False))
    raise SystemExit(3)

if _IMPORT_ERROR:
    print(json.dumps({"ok": False, "schema": "hand/1",
                      "reason": f"依赖缺失（{_IMPORT_ERROR}）。先跑 bash zhike/vision/setup_linux.sh"},
                     ensure_ascii=False))
    raise SystemExit(3)

SCHEMA = "hand/1"
TIP_INDEX = 8

# MediaPipe 手部 21 点的连接关系（掌心 0 连到 1/5/9/13/17，每指 3 段 + 指尖）
HAND_CONNECTIONS: list[tuple[int, int]] = [
    (0, 1), (1, 2), (2, 3), (3, 4),                     # 拇指
    (0, 5), (5, 6), (6, 7), (7, 8),                     # 食指
    (9, 10), (10, 11), (11, 12), (5, 9),                # 中指
    (13, 14), (14, 15), (15, 16), (9, 13),              # 无名指
    (17, 18), (18, 19), (19, 20), (13, 17), (0, 17),    # 小指
]

_CACHE: dict[tuple, object] = {}


def _make_landmarker(model_path: str, conf: float, num_hands: int):
    """建一次、反复用（每帧重建会慢 60 倍）。"""
    key = (model_path, conf, num_hands)
    if key in _CACHE:
        return _CACHE[key]
    from mediapipe.tasks.python import vision
    from mediapipe.tasks.python.core.base_options import BaseOptions
    opts = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=_ascii_safe_path(model_path)),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=int(num_hands),
        min_hand_detection_confidence=float(conf),
    )
    marker = vision.HandLandmarker.create_from_options(opts)
    _CACHE[key] = marker
    return marker


def _bbox_of(px: list[list[float]], pad_frac: float = 0.06) -> list[float]:
    xs = [p[0] for p in px]
    ys = [p[1] for p in px]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    px_pad = (x1 - x0) * pad_frac + 2
    py_pad = (y1 - y0) * pad_frac + 2
    return [round(x0 - px_pad, 1), round(y0 - py_pad, 1),
            round(x1 + px_pad, 1), round(y1 + py_pad, 1)]


def detect(*, image: str, num_hands: int = 2, conf: float = 0.10,
           max_width: int = 0, model: str | None = None) -> dict:
    """检测所有手，返回契约 dict（含全部 21 点）。"""
    model_path = model or _find_task_model(None)
    if not model_path or not os.path.isfile(model_path):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": ("没有 hand_landmarker.task 模型：放到 zhike/vision/models/ "
                           "或用 bash zhike/vision/setup_linux.sh 自动下载")}
    if not os.path.isfile(image):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"图片不存在: {image}"}

    try:
        pil, img = _load_downscaled(image, int(max_width or DEFAULT_OCCLUSION["max_width"]))
    except Exception as e:
        return {"ok": False, "schema": SCHEMA, "status": "error", "reason": f"读图失败: {e}"}

    try:
        det = detect_np(img, model_path=model_path, conf=conf, num_hands=num_hands)
    except Exception as e:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"MediaPipe 检测失败: {type(e).__name__}: {e}"}
    h, w = img.shape[:2]
    out = _to_contract(det, h, w)
    out["_pil"] = pil
    return out


def detect_np(img, *, model_path: str | None = None, conf: float = 0.10,
              num_hands: int = 2):
    """在已经读进内存的图像数组上检测，返回 MediaPipe 原始结果（给其它模块复用）。"""
    import numpy as np
    model_path = model_path or _find_task_model(None)
    if not model_path or not os.path.isfile(model_path):
        raise RuntimeError("没有 hand_landmarker.task 模型")
    import mediapipe as mp
    marker = _make_landmarker(model_path, conf, num_hands)
    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(img))
    return marker.detect(mp_img)


def _to_contract(res, h: int, w: int) -> dict:
    """把 MediaPipe 结果转成 hand/1 契约（不含 _pil）。"""

    hands: list[dict] = []
    for i, lm in enumerate(getattr(res, "hand_landmarks", None) or []):
        norm = [[round(p.x, 5), round(p.y, 5), round(getattr(p, "z", 0.0), 5)] for p in lm]
        px = [[round(p.x * w, 1), round(p.y * h, 1)] for p in lm]
        hand: dict = {
            "index": i,
            "landmarks_norm": norm,
            "landmarks_px": px,
            "tip_px": px[TIP_INDEX] if len(px) > TIP_INDEX else None,
            "bbox": _bbox_of(px),
        }
        hb = getattr(res, "handedness", None) or []
        if i < len(hb) and hb[i]:
            c = hb[i][0]
            hand["handedness"] = getattr(c, "category_name", None)
            hand["score"] = round(float(getattr(c, "score", 0.0)), 3)
        hands.append(hand)

    out = {"ok": True, "schema": SCHEMA, "status": "ok",
           "img_size": [w, h], "n_hands": len(hands),
           "hands": hands, "warnings": []}
    if not hands:
        out["warnings"].append("没检测到手：手可能出画、被遮挡，或画面里确实没人")
    return out


def draw(pil, res: dict, *, points: bool = True, lines: bool = True):
    """画骨架/点状图：每只手一个颜色，指尖加十字，21 个点编号可选。"""
    from PIL import ImageDraw
    canvas = pil.convert("RGB").copy()
    d = ImageDraw.Draw(canvas)
    palette = [(0, 255, 255), (255, 80, 255), (255, 255, 0), (0, 255, 120)]
    for hand in res["hands"]:
        col = palette[hand["index"] % len(palette)]
        px = hand["landmarks_px"]
        if lines:
            for a, b in HAND_CONNECTIONS:
                if a < len(px) and b < len(px):
                    d.line([px[a][0], px[a][1], px[b][0], px[b][1]], fill=col, width=3)
        if points:
            for j, (u, v) in enumerate(px):
                r = 4 if j != TIP_INDEX else 7
                d.ellipse([u - r, v - r, u + r, v + r], fill=col, outline=(0, 0, 0))
        tip = hand.get("tip_px")
        if tip:
            u, v = tip
            d.line([u - 14, v, u + 14, v], fill=(255, 255, 255), width=2)
            d.line([u, v - 14, u, v + 14], fill=(255, 255, 255), width=2)
        lab = f"#{hand['index']} {hand.get('handedness') or '?'} " \
              f"{hand.get('score', 0):.2f}"
        x0, y0, _, _ = hand["bbox"]
        d.text((max(2, x0), max(2, y0 - 14)), lab, fill=col)
    if res.get("n_hands") is not None:
        d.text((8, 8), f"hands={res['n_hands']}", fill=(255, 255, 255))
    return canvas


# --------------------------------------------------------------------------- 自测

def selfcheck() -> int:
    """不需要真实照片：验证模型、Landmarker 可创建、绘制与契约字段都正确。"""
    fails = 0
    cases = []

    model = _find_task_model(None)
    ok_model = bool(model and os.path.isfile(model) and os.path.getsize(model) > 5_000_000)
    cases.append(("手部模型就位（>5MB）", ok_model,
                  f"{model} ({(os.path.getsize(model) / 1048576):.1f} MB)" if model else "未找到"))

    if ok_model:
        try:
            _make_landmarker(model, 0.10, 2)
            cases.append(("Landmarker 可创建（Tasks API）", True, "缓存已建立"))
        except Exception as e:
            cases.append(("Landmarker 可创建（Tasks API）", False, f"{type(e).__name__}: {e}"))

    cases.append(("21 点连接关系完整", len(HAND_CONNECTIONS) == 21 and len(
        {i for c in HAND_CONNECTIONS for i in c}) == 21,
        f"{len(HAND_CONNECTIONS)} 条连线覆盖 21 个点"))

    # 用合成关键点验证绘制与 bbox（不依赖检测）
    from PIL import Image
    import math
    fake_px = [[50 + 40 * math.cos(i / 21 * 2 * math.pi), 80 + 40 * math.sin(i / 21 * 2 * math.pi)]
               for i in range(21)]
    fake = {"n_hands": 1, "hands": [{"index": 0, "handedness": "Right", "score": 0.9,
                                     "landmarks_px": fake_px, "tip_px": fake_px[8],
                                     "bbox": _bbox_of(fake_px)}],
            "img_size": [200, 200]}
    try:
        canvas = draw(Image.new("RGB", (200, 200), (0, 0, 0)), fake)
        ink = sum(1 for p in canvas.getdata() if p != (0, 0, 0))
        ok_draw = ink > 500
        cases.append(("合成 21 点可绘制", ok_draw, f"着色像素 {ink}"))
        x0, y0, x1, y1 = fake["hands"][0]["bbox"]
        ok_box = x1 > x0 and y1 > y0
        cases.append(("bbox 由关键点算出且非空", ok_box, f"[{x0},{y0},{x1},{y1}]"))
    except Exception as e:
        cases.append(("合成 21 点可绘制", False, f"{type(e).__name__}: {e}"))

    print(f"手部关键点模块：{len(cases)} 项检查")
    for name, ok, extra in cases:
        if not ok:
            fails += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<26s} {extra}")
    print(f"\n自测结果：{'全部通过' if fails == 0 else f'{fails} 项失败'}")
    return 0 if fails == 0 else 1


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="手部关键点 / 骨架图 —— 独立入口")
    ap.add_argument("--image", help="有手的图片")
    ap.add_argument("--debug", help="输出骨架叠加图路径")
    ap.add_argument("--compact", action="store_true", help="单行 JSON（给程序消费）")
    ap.add_argument("--hands", type=int, default=2, help="最多检测几只手（默认 2）")
    ap.add_argument("--mp-conf", type=float, default=0.10,
                    help="检测置信度阈值（默认 0.10，手出画时更稳）")
    ap.add_argument("--max-width", type=int, default=0, help="下采样最大宽度")
    ap.add_argument("--no-points", action="store_true", help="叠加图不画点，只画连线")
    ap.add_argument("--no-lines", action="store_true", help="叠加图只画点，不画连线")
    ap.add_argument("--selfcheck", action="store_true", help="自测，不需要数据")
    a = ap.parse_args(argv)

    if a.selfcheck:
        return selfcheck()
    if not a.image:
        ap.error("缺少 --image（或用 --selfcheck）")

    out = detect(image=a.image, num_hands=max(1, a.hands), conf=a.mp_conf,
                 max_width=a.max_width or int(DEFAULT_OCCLUSION["max_width"]))
    pil = out.pop("_pil", None)
    if out.get("ok") and a.debug and pil is not None:
        try:
            draw(pil, out, points=not a.no_points, lines=not a.no_lines).save(a.debug)
            out["debug_image"] = os.path.abspath(a.debug)
        except Exception as e:
            out.setdefault("warnings", []).append(f"叠加图保存失败: {e}")
    print(json.dumps(out, ensure_ascii=False,
                     separators=(",", ":") if a.compact else None,
                     indent=None if a.compact else 2))
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
