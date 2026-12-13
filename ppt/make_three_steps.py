"""生成三张对比图：原图 / 21 关键点 / 只留指尖+判定。"""

import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, ".pydeps"))
sys.path.insert(0, ROOT)

from zhike.vision import menu_locator as ml   # noqa: E402

SRC = os.path.join(ROOT, "vision-test-data", "photos-session1", "test1.jpg")
SESSION = os.path.join(ROOT, "vision-test-data", "session-manual.json")
OUTDIR = os.path.join(ROOT, "ppt", "figs")
SCALE = 2                      # 超采样，缩放后更清晰
CROP = (240, 110, 1160, 690)   # 只留手 + 三张卡

CONN = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
        (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15),
        (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]

WHITE = (255, 255, 255)
CYAN = (0, 226, 226)
YELLOW = (255, 212, 0)
ORANGE = (255, 138, 40)
FONT = r"C:\Windows\Fonts\msyh.ttc"


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except Exception:
        return ImageFont.load_default()


def pill(d, xy, text, fnt, fg, bg=(16, 20, 26, 220), pad=(16, 10)):
    x, y = xy
    b = d.textbbox((0, 0), text, font=fnt)
    d.rounded_rectangle([x, y, x + (b[2] - b[0]) + 2 * pad[0], y + (b[3] - b[1]) + 2 * pad[1]],
                        radius=10, fill=bg)
    d.text((x + pad[0], y + pad[1] - b[1]), text, font=fnt, fill=fg)


def main():
    import json
    os.makedirs(OUTDIR, exist_ok=True)
    with open(SESSION, encoding="utf-8") as f:
        sess = json.load(f)

    pil = Image.open(SRC).convert("RGB")
    pil = pil.resize((1280, round(pil.height * 1280 / pil.width)), Image.LANCZOS)
    full = np.asarray(pil)
    full_h, full_w = full.shape[:2]

    # 用全图做检测，再按裁剪框裁出来（保证坐标一致）
    live = ml.detect_cards(full, sess.get("tuning"), n_cards=3)
    brands = sess.get("brands") or ["可口可乐", "雪碧", "芬达"]
    cards = [dict(c, brand=brands[i] if i < len(brands) else f"卡{i}") for i, c in enumerate(live["cards"])]

    ml._ensure_pydeps()
    import mediapipe as mp
    marker = ml._get_task_landmarker(ml._find_task_model(), 0.10)
    res = marker.detect(mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=np.ascontiguousarray(full)))
    if not res.hand_landmarks:
        print("没检测到手")
        return 1
    pts = [(p.x * full_w, p.y * full_h) for p in res.hand_landmarks[0]]
    tip = pts[8]

    target, hit = None, "nearest"
    for c in cards:
        x0, y0, x1, y1 = c["bbox"]
        if x0 <= tip[0] <= x1 and y0 <= tip[1] <= y1:
            target, hit = c, "inside"
            break
    if target is None:
        target = min(cards, key=lambda c: ((tip[0] - c["cx"]) ** 2 + (tip[1] - c["cy"]) ** 2) ** 0.5)

    x0c, y0c, x1c, y1c = CROP
    crop = pil.crop(CROP)
    W = int((x1c - x0c) * SCALE)
    H = int((y1c - y0c) * SCALE)
    base = crop.resize((W, H), Image.LANCZOS)

    def S(p):
        return ((p[0] - x0c) * SCALE, (p[1] - y0c) * SCALE)

    # ① 原图
    base.save(os.path.join(OUTDIR, "step1_raw.png"))

    # ② 21 个关键点
    img2 = base.copy()
    d = ImageDraw.Draw(img2, "RGBA")
    for a, b in CONN:
        d.line([S(pts[a]), S(pts[b])], fill=(255, 255, 255, 200), width=7)
    for i, p in enumerate(pts):
        x, y = S(p)
        r = 11 if i in (0, 4, 8, 12, 16, 20) else 8
        d.ellipse([x - r, y - r, x + r, y + r], fill=YELLOW, outline=(18, 22, 28), width=3)
    img2.save(os.path.join(OUTDIR, "step2_points.png"))

    # ③ 只留指尖 + 判定
    img3 = base.copy()
    d = ImageDraw.Draw(img3, "RGBA")
    for c in cards:
        bx0, by0, bx1, by1 = c["bbox"]
        is_target = c is target
        d.rectangle([S((bx0, by0)), S((bx1, by1))],
                    outline=ORANGE if is_target else WHITE, width=9 if is_target else 4)
        if is_target:
            pill(d, (S((bx0, by0))[0] + 8, S((bx0, by0))[1] - 62),
                 f"判定：{c['brand']}", font(40), ORANGE)

    tx, ty = S(tip)
    d.line([tx - 70, ty, tx + 70, ty], fill=CYAN, width=10)
    d.line([tx, ty - 70, tx, ty + 70], fill=CYAN, width=10)
    d.ellipse([tx - 14, ty - 14, tx + 14, ty + 14], fill=CYAN)
    cx, cy = S((target["cx"], target["cy"]))
    for k in range(0, 30, 2):
        d.line([tx + (cx - tx) * k / 30, ty + (cy - ty) * k / 30,
                tx + (cx - tx) * (k + 1) / 30, ty + (cy - ty) * (k + 1) / 30],
               fill=ORANGE, width=6)
    img3.save(os.path.join(OUTDIR, "step3_verdict.png"))

    print("saved 3 figures to", OUTDIR, "size", W, "x", H)
    print("判定:", target["brand"], "命中方式:", hit, "指尖:", [round(v) for v in tip])
    return 0


if __name__ == "__main__":
    sys.exit(main())
