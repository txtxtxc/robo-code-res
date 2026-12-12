"""联动翻译层：把「听到的」和「看到的」翻成屏显事件，驱动自动切换。

调度层拿到的是两个模块各自的字典，形状由各自的交接文档定：

    语音 —— `zhike.control` 的 understanding（ready / waiting_vision / clarifying /
             cancelled / ignored / failed），或它 `/api/voice/state` 的快照
    视觉 —— `zhike.vision.menu_locator` 的判定（unique / ambiguous / unknown / error）

这里只负责**翻译与取舍**，三条硬规矩：

    1. 视觉只回答「指的是哪一张」：unknown 不许猜，error 不能当成「这里没东西」。
       数量与订单归语音侧；只有当语音卡在 waiting_vision 等不到回音时，
       调度层才拿「语音说的数量 + 视觉指的品名」先把清单铺出来。
    2. 一次确认阶段：复述上屏才算窗口开着，答过一次（肯定 / 否定 / 漏拿）就关。
       没开着的时候，「好的」只是闲聊，不能当成授权执行。
    3. 漏拿 / 错拿切困惑表情，说「可能我没有听清楚，能再说一遍吗」。

同一份快照会被轮询多次，所以每条结果都带去重键；过期的重复不会二次上屏。
纯标准库，可离线单测；调视觉脚本走子进程，不把 numpy / mediapipe 拖进屏显模块。
"""

import csv
import json
import os
import subprocess
import sys
import threading
import time

from .scenes import (AFFIRM_WORDS, SCENES, VISION_SCENES, VOICE_SCENES, answer_kind, item_id_for)
from .state import DEFAULT_LABELS

VISION_STATUSES = ("unique", "ambiguous", "unknown", "error")

# 屏上要念的是「瓶装水」这样的说法，而不是协议里的 item_id
SCENES_LABELS = dict(DEFAULT_LABELS)

# 视觉认的是卡片编号（1/2/3），执行侧要的是料位号。默认按编号排，调用方可换。
DEFAULT_SLOT_MAP = {1: "S1", 2: "S2", 3: "S3"}

# menu_locator 的 CSV 表头（批量评测就是这么写的），英文表头也认
CSV_KEYS = {
    "状态": "status", "判定": "target_name", "卡号": "target_id", "文件": "file",
    "指尖x": "tip_x", "距卡心": "tip_dx", "遮挡辅助": "occlusion", "说明": "reason",
    "turn": "turn_id",
}

LOCATOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "vision", "menu_locator.py")

VOICE_STATES = ("idle", "parsing", "waiting_vision", "clarifying", "ready",
                "cancelled", "failed", "ignored")

# 语音服务的状态是给评委看的中文，接口只发中文时也能翻成情境
VOICE_STATE_LABELS = {"理解完成": "ready", "等待视觉": "waiting_vision",
                      "需要澄清": "clarifying", "已取消": "cancelled",
                      "未检测到任务": "ignored", "理解失败": "failed"}


def _clip_text(text, limit=200):
    if text is None:
        return ""
    if isinstance(text, dict):
        # 语音快照里 transcript 是个对象：{"text":..., "asr_status":...}
        return _clip_text(text.get("text") or text.get("raw_text"), limit)
    return " ".join(str(text).split())[:limit]


# --------------------------------------------------------------- 归一化

def _as_dict(payload, *keys):
    """从快照 / latest / understanding 这几层壳里捞出真正那份 understanding。"""
    if isinstance(payload, str):
        return {"raw_text": payload}
    if not isinstance(payload, dict):
        return None
    for key in keys:
        inner = payload.get(key)
        if isinstance(inner, dict):
            return _as_dict(inner, *keys)
    if any(k in payload for k in ("state", "understanding", "tasks", "changes",
                                  "raw_text", "normalized_text")):
        return payload
    return None


