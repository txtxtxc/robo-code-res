"""生成一张「所有点位」示意图（v2）：本帧实时定位卡片 + 21 关键点 + 指尖 + 判定连线。"""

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
OUT = os.path.join(ROOT, "ppt", "点位示意图_test1.png")

HAND_CONNECTIONS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
                    (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15),
                    (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]

FONT_PATH = r"C:\Windows\Fonts\msyh.ttc"


def font(size):
    try:
        return ImageFont.truetype(FONT_PATH, size)
    except Exception:
        return ImageFont.load_default()


WHITE = (255, 255, 255)
CYAN = (0, 225, 225)
YELLOW = (255, 214, 0)
MAGENTA = (255, 90, 205)
ORANGE = (255, 138, 40)
GREY = (150, 162, 175)
PANEL = (22, 27, 34)
PILL = (18, 22, 28)


def pill(draw, xy, text, fnt, fg, bg=(18, 22, 28, 225), pad=(12, 7)):
    x, y = xy
    box = draw.textbbox((0, 0), text, font=fnt)
    w, h = box[2] - box[0], box[3] - box[1]
    draw.rounded_rectangle([x, y, x + w + 2 * pad[0], y + h + 2 * pad[1]],
                           radius=8, fill=bg)
    draw.text((x + pad[0], y + pad[1] - box[1]), text, font=fnt, fill=fg)
    return w + 2 * pad[0], h + 2 * pad[1]


