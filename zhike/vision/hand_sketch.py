#!/usr/bin/env python3
"""手部关键点叠加图 —— 只做一件事：给一张 .jpg，画出一张标好 21 个关键点的 .png。

它不判定“指哪张卡”、不读写会话、不依赖相机，也不发任何机器人指令。
就是「原图 → 关键点图」这一步，单独拆出来，便于演示、截图和人工核对。

设计要点（为什么这样做）
    - 只用预训练手部模型（MediaPipe Tasks，7.5MB），不训练、不依赖颜色：
      外套和手指同色的情况下，颜色/形状类启发式全都失效过。
    - 先找手掌、再逐节回归 21 个点；第 8 号点是食指指尖，后续判定只用到它。
    - 中文路径会让 MediaPipe 的 C++ 层直接失败，这里统一把模型复制到临时英文目录。
    - 手没检出来就明确返回 4，不画一张空图糊弄人。

用法
    python3 zhike/vision/hand_sketch.py --image 现场.jpg
    python3 zhike/vision/hand_sketch.py --image 现场.jpg --out 骨架.png --numbers
    python3 zhike/vision/hand_sketch.py --image 现场.jpg --hands 4 --min-conf 0.05 --scale 2
    python3 zhike/vision/hand_sketch.py --image 现场.jpg --json        # 顺带打印 21 点坐标
    python3 zhike/vision/hand_sketch.py --selfcheck                    # 不需要任何数据

输出
    PNG（默认 <输入名>_points.png）：
        白线骨架 + 黄色关键点；可选 --numbers 标出 0/4/8/12/16/20 的编号。
        左上角标注检测到的手数与左右手（若模型给出）。

退出码
    0 正常；2 参数或图片读取失败；3 依赖/模型缺失；4 图里没检测到手。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 本地依赖目录（pip --target 装进来的 numpy/Pillow/mediapipe）；按平台只取对的那一个
_deps = [".pydeps-linux", ".pydeps"] if sys.platform.startswith("linux") else [".pydeps"]
for _d in _deps:
    _cand = os.path.join(ROOT, _d)
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

# 21 个关键点的骨架连线（MediaPipe 定义）
CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
]
TIP_IDS = {4: "拇指", 8: "食指", 12: "中指", 16: "无名", 20: "小指"}

WHITE = (255, 255, 255, 205)
YELLOW = (255, 212, 0)
INK = (18, 22, 28)


def _fail(msg: str, code: int) -> int:
    print(json.dumps({"ok": False, "reason": msg}, ensure_ascii=False))
    return code


def load_image(path: str):
    """读图并按 EXIF 转正（手机拍的照片常带旋转标记）。"""
    from PIL import Image, ImageOps
    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    return im


def detect(image_path: str, hands: int, min_conf: float, model_path: str | None):
    """返回 (列表[{pts, handedness, score}], 尺寸)。"""
    import numpy as np
    import mediapipe as mp
    from zhike.vision import menu_locator as ml

    ml._ensure_pydeps()
    model = model_path or ml._find_task_model()
    if not model or not os.path.exists(model):
        raise FileNotFoundError(f"找不到手部模型：{model}")

    pil = load_image(image_path)
    W, H = pil.size
    arr = np.asarray(pil)

    marker = ml._get_task_landmarker(model, min_conf)
    res = marker.detect(mp.Image(image_format=mp.ImageFormat.SRGB,
                                 data=np.ascontiguousarray(arr)))
    hands_out = []
    for i, lm in enumerate(res.hand_landmarks or []):
        pts = [(p.x * W, p.y * H) for p in lm]
        hand = ""
        score = 0.0
        try:
            if res.handedness and i < len(res.handedness) and res.handedness[i]:
                hand = res.handedness[i][0].category_name or ""
                score = float(res.handedness[i][0].score)
        except Exception:
            pass
        hands_out.append({"pts": pts, "hand": hand, "score": score})
    return hands_out, (W, H), pil


def draw(pil, hands, scale: int, lines: bool, numbers: bool):
    from PIL import Image, ImageDraw, ImageFont
    img = pil.resize((pil.width * scale, pil.height * scale), Image.LANCZOS) if scale > 1 else pil.copy()
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    lw = max(2, round(min(img.size) * 0.004))     # 线宽随分辨率走
    r_big = max(5, round(min(img.size) * 0.010))
    r_small = max(4, round(r_big * 0.72))

    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", max(14, round(min(img.size) * 0.030)))
        f_small = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", max(12, round(min(img.size) * 0.024)))
    except Exception:
        f = f_small = ImageFont.load_default()

    for h in hands:
        pts = [(x * scale, y * scale) for x, y in h["pts"]]
        if lines:
            for a, b in CONNECTIONS:
                d.line([pts[a], pts[b]], fill=WHITE, width=lw)
        for idx, p in enumerate(pts):
            r = r_big if idx in TIP_IDS or idx == 0 else r_small
            d.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r],
                      fill=YELLOW, outline=INK, width=max(1, lw // 2))
        if numbers:
            for idx, p in enumerate(pts):
                if idx in TIP_IDS or idx in (0,):
                    d.text((p[0] + r_big + 4, p[1] - r_big - 4), str(idx), font=f_small, fill=(255, 255, 255, 255))

    out = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")

    # 左上角信息条
    label = f"{len(hands)} 只手" + ("：" + "、".join(
        (h["hand"] or "未知") + (f" {h['score']:.2f}" if h["score"] else "") for h in hands) if hands else "")
    if hands:
        d2 = ImageDraw.Draw(out)
        box = d2.textbbox((0, 0), label, font=f)
        pad = max(8, round(min(img.size) * 0.012))
        d2.rounded_rectangle([pad, pad, pad + (box[2] - box[0]) + 2 * pad, pad + (box[3] - box[1]) + 2 * pad],
                             radius=pad, fill=(16, 20, 26))
        d2.text((pad * 2, pad * 2 - box[1]), label, font=f, fill=(255, 255, 255))
    return out


def _writable_tmp(namespace: str) -> str:
    """找一个真能写的临时目录：系统 TEMP 优先，不可写就退到脚本目录下。"""
    cands = []
    temp = os.environ.get("TEMP") or os.environ.get("TMP")
    if temp:
        cands.append(os.path.join(temp, namespace))
    cands.append(os.path.join(HERE, "_tmp_" + namespace))
    for cand in cands:
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".w")
            with open(probe, "wb") as f:
                f.write(b"x")
            os.remove(probe)
            return cand
        except Exception:
            continue
    return HERE


def selfcheck() -> int:
    """合成一张图（画一条“手臂”），确认依赖、模型、绘制三段都在位。"""
    from PIL import Image, ImageDraw
    tmp_dir = _writable_tmp("hand_sketch_selfcheck")
    path = os.path.join(tmp_dir, "sample.jpg")
    im = Image.new("RGB", (640, 480), (238, 236, 232))
    d = ImageDraw.Draw(im)
    d.rectangle([280, 150, 360, 430], fill=(224, 178, 150))   # 近似手形
    d.rectangle([240, 300, 280, 430], fill=(224, 178, 150))
    im.save(path, quality=92)
    try:
        hands, size, pil = detect(path, 2, 0.10, None)
    except FileNotFoundError as e:
        return _fail(str(e), 3)
    except ImportError as e:
        return _fail(f"依赖缺失：{e}", 3)
    out = draw(pil, hands, 1, True, True)
    out_path = os.path.join(tmp_dir, "sample_points.png")
    out.save(out_path)
    print(json.dumps({"ok": True, "detected": len(hands), "out": out_path,
                      "note": "合成图未必能检出真实手，只要流程不报错即视为通过"},
                     ensure_ascii=False))
    return 0


def process_one(image_path: str, out_path: str, hands: int, min_conf: float,
                model: str | None, scale: int, lines: bool, numbers: bool) -> dict:
    """处理一张图，返回结果字典（供单张与批处理共用）。"""
    try:
        found, size, pil = detect(image_path, hands, min_conf, model)
    except FileNotFoundError as e:
        return {"ok": False, "code": 3, "image": image_path, "reason": str(e)}
    except ImportError as e:
        return {"ok": False, "code": 3, "image": image_path, "reason": f"依赖缺失：{e}"}
    except Exception as e:
        return {"ok": False, "code": 2, "image": image_path, "reason": f"读图或推理失败：{e}"}

    if not found:
        return {"ok": False, "code": 4, "image": image_path, "reason": "图里没检测到手"}

    out = draw(pil, found, max(1, scale), lines, numbers)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    out.save(out_path)
    return {"ok": True, "code": 0, "image": image_path, "out": out_path,
            "img_size": list(size), "n_hands": len(found),
            "tip_px": [round(found[0]["pts"][8][0], 1), round(found[0]["pts"][8][1], 1)],
            "hands": [{"handedness": h["hand"], "score": round(h["score"], 3),
                       "landmarks_px": [[round(x, 1), round(y, 1)] for x, y in h["pts"]]}
                      for h in found]}


def run_batch(folder: str, out_dir: str, exts: tuple, recursive: bool,
              **kw) -> int:
    """目录批处理：把每张图的关键点图写进 out_dir。"""
    if not os.path.isdir(folder):
        return _fail(f"不是目录：{folder}", 2)
    walker = os.walk(folder) if recursive else [(folder, [], os.listdir(folder))]
    files = []
    for root_dir, _, names in walker:
        for name in sorted(names):
            if os.path.splitext(name)[1].lower().lstrip(".") in exts:
                files.append(os.path.join(root_dir, name))
    if not files:
        return _fail(f"目录里没有可处理的图片（扩展名：{'、'.join(exts)}）", 2)

    os.makedirs(out_dir, exist_ok=True)
    ok_list, bad_list = [], []
    for i, path in enumerate(files, 1):
        stem = os.path.splitext(os.path.basename(path))[0]
        target = os.path.join(out_dir, f"{stem}_points.png")
        r = process_one(path, target, **kw)
        if r["ok"]:
            ok_list.append({"image": os.path.basename(path), "out": r["out"], "n_hands": r["n_hands"]})
            print(f"[{i}/{len(files)}] OK   {os.path.basename(path)}  ({r['n_hands']} 只手)")
        else:
            bad_list.append({"image": os.path.basename(path), "reason": r["reason"]})
            print(f"[{i}/{len(files)}] 跳过 {os.path.basename(path)}  —— {r['reason']}")

    print(json.dumps({"ok": not bad_list, "schema": "hand-sketch-batch/1",
                      "folder": folder, "out_dir": out_dir,
                      "total": len(files), "succeeded": len(ok_list), "skipped": len(bad_list),
                      "skipped_detail": bad_list, "outputs": ok_list}, ensure_ascii=False))
    return 0 if not bad_list else 4


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="给一张 .jpg（或一整个目录），输出标好 21 个手部关键点的 .png（只此一步）")
    ap.add_argument("--image", help="输入图片（.jpg/.png 均可）")
    ap.add_argument("--batch", help="批量：输入目录，逐张处理")
    ap.add_argument("--out", help="输出 PNG 路径；--batch 时作为输出目录（默认 <目录>/_points）")
    ap.add_argument("--ext", default="jpg,jpeg,png", help="批量时的扩展名，逗号分隔（默认 jpg,jpeg,png）")
    ap.add_argument("--recursive", action="store_true", help="批量时递归子目录")
    ap.add_argument("--hands", type=int, default=2, help="最多检测几只手（默认 2）")
    ap.add_argument("--min-conf", type=float, default=0.10, help="检测置信度下限（默认 0.10）")
    ap.add_argument("--model", help="手部模型路径（默认 zhike/vision/models/hand_landmarker.task）")
    ap.add_argument("--scale", type=int, default=1, help="超采样倍数，1=原分辨率（默认 1）")
    ap.add_argument("--no-lines", action="store_true", help="只画点，不画骨架线")
    ap.add_argument("--numbers", action="store_true", help="在关键点旁标编号（0/4/8/12/16/20）")
    ap.add_argument("--json", action="store_true", help="额外打印 21 点坐标 JSON")
    ap.add_argument("--selfcheck", action="store_true", help="自检（不需要任何数据）")
    args = ap.parse_args(argv)

    if args.selfcheck:
        return selfcheck()

    kw = dict(hands=args.hands, min_conf=args.min_conf, model=args.model,
              scale=max(1, args.scale), lines=not args.no_lines, numbers=args.numbers)

    if args.batch:
        exts = tuple(e.strip().lower().lstrip(".") for e in args.ext.split(",") if e.strip())
        out_dir = args.out or os.path.join(args.batch, "_points")
        return run_batch(args.batch, out_dir, exts, args.recursive, **kw)

    if not args.image:
        return _fail("需要 --image 或 --batch", 2)
    if not os.path.exists(args.image):
        return _fail(f"找不到图片：{args.image}", 2)

    out_path = args.out or os.path.splitext(args.image)[0] + "_points.png"
    r = process_one(args.image, out_path, **kw)
    if not r["ok"]:
        return _fail(r["reason"], r["code"])

    payload = {"ok": True, "schema": "hand-sketch/1", "img_size": r["img_size"],
               "out": r["out"], "n_hands": r["n_hands"], "tip_px": r["tip_px"]}
    if args.json:
        payload["hands"] = r["hands"]
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