def parse_voice(payload):
    """把语音侧的任意壳（快照 / latest / understanding / 一句话）拍平成一个字典。

    返回：{"text","state","route","tasks","changes","clarification","error",
           "turn_id","request_id","session_id","order_version"}
    """
    u = _as_dict(payload, "understanding", "latest", "data")
    if u is None:
        return {"state": None, "text": ""}
    metadata = {}
    shell = payload
    while isinstance(shell, dict):
        for key in ("session_id", "turn_id", "request_id", "order_version", "confirmation_id"):
            if shell.get(key) is not None and key not in metadata:
                metadata[key] = shell[key]
        nested = next((shell[k] for k in ("understanding", "latest", "data")
                       if isinstance(shell.get(k), dict)), None)
        if nested is None:
            break
        shell = nested
    u = {**u, **metadata}
    frame = u.get("frame") if isinstance(u.get("frame"), dict) else {}
    text = (u.get("normalized_text") or u.get("raw_text") or u.get("transcript")
            or u.get("text") or "")
    raw_state = u.get("state")
    state = raw_state if raw_state in VOICE_STATES else \
        VOICE_STATE_LABELS.get(_clip_text(u.get("state_label"), 24))
    if state not in VOICE_STATES:
        # 语音侧自己加的中间态（parsing 之外的）不许被当成 ready 直接下清单
        state = raw_state if raw_state == "parsing" else None
    return {
        "text": _clip_text(text),
        "state": state,
        "route": u.get("route") or u.get("route_label"),
        "tasks": u.get("tasks") if isinstance(u.get("tasks"), list) else [],
        "changes": u.get("changes") if isinstance(u.get("changes"), list) else [],
        "clarification": u.get("clarification"),
        "error": u.get("error"),
        "turn_id": u.get("turn_id"),
        "request_id": u.get("request_id"),
        "session_id": u.get("session_id"),
        "order_version": u.get("order_version"),
        "confirmation_id": u.get("confirmation_id"),
        "frame_id": u.get("frame_id") or frame.get("frame_id"),
        "frame_sha256": u.get("image_sha256") or u.get("frame_sha256") or frame.get("image_sha256"),
    }


def clarification_question(clarification):
    """追问句可能是字符串，也可能是 {"question": ...}。"""
    if isinstance(clarification, str):
        return _clip_text(clarification)
    if isinstance(clarification, dict):
        for key in ("question", "text", "ask", "reason", "message"):
            if clarification.get(key):
                return _clip_text(clarification[key])
    return ""


def pending_from_voice(parsed):
    """语音还没凑齐订单时，先把「说到的数量 / 品类」记下来等视觉。"""
    pending = {"quantity": None, "item_id": None, "text": parsed.get("text") or "",
               "turn_id": parsed.get("turn_id"),
               "frame_id": parsed.get("frame_id"), "frame_sha256": parsed.get("frame_sha256"),
               "session_id": parsed.get("session_id"), "request_id": parsed.get("request_id"),
               "order_version": parsed.get("order_version")}
    for change in parsed.get("changes") or []:
        if not isinstance(change, dict):
            continue
        qty = _as_int(change.get("quantity"))
        if qty:
            pending["quantity"] = qty
        ref = change.get("reference")
        if isinstance(ref, dict):
            iid = item_id_for(ref.get("name") or ref.get("item_id") or ref.get("text"))
            if iid:
                pending["item_id"] = iid
    for task in parsed.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        iid = item_id_for(task.get("item_id") or task.get("display_name"))
        if iid and not pending["item_id"]:
            pending["item_id"] = iid
        qty = _as_int(task.get("quantity"))
        if qty and not pending["quantity"]:
            pending["quantity"] = qty
    if not pending["item_id"]:
        pending["item_id"] = item_id_for(pending["text"])
    return pending


