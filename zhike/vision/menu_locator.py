"""菜单贴纸定位 + 落区判定（离线可跑，只依赖 numpy + Pillow，不依赖 OpenCV）。

它回答的问题只有一个：
    访客指尖（或点击）落在第几号菜单贴纸上？

用法
    python -m zhike.vision.menu_locator --selftest
    python -m zhike.vision.menu_locator --image 桌面.jpg --point 640 410
    python -m zhike.vision.menu_locator --image 桌面.jpg --point 640 410 --debug 输出.png
    python -m zhike.vision.menu_locator --image 桌面.jpg --config 我的贴纸.json

约定
    - 输入点 (u, v) 为像素坐标，左上角为原点。
    - 输出 status 四态：unique / ambiguous / unknown / error。
      unique    只有一个候选，且离它足够近
      ambiguous 前两名距离太接近，应当追问
      unknown   画面里没找到贴纸，或点离任何贴纸都太远（= 这个人没在指）
      error     图片读不了之类的硬故障，绝不伪装成 unknown
    - 颜色用 HSV 判定，hue 用「度」（0–360），s/v 用 0–1。
      贴纸还没定色，下面的 DEFAULT_SPECS 是占位值，明天按实物改。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import deque
from typing import Any


def _ensure_pydeps() -> None:
    """把工作区里的 .pydeps 放到 sys.path 最前（隔离安装 mediapipe 这类重依赖用）。

    必须在 import numpy / mediapipe **之前**执行：mediapipe 对 numpy 大版本敏感，
    如果 .pydeps 里带了自己的 numpy，就要让整个进程统一用那一套，不能混。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    extra = os.path.join(root, ".pydeps")
    if os.path.isdir(extra) and extra not in sys.path:
        sys.path.insert(0, extra)


_ensure_pydeps()

import numpy as np
from PIL import Image, ImageDraw

# ---------------------------------------------------------------- 配置

DEFAULT_SPECS: list[dict[str, Any]] = [
    {"id": 1, "name": "青色贴纸",     "hue": [170, 200], "s_min": 0.45, "v_min": 0.35},
    {"id": 2, "name": "品红贴纸",     "hue": [285, 325], "s_min": 0.45, "v_min": 0.35},
    {"id": 3, "name": "荧光黄绿贴纸", "hue": [70, 105],  "s_min": 0.45, "v_min": 0.40},
]

# 判定参数（明天现场按实测调；现在给保守默认值）
DEFAULT_TUNING = {
    "min_area_frac": 0.002,    # 贴纸最小面积占整图比例，滤掉噪点
    "downscale": 4,            # 连通域在缩小的图上做，够快够用
    "dilate_iters": 2,         # 膨胀几次，把商标里的白字窄缝连起来（缩图尺度）
    "pos_s_min": 0.45,         # 位置模式：饱和度下限（不区分颜色）
    "pos_v_min": 0.25,         # 位置模式：明度下限
    "bbox_margin_frac": 0.06,  # 命中框外扩比例，容忍指尖稍微出框
    "max_dist_frac": 0.60,     # 允许的最大距离 = 该系数 × 贴纸间典型间距
    "ambiguity_band_frac": 0.15,  # 前两名距离差 < 该系数 × 典型间距 → 判歧义
}


# ---------------------------------------------------------------- 颜色

