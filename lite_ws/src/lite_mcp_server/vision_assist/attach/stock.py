#!/usr/bin/env python3
"""备货区（下层货架）物体定位 —— 独立可运行入口。

它回答的问题：货架上现在有几样东西、分别在哪个位置、大概是哪个牌子、哪一格是空的。

判据（为什么这么做）
    - **纯视觉、离线、不依赖任何外部服务**：高饱和色块 + 连通域 + 按框相邻合并，
      和菜单卡那套是同一套几何，只是换了 ROI 和色相表。
      现场延迟 <50 ms，不需要标定，也不需要 PhysBrain。
    - 牌子是靠**色相**猜的（可乐红 / 雪碧绿 / 芬达橙），所以叫 label_hint 更诚实：
      光线偏了会标错，位置和"有没有东西"是可靠的，牌子只作提示。
      要让调度"必须认对牌子"，就得接 PhysBrain 的 boxes()，那是另一条路（未接）。
    - 备货区是**固定位置**，所以位置本身就是证据；也能用 --blank 做差分，
      把"颜色不像任何牌子但确实多出来一块"的东西也报出来。

用法
    python3 zhike/vision/stock.py --image 货架.jpg
    python3 zhike/vision/stock.py --image 货架.jpg --roi 0.0,0.55,1.0,1.0 --columns 3
    python3 zhike/vision/stock.py --image 货架.jpg --blank 空货架.jpg --debug 备货.png
    python3 zhike/vision/stock.py --selfcheck          # 合成图自测，不需要数据

契约（schema = "stock/1"）
    {"ok": true, "schema": "stock/1", "img_size": [w, h],
     "roi": {"bbox": [x0,y0,x1,y1], "bbox_norm": [..]},
     "items": [{"id": 1, "cx": 210, "cy": 340,
                "bbox": [..], "bbox_norm": [..],
                "hue": 27.3, "label_hint": "芬达", "label_hue_dist": 3.2,
                "area": 12345, "from": "color|diff"}],
     "columns": [{"index": 1, "occupied": true, "item_ids": [1]}],   # 给了 --columns 才有
     "counts": {"total": 3, "labelled": 2, "unknown": 1},
     "warnings": []}
    退出码：0 正常；2 参数/输入错误；3 依赖缺失。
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
        BRAND_SPECS, DEFAULT_OCCLUSION, DEFAULT_TUNING, _IMPORT_ERROR,
        _components, _downscale, _group_components, _load_downscaled,
        parse_boxes, resolve_session_path, rgb_to_hsv,
    )
except Exception as _exc:
    print(json.dumps({"ok": False, "schema": "stock/1",
                      "reason": f"无法加载视觉模块: {type(_exc).__name__}: {_exc}"},
                     ensure_ascii=False))
    raise SystemExit(3)

if _IMPORT_ERROR:
    print(json.dumps({"ok": False, "schema": "stock/1",
                      "reason": f"依赖缺失（{_IMPORT_ERROR}）。先跑 bash zhike/vision/setup_linux.sh"},
                     ensure_ascii=False))
    raise SystemExit(3)

import numpy as np  # noqa: E402

SCHEMA = "stock/1"

STOCK_TUNING = {
    "s_min": 0.45,             # 饱和度下限：瓶子是有颜色的，背景/铝架通常不够饱和
    "v_min": 0.20,             # 明度下限：滤掉暗角和阴影
    "downscale": 3,            # 连通域在缩小图上做（3 倍），够快
    "min_area_frac": 0.0025,   # 相对 ROI 面积的下限，滤掉噪点
    "merge_gap_frac": 0.006,   # 相邻碎块合并间距（相对 ROI 宽度）：瓶身+瓶盖会被切成两块；
                               # 别调大：相邻两个瓶子/卡片之间的缝只有十几像素，太大会并成一个
    "label_hue_tol": 22.0,     # 与品牌主色的最大色相偏差（度），超过就只给位置不给牌子
}


# --------------------------------------------------------------------------- 工具

# 品牌主色（实测值，不是区间中点）：卡片上量到 可乐 2.5° / 雪碧 101.7–122.5° / 芬达 27.5°。
# 可乐红(2.5°) 与 芬达橙(27.5°) 只差 25°，色相上本来就容易混，所以判分要留"拒绝下结论"的余地。
STOCK_BRAND_HUES: list[dict] = [
    {"name": "可口可乐", "hue": 2.5},
    {"name": "雪碧",     "hue": 112.0},
    {"name": "芬达",     "hue": 27.5},
]


def _brand_centres() -> list[dict]:
    return STOCK_BRAND_HUES


def _hue_dist(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


def _median_hue(hsv: np.ndarray, mask: np.ndarray) -> float | None:
    sel = mask & (hsv[..., 1] > 0.2)
    if not sel.any():
        return None
    return float(np.median(hsv[..., 0][sel]))


def _classify(hue: float | None, tol: float, ambiguity_deg: float = 6.0) -> dict:
    """按色相猜牌子；离谁都远、或两个牌子离得一样近时，返回 None 而不是硬猜。"""
    if hue is None:
        return {"label_hint": None, "label_hue_dist": None}
    ranked = sorted(_brand_centres(), key=lambda b: _hue_dist(hue, b["hue"]))
    best, second = ranked[0], ranked[1]
    d1, d2 = _hue_dist(hue, best["hue"]), _hue_dist(hue, second["hue"])
    if d1 > tol:
        return {"label_hint": None, "label_hue_dist": round(d1, 1)}
    if d2 - d1 < ambiguity_deg:
        return {"label_hint": None, "label_hue_dist": round(d1, 1),
                "label_note": f"可乐红/芬达橙色相接近（{best['name']} {d1:.0f}° vs "
                              f"{second['name']} {d2:.0f}°），不下结论"}
    return {"label_hint": best["name"], "label_hue_dist": round(d1, 1)}


def _roi_from_args(roi: str | None, size: tuple[int, int]) -> dict:
    if not roi:
        return {"bbox": [0.0, 0.0, float(size[0]), float(size[1])]}
    box = parse_boxes(roi, size)
    if box is None:
        raise ValueError(f"--roi 格式不对（要 'x0,y0,x1,y1'，均 ≤1 视为归一化）: {roi}")
    return box


def _diff_candidates(img_now: np.ndarray, img_blank: np.ndarray, tuning: dict) -> np.ndarray:
    """与空白货架帧差分 → "多出来的东西"的掩膜（颜色路子抓不到的兜底）。"""
    if img_blank.shape != img_now.shape:
        raise ValueError("空白帧与当前帧尺寸不一致")
    k = max(1, int(tuning.get("downscale", 3)))
    d = np.abs(img_blank.astype(np.float32) - img_now.astype(np.float32)).mean(axis=2) / 255.0
    mask = d > 0.12
    return _downscale(mask, k)


# --------------------------------------------------------------------------- 主流程

def detect_stock(*, image: str, roi: str | None, blank: str | None, columns: int,
                 max_width: int, tuning: dict | None = None) -> dict:
    t = {**STOCK_TUNING, **(tuning or {})}
    if not os.path.isfile(image):
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"图片不存在: {image}"}
    try:
        pil, img = _load_downscaled(image, int(max_width or DEFAULT_OCCLUSION["max_width"]))
    except Exception as e:
        return {"ok": False, "schema": SCHEMA, "status": "error", "reason": f"读图失败: {e}"}

    H, W = img.shape[:2]
    try:
        roi_box = _roi_from_args(roi, (W, H))
    except ValueError as e:
        return {"ok": False, "schema": SCHEMA, "status": "error", "reason": str(e)}

    x0, y0, x1, y1 = [int(round(v)) for v in roi_box["bbox"]]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return {"ok": False, "schema": SCHEMA, "status": "error",
                "reason": f"ROI 太小或落在画面外: {roi_box['bbox']}"}

    roi_img = img[y0:y1, x0:x1]
    hsv = rgb_to_hsv(roi_img)
    k = max(1, int(t.get("downscale", 3)))
    mask = _downscale((hsv[..., 1] >= float(t["s_min"])) & (hsv[..., 2] >= float(t["v_min"])), k)

    warnings: list[str] = []
    comps = _components(mask)
    roi_area = (x1 - x0) * (y1 - y0) / (k * k)
    min_area = float(t["min_area_frac"]) * roi_area
    comps = [c for c in comps if c["area"] >= min_area]
    groups = _group_components(comps, gap=max(2.0, float(t["merge_gap_frac"]) * (x1 - x0) / k))

    items: list[dict] = []
    for g in groups:
        bx0, by0, bx1, by1 = [v * k for v in g["bbox"]]
        sub = ((hsv[..., 1] >= float(t["s_min"])) & (hsv[..., 2] >= float(t["v_min"])))[
            int(by0):int(by1) + 1, int(bx0):int(bx1) + 1]
        hue = _median_hue(hsv[int(by0):int(by1) + 1, int(bx0):int(bx1) + 1], sub)
        cls = _classify(hue, float(t["label_hue_tol"]))
        items.append({
            "cx": round(x0 + (bx0 + bx1) / 2, 1),
            "cy": round(y0 + (by0 + by1) / 2, 1),
            "bbox": [round(x0 + bx0, 1), round(y0 + by0, 1),
                     round(x0 + bx1, 1), round(y0 + by1, 1)],
            "hue": None if hue is None else round(hue, 1),
            "area": int(g["area"] * k * k),
            "from": "color",
            **cls,
        })

    # 差分兜底：颜色路子没覆盖、但比空白帧多出来的块
    diff_note = None
    if blank:
        bp = resolve_session_path(blank)
        if not os.path.isfile(bp):
            warnings.append(f"空白帧不存在，已跳过差分: {blank}")
        else:
            try:
                _, img_blank = _load_downscaled(bp, int(max_width or DEFAULT_OCCLUSION["max_width"]))
                dmask = _diff_candidates(img, img_blank, t)
                dh, dw = dmask.shape
                covered = np.zeros((dh, dw), dtype=bool)
                for it in items:
                    ia = [int(round(v / k)) for v in it["bbox"]]
                    covered[max(0, ia[1]):ia[3], max(0, ia[0]):ia[2]] = True
                extra = [c for c in _components(dmask)
                         if c["area"] >= max(4.0, min_area / (k * k))
                         and not covered[int(c["cy"]), int(c["cx"])]]
                for c in extra:
                    bx0, by0, bx1, by1 = [v * k for v in c["bbox"]]
                    items.append({
                        "cx": round(x0 + (bx0 + bx1) / 2, 1),
                        "cy": round(y0 + (by0 + by1) / 2, 1),
                        "bbox": [round(x0 + bx0, 1), round(y0 + by0, 1),
                                 round(x0 + bx1, 1), round(y0 + by1, 1)],
                        "hue": None, "area": int(c["area"] * k * k),
                        "from": "diff", "label_hint": None, "label_hue_dist": None,
                    })
                diff_note = f"差分补充 {len(extra)} 个候选"
            except ValueError as e:
                warnings.append(f"差分跳过：{e}")

    items.sort(key=lambda it: (it["cx"], it["cy"]))
    for i, it in enumerate(items, start=1):
        it["id"] = i
        it["bbox_norm"] = [round(it["bbox"][0] / W, 4), round(it["bbox"][1] / H, 4),
                           round(it["bbox"][2] / W, 4), round(it["bbox"][3] / H, 4)]

    counts = {"total": len(items),
              "labelled": sum(1 for it in items if it["label_hint"]),
              "unknown": sum(1 for it in items if not it["label_hint"])}

    out: dict = {
        "ok": True, "schema": SCHEMA, "status": "ok",
        "img_size": [W, H],
        "source": {"image": os.path.abspath(image),
                   "blank": os.path.abspath(resolve_session_path(blank)) if blank else None},
        "roi": {"bbox": [round(v, 1) for v in [x0, y0, x1, y1]],
                "bbox_norm": [round(x0 / W, 4), round(y0 / H, 4),
                              round(x1 / W, 4), round(y1 / H, 4)]},
        "items": items,
        "counts": counts,
        "warnings": warnings,
        "_pil": pil,
    }
    if diff_note:
        out["diff_note"] = diff_note
    if columns and columns > 0:
        step = (x1 - x0) / columns
        cols = []
        for ci in range(columns):
            lo, hi = x0 + ci * step, x0 + (ci + 1) * step
            ids = [it["id"] for it in items if lo <= it["cx"] < hi]
            cols.append({"index": ci + 1,
                         "range_norm": [round(lo / W, 4), round(hi / W, 4)],
                         "occupied": bool(ids), "item_ids": ids})
        out["columns"] = cols
    return out


def _draw(pil, res: dict):
    from PIL import ImageDraw
    canvas = pil.convert("RGB").copy()
    d = ImageDraw.Draw(canvas)
    rx0, ry0, rx1, ry1 = res["roi"]["bbox"]
    d.rectangle([rx0, ry0, rx1, ry1], outline=(0, 160, 255), width=3)
    d.text((rx0 + 5, ry0 + 3), "ROI", fill=(0, 160, 255))
    for it in res["items"]:
        x0, y0, x1, y1 = it["bbox"]
        col = (0, 220, 0) if it["label_hint"] else (240, 200, 0)
        d.rectangle([x0, y0, x1, y1], outline=col, width=3)
        tag = f"#{it['id']} {it['label_hint'] or '?'}"
        d.text((x0 + 4, y0 + 2), tag, fill=col)
        d.line([it["cx"] - 6, it["cy"], it["cx"] + 6, it["cy"]], fill=col, width=2)
    for col in res.get("columns") or []:
        cx = col["range_norm"][0] * res["img_size"][0]
        d.line([cx, ry0, cx, ry1], fill=(255, 255, 255), width=1)
    return canvas


# --------------------------------------------------------------------------- 自测

def selfcheck() -> int:
    """合成图自测：三个"瓶子"＋一个噪点＋一个 ROI，验证定位、分类、ROI 裁剪。"""
    import numpy as np

    W, H = 960, 540
    img = np.full((H, W, 3), 60, dtype=np.uint8)          # 灰色货架
    img[0:200, :, :] = 120                                 # 上半区亮点，验证 ROI 之外不参与

    bottles = [(120, "可乐红", (210, 20, 25)), (420, "雪碧绿", (30, 200, 60)),
               (720, "芬达橙", (245, 140, 20))]
    for bx, _, rgb in bottles:
        img[330:500, bx:bx + 90] = rgb                     # 瓶身
        img[300:330, bx + 25:bx + 65] = rgb                # 瓶盖（与瓶身有缝隙，验证合并）
    img[520:524, 880:884] = (250, 250, 250)                # 4x4 小白点（应被面积阈值滤掉）

    # 自测要跑真实文件路径，所以先把合成图落到磁盘、跑完再删
    from PIL import Image as _Image
    tmp = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".selfcheck_stock.jpg")
    _Image.fromarray(img).save(tmp, quality=95)
    fails = 0
    cases = []
    try:
        r = detect_stock(image=tmp, roi=None, blank=None, columns=3, max_width=W)
        got = [(it["label_hint"], it["id"]) for it in r["items"]]
        labels = sorted(x[0] or "?" for x in got)
        ok1 = (r["ok"] and len(r["items"]) == 3
               and labels == sorted(["可口可乐", "雪碧", "芬达"]))
        cases.append(("三瓶三色 → 定位 3 个且牌子全对", ok1,
                      f"items={len(r['items'])} labels={labels}"))
        ok2 = bool(r.get("columns")) and sum(1 for c in r["columns"] if c["occupied"]) == 3
        cases.append(("三列全占", ok2, str([c["occupied"] for c in r.get("columns") or []])))

        # ROI 裁到上半区：什么都不该有
        r2 = detect_stock(image=tmp, roi="0,0,1,0.4", blank=None, columns=0, max_width=W)
        ok3 = r2["ok"] and len(r2["items"]) == 0
        cases.append(("ROI 只框上半区 → 无物体", ok3, f"items={len(r2['items'])}"))

        # 非法 ROI 必须报错
        r3 = detect_stock(image=tmp, roi="abc", blank=None, columns=0, max_width=W)
        ok4 = r3["ok"] is False
        cases.append(("非法 ROI → 报错", ok4, r3.get("reason", "")[:40]))
    finally:
        if os.path.isfile(tmp):
            os.remove(tmp)

    print(f"合成货架图 {W}x{H}：{len(cases)} 项检查")
    for name, ok, extra in cases:
        if not ok:
            fails += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<28s} {extra}")
    print(f"\n自测结果：{'全部通过' if fails == 0 else f'{fails} 项失败'}")
    return 0 if fails == 0 else 1


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="备货区（货架）物体定位 —— 独立入口")
    ap.add_argument("--image", help="货架当前帧")
    ap.add_argument("--blank", help="可选：空货架帧，用来兜底找出颜色不像任何牌子的东西")
    ap.add_argument("--roi", help="只看这个区域找货（归一化优先），默认整幅画面")
    ap.add_argument("--columns", type=int, default=0,
                    help="把 ROI 横向等分成 N 格并标出每格是否被占（0=不做）")
    ap.add_argument("--debug", help="输出叠加图路径")
    ap.add_argument("--compact", action="store_true", help="单行 JSON")
    ap.add_argument("--max-width", type=int, default=0, help="下采样最大宽度")
    ap.add_argument("--merge-gap", type=float, default=None,
                    help="相邻碎块合并间距（相对 ROI 宽度，默认 0.006）；相邻物体被并成一个时调小")
    ap.add_argument("--s-min", type=float, default=None, help="饱和度下限（默认 0.45）")
    ap.add_argument("--v-min", type=float, default=None, help="明度下限（默认 0.20）")
    ap.add_argument("--min-area", type=float, default=None,
                    help="最小面积占比（相对 ROI，默认 0.0025）")
    ap.add_argument("--label-tol", type=float, default=None,
                    help="牌子判定的色相容差（度，默认 22）；判错牌子时调小")
    ap.add_argument("--selfcheck", action="store_true", help="合成图自测，不需要数据")
    a = ap.parse_args(argv)

    if a.selfcheck:
        return selfcheck()
    if not a.image:
        ap.error("缺少 --image（或用 --selfcheck）")

    tuning = {}
    for key, val in (("merge_gap_frac", a.merge_gap), ("s_min", a.s_min),
                     ("v_min", a.v_min), ("min_area_frac", a.min_area),
                     ("label_hue_tol", a.label_tol)):
        if val is not None:
            tuning[key] = val
    out = detect_stock(image=a.image, roi=a.roi, blank=a.blank, columns=a.columns,
                       max_width=a.max_width or int(DEFAULT_OCCLUSION["max_width"]),
                       tuning=tuning or None)
    pil = out.pop("_pil", None)
    if out.get("ok") and a.debug and pil is not None:
        try:
            _draw(pil, out).save(a.debug)
            out["debug_image"] = os.path.abspath(a.debug)
        except Exception as e:
            out.setdefault("warnings", []).append(f"叠加图保存失败: {e}")
    print(json.dumps(out, ensure_ascii=False,
                     separators=(",", ":") if a.compact else None,
                     indent=None if a.compact else 2))
    return 0 if out.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