def _as_int(value):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def order_items(tasks, vision=None, slot_map=None, labels=None):
    """understanding.tasks -> 状态机的 items。视觉认出的品名优先当标签。

    认不出品类的任务保留原样：屏上宁可显示「未命名物品」，也不把它塞给水。
    """
    slot_map = slot_map or {}
    labels = labels or {}
    items = []
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        raw = task.get("item_id") or task.get("display_name") or task.get("name")
        if not raw:
            continue
        item_id = item_id_for(raw) or str(raw)
        label = task.get("display_name") or labels.get(item_id) or str(raw)
        source = task.get("source_id")
        if not source and vision:
            source = slot_for(vision.get("card_id"), slot_map)
        operation = task.get("operation")
        row = {"item_id": item_id, "label": label,
               "quantity": _as_int(task.get("quantity")) or 1,
               "stock": task.get("stock") or "unknown"}
        if operation:
            row["operation"] = operation
            row["quantity"] = _as_int(task.get("quantity")) or 0
            if operation == "remove_item":
                row["quantity"] = 0
        if source:
            row["source_id"] = source
        items.append(row)
    if not items and vision and vision.get("status") == "unique":
        items.append(vision_item(vision, slot_map=slot_map, labels=labels))
    return items


def slot_for(card_id, slot_map=None):
    """卡片编号 -> 料位号。CSV 里是字符串，脚本里是整数，两边都认。"""
    if card_id is None:
        return None
    mapping = DEFAULT_SLOT_MAP if slot_map is None else slot_map
    if card_id in mapping:
        return mapping[card_id]
    text = str(card_id)
    if text in mapping:
        return mapping[text]
    try:
        return mapping.get(int(text))
    except (TypeError, ValueError):
        return None


def vision_item(vision, quantity=1, slot_map=None, labels=None):
    """视觉返还的那一款变成清单一行；数量归语音，视觉没给就按 1。"""
    item_id = vision.get("item_id") or item_id_for(vision.get("card_name")) \
        or vision.get("card_name") or "unknown"
    label = vision.get("label") or vision.get("card_name") \
        or (labels or {}).get(item_id) or SCENES_LABELS.get(item_id) or "那一款"
    row = {"item_id": item_id, "label": label, "quantity": quantity or 1,
           "stock": vision.get("stock") or "unknown"}
    source = slot_for(vision.get("card_id"), slot_map)
    if source:
        row["source_id"] = source
    return row


def norm_status(value):
    """视觉状态词归一。认不出的当 error——接口没按约定回话，不能当「没东西」。"""
    text = str(value or "").strip().lower()
    if text in VISION_STATUSES:
        return text
    if text in ("no_point", "none", "no_hand", "not_found"):
        return "unknown"
    if text in ("ok", "found", "identified"):
        return "unique"
    return "error"


def norm_vision(payload, turn_id=None):
    """menu_locator 的判定 / report.csv 的一行 -> 统一形状。

    返回 {"status","card_id","card_name","item_id","label","reason","turn_id","evidence"}
    """
    if not isinstance(payload, dict):
        return {"status": "error", "reason": "视觉返还不是字典：%r" % (payload,)}
    row = dict(payload)
    if isinstance(row.get("result"), dict):
        binding = {k: row[k] for k in ("session_id", "turn_id", "request_id", "order_version",
                                       "frame_id", "image_sha256", "frame_sha256") if k in row}
        row = {**row, **row["result"], **binding}
    if row.get("image_sha256"):
        row["frame_sha256"] = row["image_sha256"]
    for cn, en in CSV_KEYS.items():
        if cn in row and en not in row:
            row[en] = row[cn]
    status = norm_status(row.get("status") or row.get("state"))
    card_id = row.get("target_id")
    if card_id is None:
        card_id = row.get("card_id") or row.get("id")
    card_name = (row.get("target_name") or row.get("name") or row.get("label")
                 or row.get("判定") or "")
    card_name = _clip_text(card_name, 24)
    reason = _clip_text(row.get("reason") or row.get("message") or row.get("说明"))
    if status == "unique" and not card_name and card_id is None:
        # 说「认出来了」却不给是哪一个：等于接口失败，不许猜
        status = "error"
        reason = reason or "视觉说唯一但没给目标"
    evidence = {k: row[k] for k in ("tip_px", "tip_x", "tip_dx", "candidates",
                                    "hand", "occlusion", "file", "evidence", "tip_reliable",
                                    "frame_id", "frame_sha256")
                if k in row}
    previous = row.get("evidence")
    if isinstance(previous, dict):
        evidence = {**previous, **{k: v for k, v in evidence.items() if k != "evidence"}}
    return {
        "status": status,
        "card_id": card_id,
        "card_name": card_name,
        "item_id": item_id_for(card_name) if card_name else None,
        "label": card_name,
        "reason": reason,
        "turn_id": row.get("turn_id") or turn_id,
        **{k: row[k] for k in ("session_id", "request_id", "order_version") if k in row},
        "evidence": evidence,
    }


