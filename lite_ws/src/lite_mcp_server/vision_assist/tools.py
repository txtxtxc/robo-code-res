"""框架无关的工具实现：本地视觉（菜单卡/放物区/货架/手部）+ physbrain 顾问 + guard 只读钩子。

分工口径（为什么这样切）：
    - **本地几何**（菜单卡、放物区、货架、手部关键点）全部走 attach 里的离线算法：
      几十毫秒、无需标定、不出画面，适合 30 fps 固定机位；
    - **physbrain** 只在"本地判不出来"时做顾问（货架牌子确认、菜单歧义时的指尖提示），
      结果一律标 ``advisory``，不改变本地判定；
    - **guard** 只读决策文件（见 guard_hook），本服务从不发运动指令。

约定（与 lite_mcp_server 一致）：工具函数**从不抛异常**，失败返回
``[json_text]``，``{"ok": false, "reason": "为什么 + 下一步"}``。
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from typing import Any

from . import __version__, guard_hook
from .config import Config
from .physbrain_client import PhysbrainClient

TOOL_NAMES = [
    "va_capabilities",
    "va_slots",
    "va_stock",
    "va_hand",
    "va_menu_init",
    "va_menu_judge",
    "va_guard_status",
]

_ATTACHED = False


# --------------------------------------------------------------------- 模块装载
def _attach_modules(cfg: Config) -> None:
    """把 vendored attach 目录（与可选隔离依赖目录）放到 sys.path 最前。

    必须在 import menu_locator/slots/stock/hand_vis 之前调用：menu_locator 在
    import 时就导入 numpy/PIL，mediapipe 对 numpy 大版本敏感，隔离目录要先生效。
    """
    global _ATTACHED
    if _ATTACHED:
        return
    deps = (cfg.mediapipe.deps_dir or "").strip()
    if deps and os.path.isdir(deps):
        os.environ.setdefault("MENU_LOCATOR_DEPS", deps)
        if deps not in sys.path:
            sys.path.insert(0, deps)
    attach_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "attach")
    if attach_dir not in sys.path:
        sys.path.insert(0, attach_dir)
    task = (cfg.mediapipe.task_model or "").strip()
    if task:
        os.environ.setdefault("HAND_LANDMARKER_TASK", task)
    os.environ.setdefault("MPLBACKEND", "Agg")   # mediapipe 会 import matplotlib
    _ATTACHED = True


def _import_attach(name: str):
    return importlib.import_module(name)


# --------------------------------------------------------------------- 小工具
class SandboxError(ValueError):
    pass


def _roots(cfg: Config) -> tuple[str, ...]:
    return tuple(os.path.abspath(os.path.expanduser(str(d)))
                 for d in cfg.images.allow_dirs if str(d).strip())


def _resolve_in(cfg: Config, path: str, field: str, *, must_exist: bool = True) -> str:
    raw = str(path or "").strip()
    if not raw:
        raise SandboxError(f"{field} is empty")
    p = os.path.abspath(os.path.expanduser(raw))
    roots = _roots(cfg)
    if not any(p == root or p.startswith(root + os.sep) for root in roots):
        raise SandboxError(f"{field} is outside allowed image dirs {list(roots)}: {p}")
    if must_exist:
        if not os.path.isfile(p):
            raise SandboxError(f"{field} does not exist: {p}")
    else:
        parent = os.path.dirname(p) or "."
        if not os.path.isdir(parent):
            raise SandboxError(f"{field} parent directory does not exist: {parent}")
    return p


def _text(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _fail(reason: str, **extra: Any) -> list[Any]:
    payload: dict[str, Any] = {"ok": False, "reason": reason}
    payload.update(extra)
    return [_text(payload)]


def _image_block(data: bytes, fmt: str = "jpeg") -> Any:
    from physbrain_mcp.mcp_compat import image_content

    return image_content(data, fmt)


def _image_block_from_file(path: str) -> Any | None:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    fmt = "png" if path.lower().endswith(".png") else "jpeg"
    return _image_block(data, fmt)


def _save_debug(pil, path: str, res: dict) -> None:
    try:
        pil.convert("RGB").save(path)
        res["debug_image"] = path
    except Exception as exc:
        res.setdefault("warnings", []).append(f"debug image save failed: {exc}")


def _module_report(cfg: Config) -> dict:
    _attach_modules(cfg)
    report: dict[str, Any] = {}
    try:
        import numpy as np

        report["numpy"] = {"ok": True, "version": np.__version__, "path": np.__file__}
    except Exception as exc:
        report["numpy"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        import PIL

        report["pillow"] = {"ok": True, "version": PIL.__version__}
    except Exception as exc:
        report["pillow"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    try:
        import mediapipe as mp

        report["mediapipe"] = {"ok": True, "version": mp.__version__}
    except Exception as exc:
        report["mediapipe"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    model = {"path": None, "present": False}
    try:
        menu_locator = _import_attach("menu_locator")
        if menu_locator._IMPORT_ERROR:
            report.setdefault("attach", {})["import_error"] = menu_locator._IMPORT_ERROR
        path = menu_locator._find_task_model(None)
        model = {"path": path, "present": bool(path and os.path.isfile(path))}
    except Exception as exc:
        report.setdefault("attach", {})["import_error"] = f"{type(exc).__name__}: {exc}"
    report["hand_model"] = model
    return report


# ----------------------------------------------------------------------- tools
def capabilities(cfg: Config, client: PhysbrainClient | None) -> list[Any]:
    """Report modules, hand model, physbrain link, guard hook state and the tool list."""
    _attach_modules(cfg)
    probe = client.probe() if client is not None else {
        "reachable": False, "error": "physbrain client disabled"}
    payload = {
        "ok": True,
        "service": "vision_assist",
        "version": __version__,
        "tools": TOOL_NAMES,
        "modules": _module_report(cfg),
        "physbrain": {
            "url": client.cfg.url if client is not None else None,
            "token_configured": bool(client is not None and client.cfg.token),
            "advisory_only": True,
            **probe,
        },
        "guard": guard_hook.status(cfg.guard),
        "images": {
            "allow_dirs": list(_roots(cfg)),
            "max_width": int(cfg.images.max_width),
            "note": ("image/debug/session paths must be inside allow_dirs; "
                     "camera frames from get_camera_image(save_path=...) under /tmp fit this"),
        },
        "notes": [
            "local geometry runs offline (numpy/Pillow, no camera calibration)",
            "hand landmark detection needs mediapipe + hand_landmarker.task",
            "physbrain results are advisory only; local verdicts are never overridden",
        ],
    }
    return [_text(payload)]


def slots_check(cfg: Config, *, image_path: str, blank_path: str = "",
                session_path: str = "", slots: list[str] | tuple[str, ...] = (),
                prefer: str = "rightmost", debug_image_path: str = "") -> list[Any]:
    """Judge which fixed placement slots are empty, via blank-frame differencing."""
    try:
        _attach_modules(cfg)
        slots_mod = _import_attach("slots")
        image = _resolve_in(cfg, image_path, "image_path")
        blank = _resolve_in(cfg, blank_path, "blank_path") if blank_path else ""
        session = _resolve_in(cfg, session_path, "session_path") if session_path else ""
        debug = (_resolve_in(cfg, debug_image_path, "debug_image_path", must_exist=False)
                 if debug_image_path else "")
    except SandboxError as exc:
        return _fail(str(exc))
    if prefer not in ("leftmost", "rightmost"):
        return _fail("prefer must be 'leftmost' or 'rightmost'")
    res = slots_mod.evaluate(image=image, blank=blank, slots_spec=list(slots or ()),
                             session=session or None, prefer=prefer,
                             max_width=int(cfg.images.max_width))
    pil = res.pop("_pil", None)
    if res.get("ok") and debug and pil is not None:
        _save_debug(slots_mod._draw(pil, res.get("slots") or [], res.get("suggestion")),
                    debug, res)
    if res.get("ok") and debug and os.path.isfile(debug):
        block = _image_block_from_file(debug)
        if block is not None:
            return [_text(res), block]
    return [_text(res)]


def _confirm_brands(cfg: Config, client: PhysbrainClient, image_path: str,
                    stock_res: dict, brands_raw: str) -> dict:
    """physbrain 顾问：每个品牌定位一次，点落在哪个货品框里就记到哪个 id。"""
    brands = [b.strip() for b in brands_raw.split(",") if b.strip()]
    img_w, img_h = (stock_res.get("img_size") or [0, 0])[:2]
    probes: list[dict] = []
    for brand in brands:
        got = client.locate_point(brand, image_path=image_path)
        entry: dict[str, Any] = {"brand": brand, "ok": bool(got.get("ok"))}
        if got.get("ok"):
            pt = got.get("point_pixels") or {}
            theirs = got.get("image") or {}
            tw = float(theirs.get("width") or img_w or 1.0)
            th = float(theirs.get("height") or img_h or 1.0)
            x = float(pt.get("x") or 0.0) * (img_w / tw if tw else 1.0)
            y = float(pt.get("y") or 0.0) * (img_h / th if th else 1.0)
            entry["point_in_stock_frame"] = {"x": round(x, 1), "y": round(y, 1)}
            hit = None
            for it in stock_res.get("items") or []:
                x0, y0, x1, y1 = it["bbox"]
                pad = 8.0
                if x0 - pad <= x <= x1 + pad and y0 - pad <= y <= y1 + pad:
                    hit = it.get("id")
                    break
            entry["item_id"] = hit
            entry["advisory"] = ("best-effort grounding; absence/shape errors are common, "
                                 "confirm against the debug image before acting")
        else:
            entry["reason"] = got.get("reason")
        probes.append(entry)
    return {
        "brands": brands,
        "probes": probes,
        "note": ("advisory only; one locate call per brand, then point-in-bbox matching. "
                 "Unmatched brands may simply be absent or misgrounded."),
    }


def stock_scan(cfg: Config, client: PhysbrainClient | None, *, image_path: str,
               roi: str = "", blank_path: str = "", columns: int = 0,
               confirm_brands: bool = False, brands: str = "可口可乐,雪碧,芬达",
               debug_image_path: str = "") -> list[Any]:
    """Locate shelf items by hue; optionally confirm unknown brands via physbrain."""
    try:
        _attach_modules(cfg)
        stock_mod = _import_attach("stock")
        image = _resolve_in(cfg, image_path, "image_path")
        blank = _resolve_in(cfg, blank_path, "blank_path") if blank_path else ""
        debug = (_resolve_in(cfg, debug_image_path, "debug_image_path", must_exist=False)
                 if debug_image_path else "")
    except SandboxError as exc:
        return _fail(str(exc))
    res = stock_mod.detect_stock(image=image, roi=roi or None, blank=blank or None,
                                 columns=int(columns or 0),
                                 max_width=int(cfg.images.max_width))
    pil = res.pop("_pil", None)
    if res.get("ok") and confirm_brands:
        if client is None:
            res["brand_probe"] = {"skipped": True, "reason": "physbrain client disabled"}
        else:
            res["brand_probe"] = _confirm_brands(cfg, client, image, res, brands)
    if res.get("ok") and debug and pil is not None:
        _save_debug(stock_mod._draw(pil, res), debug, res)
    if res.get("ok") and debug and os.path.isfile(debug):
        block = _image_block_from_file(debug)
        if block is not None:
            return [_text(res), block]
    return [_text(res)]


def hand_landmarks(cfg: Config, *, image_path: str, max_hands: int = 2,
                   conf: float = 0.10, debug_image_path: str = "") -> list[Any]:
    """Detect hands and return all 21 landmarks per hand (hand/1 contract)."""
    try:
        _attach_modules(cfg)
        hand_vis = _import_attach("hand_vis")
        image = _resolve_in(cfg, image_path, "image_path")
        debug = (_resolve_in(cfg, debug_image_path, "debug_image_path", must_exist=False)
                 if debug_image_path else "")
    except SandboxError as exc:
        return _fail(str(exc))
    res = hand_vis.detect(image=image, num_hands=max(1, min(int(max_hands or 2), 4)),
                          conf=float(conf), max_width=int(cfg.images.max_width))
    pil = res.pop("_pil", None)
    if res.get("ok") and debug and pil is not None:
        try:
            hand_vis.draw(pil, res).save(debug)
            res["debug_image"] = debug
        except Exception as exc:
            res.setdefault("warnings", []).append(f"debug image save failed: {exc}")
    if res.get("ok") and debug and os.path.isfile(debug):
        block = _image_block_from_file(debug)
        if block is not None:
            return [_text(res), block]
    return [_text(res)]


def menu_init(cfg: Config, *, blank_image_path: str, session_out_path: str,
              brands: str = "可口可乐,雪碧,芬达",
              slots: list[str] | tuple[str, ...] = (),
              manual_cards: list[str] | tuple[str, ...] = (),
              n_cards: int = 0) -> list[Any]:
    """Calibrate a menu session from a blank frame and write session JSON."""
    try:
        _attach_modules(cfg)
        menu_locator = _import_attach("menu_locator")
        blank = _resolve_in(cfg, blank_image_path, "blank_image_path")
        out_path = _resolve_in(cfg, session_out_path, "session_out_path", must_exist=False)
    except SandboxError as exc:
        return _fail(str(exc))
    brand_list = [b.strip() for b in brands.split(",") if b.strip()]
    n = int(n_cards or len(brand_list) or 3)
    try:
        _, img = menu_locator._load_downscaled(blank, int(cfg.images.max_width))
    except Exception as exc:
        return _fail(f"cannot read blank image: {exc}")
    h, w = img.shape[:2]

    slot_boxes: list[dict[str, Any]] = []
    for i, spec in enumerate(slots or (), start=1):
        box = menu_locator.parse_boxes(spec, (w, h))
        if box is None:
            return _fail(f"bad slot spec {spec!r}: expected 'x0,y0,x1,y1'")
        slot_boxes.append({"id": i, "bbox": box["bbox"]})
    manual: list[dict[str, Any]] = []
    for spec in manual_cards or ():
        box = menu_locator.parse_boxes(spec, (w, h))
        if box is None:
            return _fail(f"bad manual card spec {spec!r}: expected 'x0,y0,x1,y1'")
        manual.append({"bbox": box["bbox"]})

    sess = menu_locator.make_session(img, brand_list, n_cards=n,
                                     slots=slot_boxes or None,
                                     blank_path=blank,
                                     manual_cards=manual or None)
    if not sess.get("ok"):
        return [_text({"ok": False, "reason": sess.get("reason", "session build failed"),
                       "detail": sess})]
    try:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(sess, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        return _fail(f"cannot write session: {exc}")
    return [_text({"ok": True, "session_path": out_path, "session": sess})]


def _advise_fingertip(client: PhysbrainClient, image_path: str) -> dict:
    got = client.locate_point("the fingertip of the person's pointing hand",
                              image_path=image_path)
    out: dict[str, Any] = {"ok": bool(got.get("ok")),
                           "advisory": ("physbrain grounding is best-effort; this does not "
                                        "change the local verdict")}
    if got.get("ok"):
        out["point_pixels"] = got.get("point_pixels")
        out["image"] = got.get("image")
    else:
        out["reason"] = got.get("reason")
    return out


def menu_judge(cfg: Config, client: PhysbrainClient | None, *, session_path: str,
               image_path: str, consult_physbrain: bool = False,
               debug_image_path: str = "") -> list[Any]:
    """Judge which menu card a pointing fingertip selects, using a saved session."""
    try:
        _attach_modules(cfg)
        menu_locator = _import_attach("menu_locator")
        session = _resolve_in(cfg, session_path, "session_path")
        image = _resolve_in(cfg, image_path, "image_path")
        debug = (_resolve_in(cfg, debug_image_path, "debug_image_path", must_exist=False)
                 if debug_image_path else "")
    except SandboxError as exc:
        return _fail(str(exc))
    try:
        with open(session, "r", encoding="utf-8") as f:
            sess = json.load(f)
    except Exception as exc:
        return _fail(f"cannot read session: {exc}")
    try:
        pil, img = menu_locator._load_downscaled(image, int(cfg.images.max_width))
        res = menu_locator.judge_with_session(img, sess)
    except Exception as exc:
        return _fail(f"judge failed: {type(exc).__name__}: {exc}")

    if consult_physbrain and res.get("status") in ("ambiguous", "unknown", "error"):
        if client is None:
            res["physbrain_advisory"] = {"skipped": True,
                                         "reason": "physbrain client disabled"}
        else:
            res["physbrain_advisory"] = _advise_fingertip(client, image)

    if debug:
        try:
            sized = menu_locator.session_for_size(sess, (img.shape[1], img.shape[0]))
            canvas = menu_locator._draw_session(pil, sized if sized.get("ok") else sess, res)
            canvas.save(debug)
            res["debug_image"] = debug
        except Exception as exc:
            res.setdefault("warnings", []).append(f"debug image save failed: {exc}")
    if debug and os.path.isfile(debug):
        block = _image_block_from_file(debug)
        if block is not None:
            return [_text(res), block]
    return [_text(res)]


def guard_status(cfg: Config) -> list[Any]:
    """Read the reserved guard decision file (read-only; never commands motion)."""
    return [_text(guard_hook.status(cfg.guard))]