def main():
    import json
    with open(SESSION, encoding="utf-8") as f:
        sess = json.load(f)

    pil = Image.open(SRC).convert("RGB")
    pil = pil.resize((1280, round(pil.height * 1280 / pil.width)), Image.LANCZOS)
    img = np.asarray(pil)
    H, W = img.shape[:2]

    # 本帧实时定位卡片（不要用校准帧的坐标，否则框和画面对不齐）
    live = ml.detect_cards(img, sess.get("tuning"), n_cards=3)
    if not live.get("ok"):
        print("卡片定位失败:", live.get("reason"))
        return 1
    brands = sess.get("brands") or ["可口可乐", "雪碧", "芬达"]
    cards = []
    for i, c in enumerate(live["cards"]):
        c = dict(c)
        c["brand"] = brands[i] if i < len(brands) else f"卡{i+1}"
        cards.append(c)

    # 手部 21 点
    ml._ensure_pydeps()
    import mediapipe as mp
    marker = ml._get_task_landmarker(ml._find_task_model(), 0.10)
    res = marker.detect(mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=np.ascontiguousarray(img)))
    if not res.hand_landmarks:
        print("没检测到手")
        return 1
    lm = res.hand_landmarks[0]
    pts = [(p.x * W, p.y * H) for p in lm]
    score = float(res.handedness[0][0].score) if getattr(res, "handedness", None) else 0.0

    tip = pts[8]
    target, hit = None, "nearest"
    for c in cards:
        x0, y0, x1, y1 = c["bbox"]
        mx, my = (x1 - x0) * 0.02, (y1 - y0) * 0.05
        if x0 - mx <= tip[0] <= x1 + mx and y0 - my <= tip[1] <= y1 + my:
            target, hit = c, "inside_bbox"
            break
    if target is None:
        target = min(cards, key=lambda c: ((tip[0] - c["cx"]) ** 2 + (tip[1] - c["cy"]) ** 2) ** 0.5)
    dist = ((tip[0] - target["cx"]) ** 2 + (tip[1] - target["cy"]) ** 2) ** 0.5

    # 画布
    PHOTO_H = 1150
    CW = 2200
    photo_w = round(W * PHOTO_H / H)
    canvas = Image.new("RGB", (CW, PHOTO_H), PANEL)
    canvas.paste(pil.resize((photo_w, PHOTO_H), Image.LANCZOS), (0, 0))
    sx = photo_w / W

    def S(p):
        return (p[0] * sx, p[1] * sx)

    d = ImageDraw.Draw(canvas, "RGBA")
    f_small, f_body, f_mono, f_head = font(22), font(24), font(23), font(30)

    # 卡片框 + 卡心 + 上方标签
    for i, c in enumerate(cards, start=1):
        x0, y0, x1, y1 = c["bbox"]
        p0, p1 = S((x0, y0)), S((x1, y1))
        d.rectangle([p0, p1], outline=WHITE, width=4)
        cx, cy = S((c["cx"], c["cy"]))
        d.line([cx - 18, cy, cx + 18, cy], fill=MAGENTA, width=4)
        d.line([cx, cy - 18, cx, cy + 18], fill=MAGENTA, width=4)
        pill(d, (p0[0] + 4, p0[1] - 44), f"#{i} {c['brand']}", f_small, WHITE)

    # 骨架 + 21 点
    for a, b in HAND_CONNECTIONS:
        d.line([S(pts[a]), S(pts[b])], fill=(255, 255, 255, 165), width=4)
    for i, p in enumerate(pts):
        x, y = S(p)
        r = 9 if i == 8 else 7
        d.ellipse([x - r, y - r, x + r, y + r],
                  fill=CYAN if i == 8 else YELLOW, outline=(15, 18, 22), width=2)

    # 指尖强调 + 标签
    tx, ty = S(tip)
    d.line([tx - 52, ty, tx + 52, ty], fill=CYAN, width=5)
    d.line([tx, ty - 52, tx, ty + 52], fill=CYAN, width=5)
    pill(d, (tx + 60, ty - 96), f"指尖(8) = ({tip[0]:.0f}, {tip[1]:.0f})", f_mono, CYAN)

    # 指尖 → 卡心（虚线）+ 距离标签
    cx, cy = S((target["cx"], target["cy"]))
    for k in range(0, 40, 2):
        x_ = tx + (cx - tx) * k / 40
        y_ = ty + (cy - ty) * k / 40
        x2 = tx + (cx - tx) * (k + 1) / 40
        y2 = ty + (cy - ty) * (k + 1) / 40
        d.line([x_, y_, x2, y2], fill=ORANGE, width=4)
    pill(d, ((tx + cx) / 2 + 26, (ty + cy) / 2 - 52), f"{dist:.0f} px", f_body, ORANGE)

    # 结果徽标
    pill(d, (18, 18), f"unique → {target['brand']}", font(34), CYAN)

    # 右侧面板
    px = photo_w + 26
    y = 46
    d.text((px, y), "点位说明", font=font(36), fill=WHITE); y += 62
    items = [("①", "卡片外接框 + 卡心（品红十字）", YELLOW),
             ("②", "手部 21 关键点（黄点）+ 骨架", YELLOW),
             ("③", "8 号点 = 食指指尖（青十字）", CYAN),
             ("④", "指尖→卡心距离（橙虚线）", ORANGE)]
    for num, text, color in items:
        d.text((px, y), num, font=f_body, fill=color)
        d.text((px + 40, y), text, font=f_body, fill=GREY); y += 40

    y += 14
    d.line([px, y, CW - 24, y], fill=(70, 80, 92), width=2); y += 26
    d.text((px, y), f"本帧 {os.path.basename(SRC)}", font=f_head, fill=WHITE); y += 44
    d.text((px, y), f"手部检测置信度 {score:.2f}", font=f_small, fill=GREY); y += 42

    rows = [("命中方式", "落在卡框内" if hit == "inside_bbox" else "取最近卡心"),
            ("目标卡片", f"#{target['id']} {target['brand']}"),
            ("指尖 (8)", f"({tip[0]:.0f}, {tip[1]:.0f})"),
            ("目标卡心", f"({target['cx']:.0f}, {target['cy']:.0f})"),
            ("两者距离", f"{dist:.0f} px")]
    for k, v in rows:
        d.text((px, y), k, font=f_small, fill=GREY)
        d.text((px + 168, y), v, font=f_mono, fill=WHITE)
        y += 38

    y += 16
    d.line([px, y, CW - 24, y], fill=(70, 80, 92), width=2); y += 24
    d.text((px, y), "关键点编号", font=f_head, fill=WHITE); y += 42
    for line in ("0 腕　4 拇指尖", "8 食指　12 中指", "16 无名指　20 小指"):
        d.text((px, y), line, font=f_small, fill=GREY); y += 34

    canvas.save(OUT)
    print("saved", OUT, canvas.size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