# ----------------------------------------------------------- 摄像头文件接口

def read_vision_file(path, turn_id=None):
    """读视觉返还的文件：report.csv（批量）或 .json（单张 / 判定结果）。

    CSV 的 24 行会翻成 24 条判定；单张 JSON 通常是 1 条。返回 norm_vision 形状列表。
    """
    if not os.path.isfile(path):
        raise IOError("视觉文件不存在：%s" % path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        out = []
        for row in rows:
            v = norm_vision(row, turn_id=turn_id)
            v["file"] = row.get("文件") or row.get("file")
            out.append(v)
        return out
    if ext == ".json":
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("results"), list):
            data = data["results"]
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            raise ValueError("视觉 JSON 得是对象、数组或含 results 数组的对象")
        return [norm_vision(row, turn_id=turn_id) for row in data if isinstance(row, dict)]
    raise ValueError("视觉文件只支持 .csv / .json，收到 %s" % (ext or "无扩展名"))


def _tail_json(stdout):
    """脚本会先打「校准完成」再打 JSON，所以取最后一个**行首就是 `{`** 的对象。

    只认行首起点，否则 pretty-print 里那些缩进的嵌套对象会被当成结果尾巴。
    """
    text = stdout or ""
    offsets, pos = [], 0
    for line in text.splitlines():
        if line.startswith("{"):
            offsets.append(pos)
        pos += len(line) + 1
    decoder = json.JSONDecoder()
    for offset in reversed(offsets):
        try:
            obj, _ = decoder.raw_decode(text[offset:])
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def run_locator(image, calib=None, mode="fingertip", python=None, timeout=90,
                config=None, debug=None, cwd=None):
    """跑一次视觉脚本，拿回判定字典。

    屏显模块不 import numpy / mediapipe，改用子进程，这样没装依赖的机器上
    这块屏照样起得来；调用失败统一回 error（相机或定位故障），绝不当成「没东西」。
    """
    if not os.path.isfile(LOCATOR):
        return {"status": "error", "reason": "找不到视觉脚本 %s" % LOCATOR}
    cmd = [python or sys.executable, LOCATOR, "--image", image]
    if calib:
        cmd += ["--calib", calib]
    if mode:
        cmd += ["--mode", mode]
    if config:
        cmd += ["--config", config]
    if debug:
        cmd += ["--debug", debug]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout, cwd=cwd or os.path.dirname(LOCATOR))
    except subprocess.TimeoutExpired:
        return {"status": "error", "reason": "视觉判定超时 %ds" % timeout}
    except OSError as exc:
        return {"status": "error", "reason": "视觉脚本启动失败：%s" % exc}
    result = _tail_json(proc.stdout)
    if result is None:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        return {"status": "error",
                "reason": "视觉没吐回 JSON（exit %s）：%s" % (proc.returncode,
                                                        _clip_text(detail[-1] if detail else "", 120))}
    if proc.returncode not in (0, None) and not result.get("status"):
        result["status"] = "error"
        result.setdefault("reason", "视觉脚本退出码 %s" % proc.returncode)
    return result


