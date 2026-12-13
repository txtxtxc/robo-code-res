#!/usr/bin/env python3
"""放物区（空位）判定 —— 独立可运行入口。

它只回答一个问题：桌面上那几个固定放物区，现在哪些是空的、该把东西放哪一格？

设计要点（为什么这样做）
    - 判据是「与空白对照帧做差分」，不识别物体：放物区位置固定，搬来搬去的只有手和
      瓶子，"和空画面不一样了"本身就是最直接的证据，不需要知道那是瓶子还是手。
    - 单独一层封装，是为了让这块能**独立跑、独立测、独立演示**：不碰菜单卡判定，
      不碰 MediaPipe 手部模型，坏掉也不影响别的模块。

用法
    # 1) 用会话（推荐，会话里同时存了放物区和空白帧路径）
    python3 zhike/vision/slots.py --session session.json --image 当前帧.jpg

    # 2) 不用会话，直接给框（现场临时试算）
    python3 zhike/vision/slots.py --blank 空白.jpg --image 当前帧.jpg \\
        --slot "0.03,0.62,0.28,0.95" --slot "0.38,0.62,0.63,0.95"

    # 3) 带叠加图 + 单行 JSON（给调度/UI 用）
    python3 zhike/vision/slots.py --session s.json --image now.jpg --debug 空位.png --compact

    # 4) 自测（合成图，不需要相机、不需要任何数据）
    python3 zhike/vision/slots.py --selfcheck

契约（给调度侧）
    输出 JSON，schema = "slots/1"：
        {"ok": true, "schema": "slots/1", "img_size": [w, h],
         "slots": [{"id": 1, "bbox": [x0,y0,x1,y1], "bbox_norm": [..],  # 像素 + 归一化都给
                    "changed": 0.42, "state": "empty|occupied|invalid"}],
         "suggestion": {"id": 2, "bbox": [...], "bbox_norm": [...], "side": "rightmost"} | null,
         "counts": {"empty": 1, "occupied": 2, "invalid": 0},
         "warnings": [...]}
    退出码：0 正常；2 参数/输入错误；3 依赖缺失；4 所有区都无效（无法判定）。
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
        DEFAULT_OCCLUSION, _IMPORT_ERROR, _load_downscaled,
        parse_boxes, pick_slot, resolve_session_path,
        session_for_size, slot_states,
    )
except Exception as _exc:               # 依赖没装 / 模块坏了，都要能说人话
    print(json.dumps({"ok": False, "schema": "slots/1",
                      "reason": f"无法加载视觉模块: {type(_exc).__name__}: {_exc}"},
                     ensure_ascii=False))
    raise SystemExit(3)

if _IMPORT_ERROR:                       # numpy / Pillow 缺
    print(json.dumps({"ok": False, "schema": "slots/1",
                      "reason": f"依赖缺失（{_IMPORT_ERROR}）。先跑 bash zhike/vision/setup_linux.sh"},
                     ensure_ascii=False))
    raise SystemExit(3)

SCHEMA = "slots/1"


# --------------------------------------------------------------------------- 工具

def _norm_bbox(bbox: list[float], size: tuple[int, int]) -> list[float]:
    w, h = size
    return [round(bbox[0] / w, 4), round(bbox[1] / h, 4),
            round(bbox[2] / w, 4), round(bbox[3] / h, 4)]


def _decorate(state: dict, size: tuple[int, int]) -> dict:
    """把内部状态整理成对外契约：加上归一化坐标、去掉内部字段。"""
    out = {
        "id": state["id"],
        "bbox": [round(float(v), 1) for v in state["bbox"]],
        "bbox_norm": _norm_bbox(state["bbox"], size),
        "changed": state.get("changed"),
        "state": state.get("state", "invalid"),
    }
    if state.get("name"):
        out["name"] = state["name"]
    return out


def _counts(slots: list[dict]) -> dict:
    c = {"empty": 0, "occupied": 0, "invalid": 0}
    for s in slots:
        c[s["state"]] = c.get(s["state"], 0) + 1
    return c


def _draw(pil, slots: list[dict], suggestion: dict | None):
    from PIL import ImageDraw
    canvas = pil.convert("RGB").copy()
    d = ImageDraw.Draw(canvas)
    for s in slots:
        x0, y0, x1, y1 = s["bbox"]
        col = {"empty": (0, 220, 0), "occupied": (230, 40, 40)}.get(s["state"], (255, 255, 0))
        d.rectangle([x0, y0, x1, y1], outline=col, width=3)
        tag = f"#{s['id']} {s['state']}"
        if s.get("changed") is not None:
            tag += f" {s['changed']:.2f}"
        d.text((x0 + 5, y0 + 3), tag, fill=col)
    if suggestion:
        x0, y0, x1, y1 = suggestion["bbox"]
        d.rectangle([x0 - 3, y0 - 3, x1 + 3, y1 + 3], outline=(0, 160, 255), width=5)
        d.text((x0 + 5, max(0, y0 - 16)), f"建议放 #{suggestion['id']}", fill=(0, 160, 255))
    return canvas


# --------------------------------------------------------------------------- 主流程

def evaluate(*, image: str, blank: str, slots_spec: list[str], session: str | None,
             prefer: str, max_width: int) -> dict:
    """核心：读图 → 定框 → 差分判空占 → 给建议。返回契约 dict（不打印）。"""
    slots: list[dict] = []
    warnings: list[str] = []
    geometry = None
    tuning = None
    session_path = None

    if session:
        session_path = session
        try:
            with open(session, "r", encoding="utf-8") as f:
                sess = json.load(f)
        except Exception as e:
            return {"ok": False, "schema": SCHEMA, "status": "error",
                    "reason": f"会话读取失败: {e}"}
        if not sess.get("ok"):
            return {"ok": False, "schema": SCHEMA, "status": "error",
                    "reason": "会话配置无效（ok=false）"}
        if not (sess.get("slots") or []):
            return {"ok": False, "schema": SCHEMA, "status": "error",
                    "reason": "会话里没有放物区：--init 时需要 --slot 定义"}
        if not blank:
            blank = resolve_session_path(sess.get("blank_image")) or ""
            if blank and blank != (sess.get("blank_image") or ""):
                warnings.append(f"会话里的空白帧路径已按文件名重定位到本机: {blank}")
        tuning = sess.get("tuning")
    elif not slots_spec:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": "要么用 --session，要么用 --slot 至少给一个放物区"}
    if not blank:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": "缺少空白对照帧（--blank，或会话里的 blank_image）"}
    if not os.path.isfile(blank):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"空白帧不存在: {blank}"}
    if not os.path.isfile(image):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"当前帧不存在: {image}"}

    mw = int(max_width or DEFAULT_OCCLUSION["max_width"])
    try:
        pil_now, img_now = _load_downscaled(image, mw)
        _, img_blank = _load_downscaled(blank, mw)
    except Exception as e:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"图片读取失败: {e}"}

    h, w = img_now.shape[:2]
    if img_blank.shape[:2] != (h, w):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": (f"当前帧 {w}x{h} 与空白帧 {img_blank.shape[1]}x{img_blank.shape[0]} "
                           "尺寸不一致：必须用同一相机、同一分辨率、同一机位取图")}

    if session_path:
        sized = session_for_size(sess, (w, h))
        if not sized.get("ok"):
            return {"ok": False, "schema": SCHEMA, "status": "error",
                    "reason": sized.get("reason", "会话与当前分辨率不匹配")}
        slots = sized.get("slots") or []
        tuning = sized.get("tuning")
        warnings.extend(sized.get("warnings") or [])
        if sized is not sess:
            geometry = {"scaled_from": sized.get("geometry_scaled_from"),
                        "scale": sized.get("geometry_scale")}
    else:
        for spec in slots_spec:
            box = parse_boxes(spec, (w, h))
            if box is None:
                return {"ok": False, "schema": SCHEMA, "status": "error",
                        "reason": f"--slot 格式不对（要 'x0,y0,x1,y1'，均 ≤1 视为归一化）: {spec}"}
            slots.append(box)
        slots.sort(key=lambda s: s["bbox"][0])          # 左→右编号，与 --prefer 同一参照系
        for i, s in enumerate(slots, start=1):
            s["id"] = i

    states = slot_states(img_now, img_blank, slots, tuning)
    chosen = pick_slot(states, prefer)

    pub_slots = [_decorate(s, (w, h)) for s in states]
    suggestion = None
    if chosen is not None:
        pub = next(s for s in pub_slots if s["id"] == chosen["id"])
        suggestion = {**pub, "side": prefer}

    counts = _counts(pub_slots)
    if counts["invalid"] == len(pub_slots) and pub_slots:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": "所有放物区都无效（框落在画面外或尺寸为零）",
                "img_size": [w, h], "slots": pub_slots, "warnings": warnings}

    side_cn = "右" if prefer == "rightmost" else "左"
    return {
        "ok": True,
        "schema": SCHEMA,
        "status": "ok",
        "img_size": [w, h],
        "source": {"session": session_path, "blank": os.path.abspath(blank),
                   "image": os.path.abspath(image), "geometry": geometry},
        "slots": pub_slots,
        "suggestion": suggestion,
        "counts": counts,
        "reason": (f"优先放最{side_cn}边的空位 {chosen['id']}" if chosen
                   else "没有空位可放（全被占）"),
        "warnings": warnings,
        "_pil": pil_now,     # 内部用，输出前删掉
    }


# --------------------------------------------------------------------------- 自测

def selfcheck() -> int:
    """合成图自测：不需要相机、不需要数据文件，验证差分判空占与建议逻辑本身没坏。"""
    import numpy as np

    W, H = 960, 540
    blank = np.full((H, W, 3), 40, dtype=np.uint8)      # 均匀灰台面
    slots = [{"id": i + 1, "bbox": [W * (0.03 + 0.33 * i), H * 0.62,
                                    W * (0.28 + 0.33 * i), H * 0.95]}
             for i in range(3)]

    def with_boxes(idx: list[int]):
        img = blank.copy()
        for i in idx:
            x0, y0, x1, y1 = [int(v) for v in slots[i - 1]["bbox"]]
            img[y0 + 10:y1 - 10, x0 + 10:x1 - 10] = 200   # 一块亮色 = 放了东西
        return img

    cases = [
        ("全空", [], "empty,empty,empty", 3),
        ("只有 2 号有东西", [2], "empty,occupied,empty", 3),
        ("2、3 号都有东西", [2, 3], "empty,occupied,occupied", 1),
        ("全占", [1, 2, 3], "occupied,occupied,occupied", None),
    ]
    fails = 0
    print(f"合成图 {W}x{H}，三个放物区，阈值 slot_occupancy_frac="
          f"{DEFAULT_OCCLUSION.get('slot_occupancy_frac', 0.12)}")
    for name, occupied, expect_states, expect_pick in cases:
        now = with_boxes(occupied)
        states = slot_states(now, blank, slots)
        got = ",".join(s["state"] for s in states)
        chosen = pick_slot(states)
        got_pick = chosen["id"] if chosen else None
        ok = (got == expect_states) and (got_pick == expect_pick)
        if not ok:
            fails += 1
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name:<14s} 状态={got:<28s} 建议={got_pick} "
              f"(期望 {expect_states} / {expect_pick})")

    # 归一化 vs 像素：同一组框两种写法必须逐位一致
    norm_specs = ["0.03,0.62,0.28,0.95", "0.36,0.62,0.61,0.95", "0.69,0.62,0.94,0.95"]
    norm_boxes = [parse_boxes(s, (W, H)) for s in norm_specs]
    same = all(abs(a["bbox"][0] - b["bbox"][0]) < 1e-6
               for a, b in zip(norm_boxes, slots))
    if not same:
        fails += 1
    print(f"  [{'PASS' if same else 'FAIL'}] 归一化坐标解析与像素框一致")

    # 宽高比不匹配必须报错，绝不能静默缩放
    sess_bad = {"ok": True, "img_size": [1280, 960], "cards": [], "slots": []}
    r = session_for_size(sess_bad, (960, 540))
    bad_ok = (r.get("ok") is False)
    if not bad_ok:
        fails += 1
    print(f"  [{'PASS' if bad_ok else 'FAIL'}] 4:3 会话配 16:9 图 → 拒绝（不静默缩放）")

    # 同宽高比换档位必须自动缩放
    sess_same = {"ok": True, "img_size": [1920, 1080], "cards": [],
                 "slots": [{"id": 1, "bbox": [192, 669.6, 768, 1026]}]}
    r2 = session_for_size(sess_same, (960, 540))
    scaled_ok = (r2.get("ok") is True
                 and abs(r2["slots"][0]["bbox"][0] - 96) < 1e-6
                 and r2.get("geometry_scale") == [0.5, 0.5])
    if not scaled_ok:
        fails += 1
    print(f"  [{'PASS' if scaled_ok else 'FAIL'}] 1920x1080 → 960x540 同宽高比自动缩放（x0.5）")

    print(f"\n自测结果：{'全部通过' if fails == 0 else f'{fails} 项失败'}")
    return 0 if fails == 0 else 1


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="放物区（空位）判定 —— 独立入口")
    ap.add_argument("--session", help="会话配置 JSON（含 slots 与 blank_image）")
    ap.add_argument("--image", help="当前帧图片")
    ap.add_argument("--blank", help="空白对照帧（不给则用会话里的 blank_image）")
    ap.add_argument("--slot", action="append", metavar="x0,y0,x1,y1",
                    help="放物区框，可重复；四值均 ≤1 按归一化（换分辨率仍可用）")
    ap.add_argument("--prefer", choices=["rightmost", "leftmost"], default="rightmost",
                    help="建议方向：默认优先最右空位")
    ap.add_argument("--debug", help="输出叠加图路径（绿=空、红=占、蓝框=建议）")
    ap.add_argument("--compact", action="store_true", help="单行 JSON（给程序消费）")
    ap.add_argument("--max-width", type=int, default=0, help="下采样最大宽度（默认取会话/内置值）")
    ap.add_argument("--selfcheck", action="store_true", help="合成图自测，不需要任何数据文件")
    a = ap.parse_args(argv)

    if a.selfcheck:
        return selfcheck()
    if not a.image:
        ap.error("缺少 --image（或用 --selfcheck）")

    out = evaluate(image=a.image, blank=a.blank or "", slots_spec=a.slot or [],
                   session=a.session, prefer=a.prefer,
                   max_width=a.max_width or int(DEFAULT_OCCLUSION["max_width"]))

    pil = out.pop("_pil", None)
    if out.get("ok") and a.debug and pil is not None:
        try:
            _draw(pil, out["slots"], out["suggestion"]).save(a.debug)
            out["debug_image"] = os.path.abspath(a.debug)
        except Exception as e:
            out.setdefault("warnings", []).append(f"叠加图保存失败: {e}")

    print(json.dumps(out, ensure_ascii=False,
                     separators=(",", ":") if a.compact else None,
                     indent=None if a.compact else 2))
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