def rgb_to_hsv(img_rgb: np.ndarray) -> np.ndarray:
    """返回 h(度, 0-360) / s(0-1) / v(0-1)，形状 (H, W, 3)。"""
    rgb = img_rgb.astype(np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    diff = mx - mn
    safe = np.where(diff < 1e-6, 1.0, diff)

    h = np.zeros_like(mx)
    is_r = (mx == r) & (diff > 1e-6)
    is_g = (mx == g) & (diff > 1e-6) & ~is_r
    is_b = (mx == b) & (diff > 1e-6) & ~is_r & ~is_g
    h[is_r] = (60.0 * (g[is_r] - b[is_r]) / safe[is_r]) % 360.0
    h[is_g] = 60.0 * (b[is_g] - r[is_g]) / safe[is_g] + 120.0
    h[is_b] = 60.0 * (r[is_b] - g[is_b]) / safe[is_b] + 240.0

    s = np.where(mx > 1e-6, diff / np.where(mx > 1e-6, mx, 1.0), 0.0)
    return np.stack([h, s, mx], axis=-1)


def color_mask(hsv: np.ndarray, spec: dict[str, Any]) -> np.ndarray:
    """按一条 spec 生成布尔掩膜；hue 区间 lo > hi 时视为跨 0 度环绕。"""
    lo, hi = float(spec["hue"][0]), float(spec["hue"][1])
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    if lo <= hi:
        hue_ok = (h >= lo) & (h <= hi)
    else:
        hue_ok = (h >= lo) | (h <= hi)
    return hue_ok & (s >= float(spec.get("s_min", 0.4))) & (v >= float(spec.get("v_min", 0.3)))


# ---------------------------------------------------------------- 连通域

def _downscale(mask: np.ndarray, k: int) -> np.ndarray:
    """按整数倍缩小；缩小后仍为 True 要求该块过半像素为 True。"""
    if k <= 1:
        return mask
    h, w = mask.shape
    h2, w2 = h // k, w // k
    if h2 == 0 or w2 == 0:
        return mask
    block = mask[: h2 * k, : w2 * k].reshape(h2, k, w2, k)
    return block.mean(axis=(1, 3)) > 0.5


def _components(mask: np.ndarray) -> list[dict[str, float]]:
    """4 邻域连通域；返回面积、质心、外接框（单位：mask 像素）。"""
    h, w = mask.shape
    seen = np.zeros((h, w), dtype=bool)
    out: list[dict[str, float]] = []
    for y0 in range(h):
        for x0 in range(w):
            if not mask[y0, x0] or seen[y0, x0]:
                continue
            q: deque[tuple[int, int]] = deque([(y0, x0)])
            seen[y0, x0] = True
            n = 0
            sx = sy = 0
            minx, miny, maxx, maxy = w, h, -1, -1
            while q:
                y, x = q.popleft()
                n += 1
                sx += x
                sy += y
                if x < minx: minx = x
                if x > maxx: maxx = x
                if y < miny: miny = y
                if y > maxy: maxy = y
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        q.append((ny, nx))
            out.append({
                "area": float(n),
                "cx": sx / n,
                "cy": sy / n,
                "bbox": [float(minx), float(miny), float(maxx), float(maxy)],
            })
    return out


def _group_components(comps: list[dict[str, float]], gap: float) -> list[dict[str, Any]]:
    """把外接框相邻（间距 < gap）的碎块并成一组。

    商标里的白字会把一张卡切成好几块，且这些块的**外接框互相重叠**、
    质心却离得很远。按质心距离合并会漏，按框相邻合并才对。
    """
    n = len(comps)
    if n == 0:
        return []
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        if a != b:
            parent[b] = a

    for i in range(n):
        bi = comps[i]["bbox"]
        for j in range(i + 1, n):
            bj = comps[j]["bbox"]
            separated = (bi[2] + gap < bj[0] or bj[2] + gap < bi[0]
                         or bi[3] + gap < bj[1] or bj[3] + gap < bi[1])
            if not separated:
                union(i, j)

    buckets: dict[int, list[dict[str, float]]] = {}
    for i, c in enumerate(comps):
        buckets.setdefault(find(i), []).append(c)

    groups: list[dict[str, Any]] = []
    for g in buckets.values():
        area = sum(c["area"] for c in g)
        cx = sum(c["cx"] * c["area"] for c in g) / area if area else 0.0
        cy = sum(c["cy"] * c["area"] for c in g) / area if area else 0.0
        groups.append({
            "area": area,
            "cx": cx,
            "cy": cy,
            "bbox": [min(c["bbox"][0] for c in g), min(c["bbox"][1] for c in g),
                     max(c["bbox"][2] for c in g), max(c["bbox"][3] for c in g)],
            "parts": len(g),
        })
    return groups


def find_stickers(img_rgb: np.ndarray, specs: list[dict[str, Any]],
                  tuning: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """对每条 spec 找出最大的合格色块，返回带像素质心的贴纸列表。"""
    t = {**DEFAULT_TUNING, **(tuning or {})}
    k = int(t["downscale"])
    hsv = rgb_to_hsv(img_rgb)
    h, w = img_rgb.shape[:2]
    min_area = float(t["min_area_frac"]) * (h / k) * (w / k)

    found: list[dict[str, Any]] = []
    for spec in specs:
        mask = _downscale(color_mask(hsv, spec), k)
        comps = [c for c in _components(mask) if c["area"] >= min_area]
        if not comps:
            found.append({"id": spec["id"], "name": spec.get("name", ""), "found": False})
            continue
        best = max(comps, key=lambda c: c["area"])
        found.append({
            "id": spec["id"],
            "name": spec.get("name", ""),
            "found": True,
            "u": (best["cx"] + 0.5) * k,
            "v": (best["cy"] + 0.5) * k,
            "area_px": best["area"] * k * k,
            "bbox": [c * k for c in best["bbox"]],
        })
    return found


# ---------------------------------------------------------------- 遮挡法（校准 + 判定）

# 三张商标卡的主色（色相取自 standard.jpg 实测：可乐 2.5° / 雪碧 122.5° / 芬达 27.5°）
BRAND_SPECS: list[dict[str, Any]] = [
    {"id": 1, "name": "可口可乐", "hue": [342, 16],  "s_min": 0.50, "v_min": 0.30},
    {"id": 2, "name": "雪碧",     "hue": [100, 152], "s_min": 0.45, "v_min": 0.28},
    {"id": 3, "name": "芬达",     "hue": [17, 44],   "s_min": 0.50, "v_min": 0.34},
]

DEFAULT_OCCLUSION = {
    "expand_frac": 0.35,    # 搜索框外扩比例（相对卡片尺寸），容忍相机轻微移动
    "drop_min": 0.12,       # 可见面积下降超过"典型卡面积"的比例才算被遮住
    "separation": 0.08,     # 最小降幅与第二名的差距（同样相对典型卡面积）
    "max_width": 1280,      # 处理前先缩到该宽度，速度与面积比一致性都更好
    "hand_diff_min": 0.10,  # 差分判手的绝对下限（0–1）
    "hand_min_area_frac": 0.01,  # 手至少占画面比例，滤掉噪声
}


# ---------------------------------------------------------------- 调试图


def _load_downscaled(path: str, max_width: int) -> tuple[Image.Image, np.ndarray]:
    """读图并等比缩到 max_width 以内（面积比不受影响，因为所有帧同样缩放）。"""
    pil = Image.open(path)
    pil.load()
    pil = pil.convert("RGB")
    if pil.width > max_width:
        h = round(pil.height * max_width / pil.width)
        pil = pil.resize((max_width, h), Image.BILINEAR)
    return pil, np.asarray(pil)


def calibrate(img_rgb: np.ndarray, specs: list[dict[str, Any]] | None = None,
              tuning: dict[str, Any] | None = None) -> dict[str, Any]:
    """校准帧：为每条 spec 找出最大的色块，记录面积/质心/外接框。"""
    t = {**DEFAULT_TUNING, **DEFAULT_OCCLUSION, **(tuning or {})}
    specs = specs or BRAND_SPECS
    k = int(t["downscale"])
    hsv = rgb_to_hsv(img_rgb)
    h, w = img_rgb.shape[:2]
    min_area = float(t["min_area_frac"]) * (h / k) * (w / k)

    stickers: list[dict[str, Any]] = []
    gap = max(3.0, 0.015 * (w / k))
    for spec in specs:
        mask = _downscale(color_mask(hsv, spec), k)
        comps = [c for c in _components(mask) if c["area"] >= min_area]
        if not comps:
            return {"ok": False, "reason": f"校准帧里没找到「{spec['name']}」的色块，检查光照/阈值"}
        best = max(_group_components(comps, gap), key=lambda g: g["area"])
        stickers.append({
            "id": spec["id"],
            "name": spec["name"],
            "area_ref": best["area"] * k * k,
            "cx": (best["cx"] + 0.5) * k,
            "cy": (best["cy"] + 0.5) * k,
            "bbox": [v * k for v in best["bbox"]],
            "parts": best["parts"],
        })
    stickers.sort(key=lambda s: s["cx"])
    return {"ok": True, "img_size": [w, h], "downscale": k,
            "tuning": t, "specs": specs, "stickers": stickers}


def judge(img_rgb: np.ndarray, calib: dict[str, Any]) -> dict[str, Any]:
    """测试帧：对每条 spec 找"窗口内最大的整块"，看谁的绝对面积掉得最多。

    为什么不用面积比：三张卡尺寸不同，同一根手指遮上去，小卡的比例降得更多，
    比法会系统性偏向最小的那张。改用绝对像素降幅，与卡片尺寸无关。
    为什么不用固定外接框截面积：手持相机会抖动/旋转，卡片移出框会被误算成遮挡。
    改成"质心落在宽松窗口里"再取整块，抖动就不影响面积读数。
    """
    if not calib.get("ok"):
        return {"status": "error", "reason": "校准数据无效"}
    t = calib["tuning"]
    k = int(t["downscale"])
    hsv = rgb_to_hsv(img_rgb)
    h, w = img_rgb.shape[:2]
    gap = max(3.0, 0.015 * (w / k))

    rows: list[dict[str, Any]] = []
    for spec, ref in zip(calib["specs"], calib["stickers"]):
        x0, y0, x1, y1 = ref["bbox"]
        half_w, half_h = (x1 - x0) * 1.0, (y1 - y0) * 0.8
        region = (ref["cx"] - half_w, ref["cy"] - half_h,
                  ref["cx"] + half_w, ref["cy"] + half_h)

        groups = _group_components(_components(_downscale(color_mask(hsv, spec), k)), gap)
        inside = [g for g in groups
                  if region[0] <= (g["cx"] + 0.5) * k <= region[2]
                  and region[1] <= (g["cy"] + 0.5) * k <= region[3]]
        now = max(inside, key=lambda g: g["area"])["area"] * k * k if inside else 0.0
        rows.append({
            "id": ref["id"], "name": ref["name"],
            "area_now": round(now), "area_ref": round(ref["area_ref"]),
            "ratio": round(now / ref["area_ref"], 3) if ref["area_ref"] else 0.0,
            "drop_px": round(ref["area_ref"] - now),
        })

    med = sorted(r["area_ref"] for r in rows)
    typical = med[len(med) // 2]
    rows_sorted = sorted(rows, key=lambda r: -r["drop_px"])
    best = rows_sorted[0]
    second = rows_sorted[1] if len(rows_sorted) > 1 else None
    base = {"ratios": rows, "target_id": best["id"], "target_name": best["name"],
            "drop": round(best["drop_px"] / typical, 3) if typical else 0.0}

    if best["drop_px"] < float(t["drop_min"]) * typical:
        return {**base, "status": "unknown",
                "reason": (f"三张都没有明显被遮（最大降幅 {best['drop_px']:.0f}px "
                           f"< 门限 {t['drop_min'] * typical:.0f}px），判定为没有在指")}
    if second is not None and (best["drop_px"] - second["drop_px"]) < float(t["separation"]) * typical:
        return {**base, "status": "ambiguous",
                "candidates": [best["id"], second["id"]],
                "reason": (f"两张降幅太接近（{best['drop_px']:.0f}px vs {second['drop_px']:.0f}px）")}
    return {**base, "status": "unique",
            "reason": f"「{best['name']}」可见面积降 {best['drop_px']:.0f}px，为三张中最大"}




def locate(u: float, v: float, stickers: list[dict[str, Any]],
           img_size: tuple[int, int], tuning: dict[str, Any] | None = None) -> dict[str, Any]:
    """最近邻 + 距离门限 + 歧义比。三张互不重叠的贴纸不需要画多边形。"""
    t = {**DEFAULT_TUNING, **(tuning or {})}
    present = [s for s in stickers if s.get("found")]
    if not present:
        return {"status": "unknown", "target_id": None,
                "reason": "画面里没有找到任何一张已知颜色的贴纸"}

    dists = sorted(
        ((float(np.hypot(u - s["u"], v - s["v"])), s) for s in present),
        key=lambda p: p[0],
    )
    nearest_d, nearest = dists[0]

    if len(present) >= 2:
        gaps = [float(np.hypot(a["u"] - b["u"], a["v"] - b["v"]))
                for i, a in enumerate(present) for b in present[i + 1:]]
        typical_gap = float(np.median(gaps)) if gaps else 0.0
        limit = t["max_dist_frac"] * typical_gap if typical_gap > 0 else 0.0
    else:
        typical_gap = 0.0
        limit = t["max_dist_frac"] * float(np.hypot(*img_size))

    if limit <= 0:
        limit = 0.25 * float(np.hypot(*img_size))

    base = {
        "target_id": nearest["id"],
        "target_name": nearest.get("name", ""),
        "distance_px": round(nearest_d, 1),
        "limit_px": round(limit, 1),
        "typical_gap_px": round(typical_gap, 1),
        "found_ids": [s["id"] for s in present],
    }

    if nearest_d > limit:
        return {**base, "status": "unknown",
                "reason": f"最近贴纸距离 {nearest_d:.0f}px 超过门限 {limit:.0f}px，判定为没有在指"}

    if len(dists) >= 2:
        second_d, second = dists[1]
        band = float(t["ambiguity_band_frac"]) * (typical_gap if typical_gap > 0 else limit)
        if (second_d - nearest_d) < band:
            return {**base, "status": "ambiguous",
                    "candidates": [nearest["id"], second["id"]],
                    "reason": (f"前两名距离差 {second_d - nearest_d:.0f}px < 带宽 {band:.0f}px，"
                               f"判定为两者之间，应当追问")}

    return {**base, "status": "unique", "reason": "唯一候选且落在门限内"}


# ---------------------------------------------------------------- 指向法（找手 → 指尖 → 方向）

def _gray32(img: np.ndarray) -> np.ndarray:
    return img.astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)


def _estimate_shift(a_gray: np.ndarray, b_gray: np.ndarray) -> tuple[int, int]:
    """相位相关估计 b 相对 a 的平移（手持相机会漂）。返回 (dy, dx)。"""
    win = np.outer(np.hanning(a_gray.shape[0]), np.hanning(a_gray.shape[1])).astype(np.float32)
    A = np.fft.rfft2((a_gray - a_gray.mean()) * win)
    B = np.fft.rfft2((b_gray - b_gray.mean()) * win)
    R = A * np.conj(B)
    R /= (np.abs(R) + 1e-9)
    c = np.fft.irfft2(R, s=a_gray.shape)
    dy, dx = np.unravel_index(int(np.argmax(c)), c.shape)
    if dy > a_gray.shape[0] // 2:
        dy -= a_gray.shape[0]
    if dx > a_gray.shape[1] // 2:
        dx -= a_gray.shape[1]
    return int(dy), int(dx)


def _block_mean(a: np.ndarray, k: int) -> np.ndarray:
    h, w = a.shape
    h2, w2 = h // k, w // k
    return a[: h2 * k, : w2 * k].reshape(h2, k, w2, k).mean(axis=(1, 3))


def find_hand(img_now: np.ndarray, img_cal: np.ndarray, tuning: dict[str, Any],
              band: tuple[float, float, float, float] | None = None) -> dict[str, Any]:
    """和校准帧做差分，并且**只在卡片正上方那条窄带里**找新出现的内容。

    为什么必须限制窄带：人和大衣在校准帧里也没有，整个上半身都会被差分判成"新内容"，
    "最低点"于是落在大衣下摆而不是指尖。人的身体在窄带以上，窄带里剩下的基本只有手指。
    """
    k = 4
    d_dy, d_dx = _estimate_shift(_gray32(img_cal), _gray32(img_now))
    best_cost, best_shift = None, (0, 0)
    for dy, dx in ((d_dy, d_dx), (-d_dy, -d_dx), (0, 0)):
        cost = float(np.abs(_gray32(img_cal) - _gray32(np.roll(img_now, (dy, dx), axis=(0, 1)))).mean())
        if best_cost is None or cost < best_cost:
            best_cost, best_shift = cost, (dy, dx)
    dy, dx = best_shift
    shifted = np.roll(img_now, (dy, dx), axis=(0, 1))

    diff = np.abs(img_cal.astype(np.float32) - shifted.astype(np.float32)).mean(axis=2) / 255.0
    d4 = _block_mean(diff, k)
    H4, W4 = d4.shape

    x0 = y0 = 0
    x1, y1 = W4, H4
    if band:
        bx0, by0, bx1, by1 = [v / k for v in band]
        x0, y0 = max(0, int(bx0)), max(0, int(by0))
        x1, y1 = min(W4, int(bx1)), min(H4, int(by1))
    sub = d4[y0:y1, x0:x1]

    med = float(np.median(sub))
    mad = float(np.median(np.abs(sub - med))) + 1e-6
    thresh = max(float(tuning["hand_diff_min"]), med + 6.0 * mad)
    mask = sub > thresh

    comps = [c for c in _components(mask)
             if c["area"] >= float(tuning["hand_min_area_frac"]) * mask.size]
    if not comps:
        return {"found": False, "shift": [int(dy), int(dx)], "thresh": round(thresh, 4),
                "reason": "卡片上方的窄带里没有新增内容（可能没伸手）"}

    # 手指的特征是"又低又细"，大衣下摆是"又低又宽"。
    # 用 底边行号 - 1.5×底边宽度 打分，能把二者分开；太宽的直接排除（不可能是手指）。
    band_w = mask.shape[1]
    scored: list[tuple[float, int, int]] = []
    for c in comps:
        y_bottom = int(c["bbox"][3])
        x0, x1 = int(c["bbox"][0]), int(c["bbox"][2])
        run = np.flatnonzero(mask[y_bottom][x0:x1 + 1])
        width = int(run.size) if run.size else (x1 - x0 + 1)
        if width > 0.45 * band_w:
            continue
        scored.append((y_bottom - 1.5 * width, y_bottom, x0 + int(run[len(run) // 2]) if run.size else x1))
    if not scored:
        return {"found": False, "shift": [int(dy), int(dx)], "thresh": round(thresh, 4),
                "reason": "窄带里的新增内容都太宽（多半是大衣/手臂），没有找到手指"}
    best = max(scored, key=lambda s: s[0])
    _, tip_row, tip_col = best

    return {"found": True, "shift": [int(dy), int(dx)], "thresh": round(thresh, 4),
            "tip": [round((x0 + tip_col + 0.5) * k), round((y0 + tip_row + 0.5) * k)],
            "candidates": len(scored)}


def _find_task_model(tuning: dict[str, Any] | None = None) -> str | None:
    """找 hand_landmarker.task：环境变量 → zhike/vision/models/ → 仓库根目录。"""
    t = tuning or {}
    cands: list[str] = []
    if t.get("task_model"):
        cands.append(str(t["task_model"]))
    if os.environ.get("HAND_LANDMARKER_TASK"):
        cands.append(os.environ["HAND_LANDMARKER_TASK"])
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    cands += [os.path.join(here, "models", "hand_landmarker.task"),
              os.path.join(root, "hand_landmarker.task")]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def _pick_lowest_hand(hands: list[Any], w: int, h: int) -> dict[str, Any] | None:
    """多只手时取"指尖最靠下"的那只（更可能是在指桌面）。"""
    best = None
    for lm in hands:
        tip, dip = lm[8], lm[7]
        u, v = tip.x * w, tip.y * h
        cand = {"u": u, "v": v, "dir": (u - dip.x * w, v - dip.y * h)}
        if best is None or cand["v"] > best["v"]:
            best = cand
    return best


def _fingertip_with_solutions(img_rgb: np.ndarray, conf: float) -> dict[str, Any]:
    from mediapipe import solutions
    h, w = img_rgb.shape[:2]
    with solutions.hands.Hands(static_image_mode=True, max_num_hands=2,
                               min_detection_confidence=conf) as hands:
        res = hands.process(img_rgb)
    if not res.multi_hand_landmarks:
        return {"found": False, "reason": "MediaPipe(solutions) 没检测到手"}
    best = _pick_lowest_hand([m.landmark for m in res.multi_hand_landmarks], w, h)
    return {"found": True, "source": "solutions",
            "tip": [round(best["u"]), round(best["v"])],
            "tip_dir": [round(best["dir"][0], 1), round(best["dir"][1], 1)]}


def _ascii_safe_path(path: str) -> str:
    """MediaPipe 的 C++ 层读不了非 ASCII 路径（中文目录直接报 FileNotFoundError）。

    路径里有中文时，复制一份到临时目录（通常是纯英文）再加载。
    """
    try:
        path.encode("ascii")
        return path
    except UnicodeEncodeError:
        pass
    import shutil
    import tempfile
    base = os.path.join(tempfile.gettempdir(), "dsh_models")
    os.makedirs(base, exist_ok=True)
    dst = os.path.join(base, os.path.basename(path))
    try:
        if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(path):
            shutil.copyfile(path, dst)
        return dst
    except Exception:
        return path


_LANDMARKER_CACHE: dict[tuple[str, float], Any] = {}


def _get_task_landmarker(model_path: str, conf: float) -> Any:
    """模型加载一次、重复使用。每张图重新 create 一次大约多花 3–10 秒。"""
    key = (model_path, conf)
    if key in _LANDMARKER_CACHE:
        return _LANDMARKER_CACHE[key]
    from mediapipe.tasks.python import vision
    from mediapipe.tasks.python.core.base_options import BaseOptions

    opts = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=_ascii_safe_path(model_path)),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=2,
        min_hand_detection_confidence=conf,
    )
    marker = vision.HandLandmarker.create_from_options(opts)
    _LANDMARKER_CACHE[key] = marker
    return marker


def _fingertip_with_tasks(img_rgb: np.ndarray, conf: float, model_path: str) -> dict[str, Any]:
    import mediapipe as mp
    from mediapipe.tasks.python import vision

    h, w = img_rgb.shape[:2]
    marker = _get_task_landmarker(model_path, conf)
    mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(img_rgb))
    res = marker.detect(mp_img)
    if not res.hand_landmarks:
        return {"found": False, "reason": "MediaPipe(tasks) 没检测到手"}
    best = _pick_lowest_hand(res.hand_landmarks, w, h)
    return {"found": True, "source": "tasks",
            "tip": [round(best["u"]), round(best["v"])],
            "tip_dir": [round(best["dir"][0], 1), round(best["dir"][1], 1)]}


def find_fingertip(img_rgb: np.ndarray, tuning: dict[str, Any] | None = None) -> dict[str, Any]:
    """找食指指尖（第 8 号关键点）。先试 solutions，再试 Tasks，都不可用才报错。

    为什么不用差分/形状启发式：大衣、袖子和手指同色，"人的轮廓"和"手指"分不开。
    关键点模型认的是手的骨架，与颜色无关，也不依赖"卡片上方的窄带"这种脆弱假设。
    """
    _ensure_pydeps()
    t = {**DEFAULT_OCCLUSION, **(tuning or {})}
    conf = float(t.get("mp_min_conf", 0.35))
    try:
        import mediapipe as mp  # noqa: F401
    except Exception as e:
        return {"found": False, "reason": f"mediapipe 不可用（{type(e).__name__}: {e}）"}

    notes: list[str] = []

    # 途径一：老版 solutions.hands
    try:
        from mediapipe import solutions  # noqa: F401
        if hasattr(solutions, "hands"):
            r = _fingertip_with_solutions(img_rgb, conf)
            if r.get("found"):
                return r
            notes.append(r.get("reason", "solutions 没检测到手"))
        else:
            notes.append("solutions 模块里没有 hands")
    except Exception as e:
        notes.append(f"solutions 不可用（{type(e).__name__}）")

    # 途径二：新版 Tasks API（需要 .task 模型文件）
    model = _find_task_model(t)
    try:
        from mediapipe.tasks.python import vision
        if not hasattr(vision, "HandLandmarker"):
            notes.append("tasks 里没有 HandLandmarker")
        elif not model:
            notes.append("tasks 可用但缺 hand_landmarker.task 模型文件")
        else:
            r = _fingertip_with_tasks(img_rgb, conf, model)
            if r.get("found"):
                return r
            notes.append(r.get("reason", "tasks 没检测到手"))
    except Exception as e:
        notes.append(f"tasks 不可用（{type(e).__name__}: {e}）")

    return {"found": False, "reason": "；".join(notes)}


def judge_by_fingertip(img_now: np.ndarray, calib: dict[str, Any]) -> dict[str, Any]:
    """只靠指尖关键点判方向：指尖横坐标最近的那张卡，就是被指的那张。

    卡片位置优先用**本帧重新检测**的结果，失败才退回校准帧的位置。
    原因：手持/机器人转头会让整幅画面平移，死用校准位置会把"漂移"算成"离卡心很远"。
    """
    if not calib.get("ok"):
        return {"status": "error", "reason": "校准数据无效"}
    tip = find_fingertip(img_now, calib["tuning"])
    if not tip.get("found"):
        return {"status": "unknown", "reason": tip.get("reason", "没找到手")}

    live = calibrate(img_now, calib.get("specs"), calib["tuning"])
    stickers = live["stickers"] if live.get("ok") else calib["stickers"]
    used = "live" if live.get("ok") else "calib"

    u, v = tip["tip"][0], tip["tip"][1]
    stickers = stickers

    # 规则一：指尖落在某张卡的框内 → 直接判那张。
    # 不能只比"离谁卡心近"：指尖可以落在左边那张卡的内部，却离右边卡心更近。
    for s in stickers:
        x0, y0, x1, y1 = s["bbox"]
        mx, my = (x1 - x0) * 0.02, (y1 - y0) * 0.05
        if x0 - mx <= u <= x1 + mx and y0 - my <= v <= y1 + my:
            return {"hand": tip, "stickers_used": stickers, "card_pos_from": used,
                    "target_id": s["id"], "target_name": s["name"],
                    "hit": "inside_bbox", "tip_px": [u, v], "tip_reliable": True,
                    "status": "unique",
                    "reason": f"食指指尖 ({u},{v}) 落在「{s['name']}」卡框内"}

    # 规则二：框外 → 最近卡心，并有距离门限
    best = min(stickers, key=lambda s: abs(u - s["cx"]))
    gaps = sorted(abs(a["cx"] - b["cx"]) for i, a in enumerate(stickers) for b in stickers[i + 1:])
    typical = gaps[len(gaps) // 2] if gaps else calib["img_size"][0] * 0.3
    dist = abs(u - best["cx"])
    limit = 0.8 * typical

    base = {"hand": tip, "stickers_used": stickers, "card_pos_from": used,
            "target_id": best["id"], "target_name": best["name"],
            "hit": "nearest_center", "tip_px": [u, v],
            "tip_to_card_px": round(dist), "limit_px": round(limit)}
    # 指尖标记明显高于卡片带（模型可能切短了手指/把中段当指尖）→ 标为证据不可靠，
    # 判定仍给出，但下游必须知道"这一条是靠猜的"。
    card_top = min(s["bbox"][1] for s in stickers)
    card_h = max(s["bbox"][3] for s in stickers) - card_top
    if v < card_top - 0.25 * card_h:
        base["tip_reliable"] = False
        base["tip_warning"] = (f"指尖 y={v:.0f} 明显高于卡片带顶部 {card_top:.0f}，"
                               f"模型可能把手指中段当成指尖；判定仅供参考")
    else:
        base["tip_reliable"] = True
    if dist > limit:
        return {**base, "status": "unknown",
                "reason": f"指尖在卡片框外，且离最近卡心 {dist:.0f}px 超过门限 {limit:.0f}px"}
    return {**base, "status": "unique",
            "reason": f"指尖在卡片框外，取最近卡心「{best['name']}」 {dist:.0f}px（卡片位置取自{used}）"}



def _card_band(calib: dict[str, Any], img_size: tuple[int, int]) -> tuple[float, float, float, float]:
    """卡片正上方的窄带：纵向从卡顶往上约 22% 画面高、到卡顶稍稍往下；
    横向限制在卡片整体的左右跨度再放宽 10%，把画面边缘的对齐噪声挡在外面。"""
    top = min(s["bbox"][1] for s in calib["stickers"])
    left = min(s["bbox"][0] for s in calib["stickers"])
    right = max(s["bbox"][2] for s in calib["stickers"])
    W, H = img_size
    y0 = max(0.0, top - 0.22 * H)
    y1 = min(float(H), top + 0.03 * H)
    x0 = max(0.0, left - 0.10 * W)
    x1 = min(float(W), right + 0.10 * W)
    return (x0, y0, x1, y1)


def judge_direction(img_now: np.ndarray, img_cal: np.ndarray, calib: dict[str, Any]) -> dict[str, Any]:
    """指向法：指尖横坐标落在哪张卡上方，就判哪张；遮挡结果只作备注。"""
    if not calib.get("ok"):
        return {"status": "error", "reason": "校准数据无效"}
    t = calib["tuning"]
    band = _card_band(calib, (img_now.shape[1], img_now.shape[0]))
    hand = find_hand(img_now, img_cal, t, band)
    occ = judge(img_now, calib)
    base: dict[str, Any] = {"hand": hand, "occlusion": occ.get("target_name"),
                            "occlusion_status": occ.get("status")}

    if not hand["found"]:
        return {**base, "status": "unknown", "reason": hand["reason"]}

    tip_u = hand["tip"][0]
    stickers = calib["stickers"]
    best = min(stickers, key=lambda s: abs(tip_u - s["cx"]))
    gaps = sorted(abs(a["cx"] - b["cx"]) for i, a in enumerate(stickers) for b in stickers[i + 1:])
    typical = gaps[len(gaps) // 2] if gaps else (calib["img_size"][0] * 0.3)
    dist = abs(tip_u - best["cx"])
    limit = 0.75 * typical

    base.update({"target_id": best["id"], "target_name": best["name"],
                 "tip_to_card_px": round(dist), "limit_px": round(limit)})

    if dist > limit:
        return {**base, "status": "unknown",
                "reason": f"指尖横坐标离最近卡片 {dist:.0f}px，超过门限 {limit:.0f}px，判定为没在指"}

    agree = ""
    if occ.get("status") == "unique":
        agree = "；遮挡也指向同一张" if occ.get("target_id") == best["id"] \
            else f"；注意遮挡更像「{occ.get('target_name')}」，仅作参考"
    return {**base, "status": "unique",
            "reason": f"指尖在「{best['name']}」附近 {dist:.0f}px{agree}"}




def draw_debug(img: Image.Image, stickers: list[dict[str, Any]],
               point: tuple[float, float] | None, result: dict[str, Any]) -> Image.Image:
    canvas = img.convert("RGB").copy()
    d = ImageDraw.Draw(canvas)
    for s in stickers:
        if not s.get("found"):
            continue
        x0, y0, x1, y1 = s["bbox"]
        d.rectangle([x0, y0, x1, y1], outline=(255, 255, 255), width=3)
        d.text((x0 + 6, y0 + 4), f"#{s['id']}", fill=(255, 255, 255))
        d.ellipse([s["u"] - 6, s["v"] - 6, s["u"] + 6, s["v"] + 6], fill=(255, 255, 0))
    if point:
        u, v = point
        d.line([u - 18, v, u + 18, v], fill=(255, 0, 0), width=3)
        d.line([u, v - 18, u, v + 18], fill=(255, 0, 0), width=3)
    d.text((10, 10), f"{result['status']} -> {result.get('target_id')}", fill=(255, 0, 0))
    return canvas


# ---------------------------------------------------------------- 自测

def _selftest() -> int:
    rng = np.random.default_rng(0)
    w, h = 1280, 720
    img = np.full((h, w, 3), 120, dtype=np.uint8)
    img = np.clip(img.astype(np.int16) + rng.integers(-8, 8, img.shape), 0, 255).astype(np.uint8)

    colors = [(0, 200, 200), (220, 0, 200), (150, 255, 0)]
    centers = [(250, 400), (640, 400), (1030, 400)]
    side = 140
    for (cx, cy), c in zip(centers, colors):
        img[cy - side // 2: cy + side // 2, cx - side // 2: cx + side // 2] = c

    stickers = find_stickers(img, DEFAULT_SPECS)
    ok = True
    print("检测到的贴纸：")
    for s, exp in zip(stickers, centers):
        if not s["found"]:
            print(f"  #{s['id']} 未找到  <-- 失败")
            ok = False
            continue
        du, dv = s["u"] - exp[0], s["v"] - exp[1]
        print(f"  #{s['id']} {s['name']}: 质心=({s['u']:.0f},{s['v']:.0f}) 期望={exp} 偏差=({du:+.0f},{dv:+.0f}) 面积={s['area_px']:.0f}px")
        if abs(du) > 3 or abs(dv) > 3:
            ok = False
            print("     <-- 偏差过大")

    cases = [
        ("指向 1 号正中", (250, 400), "unique", 1),
        ("指向 2 号正中", (640, 400), "unique", 2),
        ("指向 3 号正中", (1030, 400), "unique", 3),
        ("落在 1/2 之间", (445, 400), "ambiguous", None),
        ("指向画面左下角（没在指）", (80, 680), "unknown", None),
    ]
    print("\n落区判定：")
    for label, pt, want_status, want_id in cases:
        r = locate(pt[0], pt[1], stickers, (w, h))
        got = r["status"]
        good = (got == want_status) and (want_id is None or r.get("target_id") == want_id)
        ok = ok and good
        extra = f" target={r.get('target_id')} dist={r.get('distance_px')} limit={r.get('limit_px')}"
        print(f"  [{'PASS' if good else 'FAIL'}] {label}: {got} 期望 {want_status}{extra}")

    Image.fromarray(img).save("selftest_桌面.png")
    print("\n合成图已保存为 selftest_桌面.png")
    print("\n自测结果：", "全部通过" if ok else "有失败项")
    return 0 if ok else 1


# ---------------------------------------------------------------- 命令行

def _draw_occlusion(pil: Image.Image, calib: dict[str, Any], result: dict[str, Any]) -> Image.Image:
    canvas = pil.convert("RGB").copy()
    d = ImageDraw.Draw(canvas)
    ratios = {r["id"]: r["ratio"] for r in result.get("ratios", [])
              or result.get("occlusion_ratios", [])}
    for s in (result.get("stickers_used") or calib["stickers"]):
        x0, y0, x1, y1 = s["bbox"]
        hit = s["id"] == result.get("target_id") and result.get("status") == "unique"
        color = (0, 255, 0) if hit else (255, 255, 255)
        d.rectangle([x0, y0, x1, y1], outline=color, width=4)
        d.text((x0 + 6, y0 + 4), f"{s['name']} {ratios.get(s['id'], 0):.2f}", fill=color)
        d.line([s["cx"], y0 - 6, s["cx"], y1 + 6], fill=(255, 0, 255), width=2)
    hand = result.get("hand") or {}
    if hand.get("found"):
        tu, tv = hand["tip"]
        d.line([tu - 20, tv, tu + 20, tv], fill=(0, 255, 255), width=3)
        d.line([tu, tv - 20, tu, tv + 20], fill=(0, 255, 255), width=3)
        d.text((tu + 12, tv - 28), f"tip x={tu}", fill=(0, 255, 255))
    d.text((10, 10), f"{result.get('status')} -> {result.get('target_name')}", fill=(255, 0, 0))
    return canvas


def _natural_key(name: str) -> list[Any]:
    import re
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", name)]


def _run_batch(calib: dict[str, Any], folder: str, out_dir: str | None,
               max_width: int, skip: str | None,
               calib_img: np.ndarray | None = None, mode: str = "direction") -> int:
    import csv
    import os

    exts = (".jpg", ".jpeg", ".png", ".bmp")
    files = [f for f in os.listdir(folder) if f.lower().endswith(exts)]
    if skip:
        files = [f for f in files if f != skip]
    files.sort(key=_natural_key)
    if not files:
        print(f"目录里没有图片：{folder}")
        return 1

    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    rows = []
    for name in files:
        path = os.path.join(folder, name)
        try:
            pil, img = _load_downscaled(path, max_width)
        except Exception as e:
            rows.append([name, "error", "", "", "", "", f"读取失败: {e}"])
            continue
        if mode == "fingertip":
            r = judge_by_fingertip(img, calib)
            tip = (r.get("hand") or {}).get("tip", ["", ""])
            rows.append([
                name, r.get("status", ""), r.get("target_name", ""),
                tip[0] if tip else "", r.get("tip_to_card_px", ""), "",
                r.get("reason", ""),
            ])
        elif mode == "direction" and calib_img is not None:
            r = judge_direction(img, calib_img, calib)
            occ = judge(img, calib)
            tip = (r.get("hand") or {}).get("tip", ["", ""])
            rows.append([
                name, r.get("status", ""), r.get("target_name", ""),
                tip[0] if tip else "", r.get("tip_to_card_px", ""),
                f"{occ.get('target_name', '')}({occ.get('status', '')})",
                r.get("reason", ""),
            ])
        else:
            r = judge(img, calib)
            ratios = {x["id"]: x["ratio"] for x in r.get("ratios", [])}
            rows.append([
                name, r.get("status", ""), r.get("target_name", ""),
                f"{r.get('drop', 0):.2f}",
                f"{ratios.get(1, 0):.3f} {ratios.get(2, 0):.3f} {ratios.get(3, 0):.3f}",
                "", r.get("reason", ""),
            ])
        if out_dir:
            _draw_occlusion(pil, calib, r).save(
                os.path.join(out_dir, f"{os.path.splitext(name)[0]}_judge.png"))

    header = ["文件", "状态", "判定", "指尖x", "距卡心", "遮挡辅助", "说明"]
    if out_dir:
        csv_path = os.path.join(out_dir, "report.csv")
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        print(f"\n明细已写入 {csv_path}")

    print("\n" + "  ".join(f"{h:<10}" for h in header))
    for r in rows:
        print("  ".join(f"{str(v)[:10]:<10}" for v in r))

    from collections import Counter
    c = Counter(r[1] for r in rows)
    print("\n统计：" + "，".join(f"{k}={v}" for k, v in c.items()))
    return 0


def _check_deps() -> int:
    """一键体检：Python、numpy、Pillow、.pydeps、mediapipe 是否就位。

    现场排查用。任何一项缺了都会直接说缺什么，而不是等到判定时才炸。
    """
    import os
    print(f"Python      : {sys.version.split()[0]} ({sys.platform})")
    try:
        import numpy
        print(f"numpy       : {numpy.__version__}")
    except Exception as e:
        print(f"numpy       : 缺失 ({e})")
    try:
        from PIL import Image as _I
        print(f"Pillow      : OK")
    except Exception as e:
        print(f"Pillow      : 缺失 ({e})")

    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    pydeps = os.path.join(root, ".pydeps")
    print(f".pydeps     : {'存在 ' + pydeps if os.path.isdir(pydeps) else '不存在（' + pydeps + '）'}")

    _ensure_pydeps()
    try:
        import mediapipe as mp
        try:
            from importlib.metadata import version as _v
            ver = _v("mediapipe")
        except Exception:
            ver = getattr(mp, "__version__", "?")

        # 新版 mediapipe 不一定自动导入子模块，hasattr 会误报，所以显式 import 两个 API
        sol_hands = False
        try:
            from mediapipe import solutions as _sol
            sol_hands = hasattr(_sol, "hands")
        except Exception:
            sol_hands = hasattr(getattr(mp, "solutions", None), "hands")

        tasks_vision = False
        try:
            from mediapipe.tasks.python import vision as _vis
            tasks_vision = hasattr(_vis, "HandLandmarker")
        except Exception:
            pass

        print(f"mediapipe   : {ver}   solutions.hands={'有' if sol_hands else '没有'}"
              f"   tasks.HandLandmarker={'有' if tasks_vision else '没有'}")
        model = _find_task_model(None)
        if model:
            size_mb = os.path.getsize(model) / 1024 / 1024
            print(f"模型文件    : 找到 {model}  ({size_mb:.1f} MB)")
        else:
            print("模型文件    : 没找到 hand_landmarker.task")
        if not sol_hands and not tasks_vision:
            print("              → 两套 API 都没有，这个安装不可用，需要重装 0.10.x")
        elif not sol_hands and not model:
            print("              → 走 Tasks API，但没有模型文件；放一份到 zhike/vision/models/hand_landmarker.task")
    except Exception as e:
        print(f"mediapipe   : 缺失（{type(e).__name__}: {e}）")
        print("              → 装：pip install \"mediapipe>=0.10.14,<1.0\" -i https://pypi.tuna.tsinghua.edu.cn/simple")
    return 0


def main(argv: list[str] | None = None) -> int:
    try:  # Windows 控制台默认 GBK，中文输出会炸，这里统一成 UTF-8
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="菜单贴纸定位 + 落区判定")
    ap.add_argument("--image", help="单张测试图片")
    ap.add_argument("--point", nargs=2, type=float, metavar=("U", "V"), help="指尖/点击的像素坐标")
    ap.add_argument("--debug", help="输出调试图的路径")
    ap.add_argument("--config", help="贴纸配置 JSON（含 specs 数组）")
    ap.add_argument("--calib", help="校准帧图片（空白对照：没有手的画面）")
    ap.add_argument("--batch", help="批量模式：对该目录内所有图片判定")
    ap.add_argument("--out", help="批量输出目录（report.csv + 判定图）")
    ap.add_argument("--selftest", action="store_true", help="用合成图自测")
    ap.add_argument("--check", action="store_true", help="体检：numpy/Pillow/mediapipe/.pydeps 是否就位")
    ap.add_argument("--mode", choices=["fingertip", "direction", "occlusion"], default="fingertip",
                    help="fingertip=MediaPipe 指尖（默认）；direction=差分找手；occlusion=只看谁被遮住")
    ap.add_argument("--mp-conf", type=float, default=0.10,
                    help="MediaPipe 手部检测置信度阈值（默认 0.10；实测 0.35 会漏掉部分手出画的帧）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if args.check:
        return _check_deps()

    specs = BRAND_SPECS
    if args.config:
        with open(args.config, "r", encoding="utf-8") as f:
            specs = json.load(f)["specs"]

    # ---- 遮挡法：校准帧 + 判定
    if args.calib:
        try:
            _, cimg = _load_downscaled(args.calib, DEFAULT_OCCLUSION["max_width"])
        except Exception as e:
            print(json.dumps({"status": "error", "reason": f"校准帧读取失败: {e}"}, ensure_ascii=False))
            return 2
        calib = calibrate(cimg, specs)
        if not calib["ok"]:
            print(json.dumps(calib, ensure_ascii=False, indent=2))
            return 3
        calib["tuning"]["mp_min_conf"] = float(args.mp_conf)
        print("校准完成：")
        for s in calib["stickers"]:
            print(f"  #{s['id']} {s['name']}  面积={s['area_ref']:.0f}px  中心=({s['cx']:.0f},{s['cy']:.0f})")

        if args.batch:
            import os
            skip = os.path.basename(args.calib)
            return _run_batch(calib, args.batch, args.out,
                              int(DEFAULT_OCCLUSION["max_width"]), skip,
                              calib_img=cimg, mode=args.mode)

        if not args.image:
            print(json.dumps(calib, ensure_ascii=False, indent=2))
            return 0
        try:
            pil, img = _load_downscaled(args.image, int(DEFAULT_OCCLUSION["max_width"]))
        except Exception as e:
            print(json.dumps({"status": "error", "reason": f"图片读取失败: {e}"}, ensure_ascii=False))
            return 2
        result = (judge_direction(img, cimg, calib) if args.mode == "direction"
                  else judge_by_fingertip(img, calib) if args.mode == "fingertip"
                  else judge(img, calib))
        if args.debug:
            _draw_occlusion(pil, calib, result).save(args.debug)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    # ---- 点判定：给一个坐标，判断落在哪张上
    if not args.image:
        ap.error("需要 --image / --calib / --selftest 其中之一")

    try:
        pil = Image.open(args.image)
        pil.load()
    except Exception as e:  # 硬故障，绝不伪装成 unknown
        print(json.dumps({"status": "error", "reason": f"图片读取失败: {e}"}, ensure_ascii=False))
        return 2

    img = np.asarray(pil.convert("RGB"))
    stickers = find_stickers(img, specs)
    result: dict[str, Any] = {"stickers": stickers}
    if args.point:
        result.update(locate(args.point[0], args.point[1], stickers, (pil.width, pil.height)))
    else:
        result["status"] = "no_point"
        result["reason"] = "只做了贴纸检测，没有给 --point"

    if args.debug:
        draw_debug(pil, stickers, tuple(args.point) if args.point else None, result).save(args.debug)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