# ------------------------------------------------------------- 事件翻译

def voice_events(parsed, confirm_open=False, feedback=False):
    """一轮语音理解 -> 事件列表。

    `confirm_open` 是复述窗口：答案四态都收。
    `feedback` 是交货窗口：只收「漏拿 / 错拿」，说「好的」不再算第二次确认。
    """
    text = parsed.get("text") or ""
    mutating = bool(parsed.get("changes")) or (parsed.get("state") == "ready" and bool(parsed.get("tasks")))
    # A transcript without structured parsing must never confirm an attached edit.
    remainder = text.strip()
    for word in sorted(AFFIRM_WORDS, key=len, reverse=True):
        remainder = remainder.replace(word, "")
    pure_affirmation = bool(text) and not remainder.strip(" ，,。.!！?？;；、\t\r\n")
    if (pure_affirmation and not confirm_open and not mutating
            and parsed.get("state") in (None, "idle", "ready")):
        return []
    if text and (confirm_open or feedback) and not mutating:
        kind = answer_kind(text)
        if kind == "confirm":
            if not pure_affirmation:
                return [{"type": "scene", "scene": "clarify", "headline": "请明确补充或修改的物品，我会重新复述"}]
            if not confirm_open:
                return []
            event = {"type": "confirmed", "text": SCENES["executing"]["headline"]}
            event.update({k: parsed[k] for k in ("session_id", "turn_id", "order_version", "confirmation_id")
                          if parsed.get(k) is not None})
            return [event]
        if kind == "miss":
            event = {"type": "miss", "reason": "用户说漏拿了"}
            hit = item_id_for(text)
            if hit:
                event["item_id"] = hit
            return [event]
        if kind == "wrong":
            return [{"type": "mismatch", "reason": text}]
        if kind == "deny":
            if not confirm_open:
                return []
            return [{"type": "mismatch", "reason": "用户说不是这样"}]
        # 答不上来的那句别丢：继续按理解状态走，宁可复述一遍也不静默

    state = parsed.get("state")
    if state == "ready":
        tasks = parsed.get("tasks") or []
        if not tasks:
            for change in parsed.get("changes") or []:
                ref = change.get("reference") or {}
                if ref.get("kind") == "item":
                    tasks.append({"item_id": ref.get("item_id") or ref.get("name"),
                                  "operation": change.get("operation"), "quantity": change.get("quantity")})
        items = order_items(tasks)
        if items:
            event = {"type": "order_updated", "items": items}
            if parsed.get("session_id") is not None:
                event["session_id"] = parsed["session_id"]
            if parsed.get("order_version") is not None:
                event["order_version"] = parsed["order_version"]
            if parsed.get("turn_id") is not None:
                event["turn_id"] = parsed["turn_id"]
            return [event]
        return [{"type": "scene", "scene": "ignored"}]

    scene = VOICE_SCENES.get(state)
    if scene:
        event = {"type": "scene", "scene": scene}
        if scene == "clarify":
            ask = clarification_question(parsed.get("clarification")) or SCENES["clarify"].get("headline")
            if ask:
                event["headline"] = ask
        if scene == "asr_failed":
            event["note"] = parsed.get("error") or SCENES["asr_failed"]["note"]
        if parsed.get("turn_id") is not None:
            event["turn_id"] = parsed["turn_id"]
        return [event]

    if state in (None, "idle", "parsing") and text:
        return [{"type": "scene", "scene": "listening"}]
    return []


def vision_events(vision, quantity=None, pending_item=None, slot_map=None,
                  labels=None, build_order=False):
    """一条归一化视觉判定 -> 事件列表。

    unique 只说明「看清了哪一款」；只有语音侧真的在等视觉（build_order），
    调度层才把它连同数量铺成清单，订单归属仍是语音侧的。
    """
    turn = vision.get("turn_id")
    if vision["status"] != "unique":
        scene = VISION_SCENES[vision["status"]]
        event = {"type": "scene", "scene": scene}
        if vision.get("reason"):
            event["reason"] = vision["reason"]
        candidates = (vision.get("evidence") or {}).get("candidates")
        if vision["status"] == "ambiguous" and candidates:
            event["note"] = "像是 %s，不敢猜" % "、".join(str(c) for c in candidates)[:40]
        if turn is not None:
            event["turn_id"] = turn
        return [event]

    row = vision_item(vision, quantity=quantity or 1, slot_map=slot_map, labels=labels)
    if pending_item and row["item_id"] != pending_item:
        # 嘴上说的是「纪念品」，手指点在饮料卡上——别替用户改需求，回去问
        event = {"type": "scene", "scene": "wrong",
                 "reason": "语音说的是%s，指的却是%s" % (
                     SCENES_LABELS.get(pending_item, pending_item), row["label"])}
        if turn is not None:
            event["turn_id"] = turn
        return [event]

    events = [{"type": "scene", "scene": "pointed",
               "headline": "您指的是「%s」" % row["label"],
               "note": SCENES["pointed"]["note"]}]
    if turn is not None:
        events[0]["turn_id"] = turn
    if build_order:
        events.append({"type": "order_updated", "items": [row], "turn_id": turn})
    return events


# --------------------------------------------------------------- 挂到屏上

class AutoLink:
    """把 feed_voice / feed_vision 的结果直接落到某台 FaceState 上。

    去重键挡住轮询重复；pending 记住「说了数量、还没看清指哪儿」；
    确认窗口只开一个由状态机持有，这里只读它，不另写一套。
    """

    def __init__(self, machine, slot_map=None, labels=None, now_ms=None,
                 max_seen=64, auto_order=True):
        self.machine = machine
        self._lock = threading.RLock()
        self.slot_map = dict(DEFAULT_SLOT_MAP if slot_map is None else slot_map)
        self.labels = dict(labels or {})
        self.auto_order = bool(auto_order)
        self._now = now_ms if callable(now_ms) else (lambda: now_ms or int(time.time() * 1000))
        self._seen = []
        self._max_seen = int(max_seen)
        self.pending = {}
        self.last_voice = None
        self.last_vision = None
        self.last_result = None
        self.journal = []

    # ---------------------------------------------------------------- 入口

    def feed_voice(self, payload):
        """Serialize each translation/update across concurrent HTTP workers."""
        with self._lock:
            return self._feed_voice(payload)

    def _feed_voice(self, payload):
        """喂语音理解（快照、latest、understanding 或一句转写都行）。"""
        parsed = parse_voice(payload)
        key = ("voice", parsed.get("request_id") or parsed.get("turn_id"),
               parsed.get("session_id"), parsed.get("confirmation_id"),
               parsed.get("state"), parsed.get("order_version"), parsed.get("text"))
        confirm_open, feedback = self._windows()
        events = voice_events(parsed, confirm_open=confirm_open, feedback=feedback)
        for event in events:
            if parsed.get("session_id") is not None:
                event["session_id"] = parsed["session_id"]
            if event.get("type") == "order_updated":
                self._merge_sources(event.get("items"), parsed)
        result = self._commit("voice", key, events, note=parsed.get("text"),
                              on_ready=lambda: self._voice_pending(parsed))
        if all(row["ok"] for row in result["applied"]):
            self.last_voice = parsed
        return result

    def _conflicting_item(self, vision):
        """屏上 / 语音已定的品类，和视觉这一指的品类对不上时，返回已定的那个。

        只在两边都能归到协议品类时才比：认不出的（如品牌英文 id）不当冲突，
        否则「coke」和「雪碧」会被判成两回事，把好端端的指认退回追问。
        """
        want = vision.get("item_id")
        if not want:
            return None
        known = []
        if self.pending.get("item_id"):
            known.append(self.pending["item_id"])
        snap = self.machine.snapshot() if hasattr(self.machine, "snapshot") else {}
        for row in snap.get("items") or []:
            hit = item_id_for(row.get("label")) or item_id_for(row.get("item_id"))
            if hit:
                known.append(hit)
        if not known:
            return None
        return None if want in known else known[0]

    def feed_vision(self, payload, turn_id=None):
        with self._lock:
            return self._feed_vision(payload, turn_id=turn_id)

    def _feed_vision(self, payload, turn_id=None):
        """喂一条视觉返还（menu_locator 的判定字典或 report.csv 的一行）。"""
        vision = norm_vision(payload, turn_id=turn_id)
        evidence = vision.get("evidence") or {}
        if vision.get("session_id") is not None and vision["session_id"] != self.machine.snapshot().get("session_id"):
            return {"kind": "vision", "skipped": "wrong_session", "events": [], "applied": []}
        turn = self.pending.get("turn_id") or (self.last_voice or {}).get("turn_id")
        if ((vision.get("turn_id") is not None and turn is not None and vision["turn_id"] != turn)
                or any(vision.get(k) is not None and self.pending.get(k) is not None
                       and vision[k] != self.pending[k] for k in ("session_id", "request_id", "order_version"))):
            return {"kind": "vision", "skipped": "stale_vision", "events": [], "applied": []}
        matching_turn = turn is not None and turn == vision.get("turn_id")
        reliable = evidence.get("tip_reliable") is True
        framed = bool(evidence.get("frame_id") or evidence.get("frame_sha256"))
        matching_frame = all(not self.pending.get(k) or self.pending[k] == evidence.get(k)
                             for k in ("frame_id", "frame_sha256"))
        valid = reliable and framed and matching_frame
        if self.pending.get("awaiting") and vision["status"] == "unique" and (not matching_turn or not valid):
            return {"kind": "vision", "skipped": "unbound_or_unreliable_vision", "events": [], "applied": []}
        vision["trusted"] = valid
        vision["received_ms"] = self._now()
        self.last_vision = vision
        key = ("vision", vision.get("turn_id"), vision["status"], vision.get("card_id"), evidence.get("frame_id"), evidence.get("frame_sha256"))
        pending_qty = self.pending.get("quantity")
        build = (self.auto_order and vision["status"] == "unique"
                 and self.pending.get("awaiting") and (pending_qty or self.pending.get("item_id")))
        events = vision_events(vision,
                               quantity=pending_qty,
                               pending_item=self.pending.get("item_id")
                               or self._conflicting_item(vision),
                               slot_map=self.slot_map,
                               labels=self.labels,
                               build_order=build)
        return self._commit("vision", key, events, note=vision.get("card_name"))

    def feed_vision_file(self, path, turn_id=None, limit=None):
        """读摄像头/视觉模块落下的文件（report.csv 或单张 JSON）并逐条喂进来。"""
        rows = read_vision_file(path, turn_id=turn_id)
        if limit:
            rows = rows[-int(limit):]
        out = [self.feed_vision(row, turn_id=row.get("turn_id") or turn_id) for row in rows]
        return {"count": len(out), "results": out}

    def feed_camera(self, image, calib=None, mode="fingertip", turn_id=None, **kwargs):
        """现跑一次视觉脚本再喂进来（真机上就是「取一帧 → 判一次」）。"""
        return self.feed_vision(run_locator(image, calib=calib, mode=mode, **kwargs),
                                turn_id=turn_id)

    def reset(self):
        with self._lock:
            return self._reset()

    def _reset(self):
        self.pending = {}
        self.last_voice = None
        self.last_vision = None
        self.last_result = None
        self._seen = []
        return self.machine.apply({"type": "reset"})

    # ---------------------------------------------------------------- 内部

    def _windows(self):
        """读屏幕现在开着哪个听话窗口：复述确认 / 交货与纠错反馈。

        error 也算开着：这一态的定义就是「等用户把需求补全或改正」。
        """
        snap = self.machine.snapshot() if hasattr(self.machine, "snapshot") else {}
        return bool(snap.get("confirm_open")), snap.get("state") in ("executing", "error")

    def _merge_sources(self, items, parsed=None):
        """语音给清单、视觉给料位：只有调度层同时拿着两边，所以由它补 source_id。

        品类对不上就不补——宁可让执行侧报「不知道拿哪个料位」，也不把饮料的
        料位塞给一本宣传册。
        """
        parsed = parsed or {}
        turn_id = parsed.get("turn_id")
        vision = self.last_vision or {}
        evidence = vision.get("evidence") or {}
        if any(parsed.get(k) and parsed[k] != evidence.get(k) for k in ("frame_id", "frame_sha256")):
            return
        if (vision.get("status") != "unique" or not items or not vision.get("trusted")
                or turn_id is None or turn_id != vision.get("turn_id")
                or self._now() - vision.get("received_ms", 0) > 5000):
            return
        slot = slot_for(vision.get("card_id"), self.slot_map)
        if not slot:
            return
        for row in items:
            if row.get("source_id"):
                continue
            same = (row.get("item_id") == vision.get("item_id")
                    or (vision.get("card_name") and vision.get("card_name") == row.get("label")))
            if same:
                row["source_id"] = slot

    def _voice_pending(self, parsed):
        if parsed.get("state") == "waiting_vision":
            data = pending_from_voice(parsed)
            data["awaiting"] = True
            self.pending = data
        elif parsed.get("state") == "ready":
            self.pending = {}
        elif parsed.get("state") in ("cancelled", "ignored", "failed"):
            self.pending = {}

    def _key_seen(self, key):
        return key in self._seen

    def _remember(self, key):
        self._seen.append(key)
        if len(self._seen) > self._max_seen:
            del self._seen[0]

    def _commit(self, kind, key, events, note=None, on_ready=None):
        """一批事件按序下发；重复的翻译结果不再上屏。"""
        snap = self.machine.snapshot()
        result = {"kind": kind, "skipped": None, "events": [], "applied": [],
                  "scene": snap.get("scene"), "state": snap.get("state"),
                  "note": note, "ts_ms": self._now()}

        def done(out):
            self.last_result = out
            self.journal.append(out)
            del self.journal[:-40]
            return out

        if not events:
            result["skipped"] = "no_change"
            return done(result)
        if self._key_seen(key):
            result["skipped"] = "duplicate"
            return done(result)
        self._remember(key)
        for event in events:
            if not isinstance(event, dict) or not event.get("type"):
                continue
            if event["type"] == "order_updated" and not event.get("items"):
                continue
            out = self.machine.apply(event)
            result["events"].append(event)
            result["applied"].append({"type": event["type"], "ok": bool(out.get("ok")),
                                      "reason": out.get("reason")})
            if event["type"] == "order_updated" and out.get("ok"):
                self.pending = {}
        snap = self.machine.snapshot()
        result["state"] = snap.get("state")
        result["scene"] = snap.get("scene")
        result["confirm_open"] = snap.get("confirm_open")
        if on_ready and all(a["ok"] for a in result["applied"]):
            on_ready()
        return done(result)


def describe(result):
    """把一次翻译结果写成一行日志，给 ctl / 总控台用。"""
    if result.get("skipped"):
        return "%s：%s" % (result["kind"], result["skipped"])
    kinds = ",".join(a["type"] + ("" if a["ok"] else "(拒) ") for a in result["applied"])
    return "%s -> %s [%s] %s" % (result["kind"], result.get("scene"),
                                 kinds, result.get("note") or "")
