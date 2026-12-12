"""屏显状态机：访客从出现到离开的界面流转。

状态（用户约定）：

    idle      常住平静，无文字
    guest     识别到客人
    confirm   显示已理解的物品清单，等用户确认
    executing 用户已确认，开始执行
    error     漏拿 / 理解错误，等用户补全需求后再走确认

**表情与状态解耦。** 下面这张表只是默认 policy 的建议值，不是硬绑定：
agent 用 `set_expression` 接管后，状态流转不再改动表情，直到 `auto_expression`
把推导权交还回来。

    idle -_- / guest (*^ω^*) / confirm (*^ω^*) / executing (≧∇≦) / error O_o

事件用普通字典表示，方便语言 / 视觉 / 执行模块直接调用，
也方便 HTTP 侧原样 POST。协议标识沿用
《语言与视觉模块联动说明》§4.2：session_id / turn_id / order_version /
confirmation_id / source_id / item_id。
"""

import json
import threading
import time

from .scenes import SCENES

STATE_ORDER_SCENES = tuple(SCENES)

EXPRESSIONS = {
    "idle": "-_-",
    "guest": "(*^ω^*)",
    "confirm": "(*^ω^*)",
    "executing": "(≧∇≦)",
    "error": "O_o",
}

# 料位库存只用字形表达，不引入色块（屏上除表情和文字外必须是黑的）
STOCK_SYMBOLS = {"ok": "●", "low": "◐", "empty": "○", "unknown": "·"}
STOCK_WORDS = {"ok": "有货", "low": "偏少", "empty": "已空", "unknown": "未确认"}

DEFAULT_LABELS = {
    "paper": "宣传资料",
    "souvenir": "纪念品",
    "water": "瓶装水",
    "coke": "可乐", "sprite": "雪碧", "fanta": "芬达",
}

STATE_ORDER = ("idle", "guest", "confirm", "executing", "error")

# 表情与状态解耦后的两种归属：
#   policy —— 表情由 policy(state) 推导（默认沿用 EXPRESSIONS 表）
#   manual —— 表情只由外部（agent）显式设置，状态流转不再改动它
EXPRESSION_MODES = ("policy", "manual")
MAX_EXPRESSION_LEN = 16

# 文字与表情同构：policy 由状态推导，manual 由总控台 / agent 直写。
TEXT_MODES = ("policy", "manual")
MAX_HEADLINE_LEN = 64
MAX_NOTE_LEN = 96

# 屏面通道：face = 表情 + 文字 + 清单，text = 大字，image = 整屏图。
DISPLAY_MODES = ("face", "text", "image")
DISPLAY_FIELDS = ("display_mode", "power", "brightness", "accent")
BRIGHTNESS_MIN = 10
BRIGHTNESS_MAX = 100
# 配色只给文字与表情着色，底色始终是黑的。
ACCENTS = ("plain", "mint", "amber", "ice")
DEFAULT_ACCENT = "plain"
DEFAULT_BRIGHTNESS = 88

# 图像走独立通道：字节不进快照，避免每帧 SSE 都拖着几 MB。
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}

EVENT_TYPES = (
    "visitor_detected",
    "order_updated",
    "confirmed",
    "presented",
    "mismatch",
    "miss",
    "done",
    "reset",
    "scene",
    "set_expression",
    "auto_expression",
    "set_text",
    "auto_text",
    "set_display",
)


class OrderLine:
    """清单一行：某品类 × 数量 @ 某料位，带库存状态。"""

    __slots__ = ("item_id", "label", "quantity", "source_id", "stock")

    def __init__(self, item_id, label=None, quantity=1, source_id=None, stock="unknown"):
        self.item_id = item_id
        self.label = label or DEFAULT_LABELS.get(item_id) or item_id or "未命名物品"
        self.quantity = int(quantity)
        self.source_id = source_id
        self.stock = stock if stock in STOCK_SYMBOLS else "unknown"

    def to_dict(self):
        return {
            "item_id": self.item_id,
            "label": self.label,
            "quantity": self.quantity,
            "source_id": self.source_id,
            "stock": self.stock,
            "stock_symbol": STOCK_SYMBOLS[self.stock],
            "stock_word": STOCK_WORDS[self.stock],
        }

    @classmethod
    def from_any(cls, raw):
        if isinstance(raw, OrderLine):
            return raw
        if isinstance(raw, str):
            # 简写："water=2@S2" / "water" / "2@S2"
            name, _, rest = raw.partition("=")
            qty, _, source = rest.partition("@")
            return cls(item_id=name.strip(), quantity=_to_int(qty, 1),
                       source_id=_none_if_empty(source))
        if isinstance(raw, dict):
            return cls(
                item_id=raw.get("item_id"),
                label=raw.get("label"),
                quantity=_to_int(raw.get("quantity"), 1),
                source_id=raw.get("source_id"),
                stock=raw.get("stock", "unknown"),
            )
        raise ValueError("无法解析清单项：%r" % (raw,))


def _to_int(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _none_if_empty(value):
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _clean_expression(value):
    """表情就是一段字，但长度要受屏宽约束，否则会把版式撑破。

    只接受字符串：`expression: 0` 这类多半是调用方写错了，
    不该被当成字面表情 "0" 显示出去。
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:MAX_EXPRESSION_LEN]


def _clip(value, limit):
    """文字按屏宽截断。非字符串也接（`text: 123` 上屏成 "123" 是可接受的）。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.strip()[:limit]


class FaceState:
    """可变状态机 + 订阅者广播。

    **状态与表情是两个独立轴**：状态机决定「屏上显示哪一屏内容与文字」，
    表情归属由 `expression_mode` 决定 ——

    - `policy`（默认）：表情 = `policy(state)`，未注入 policy 时用 `EXPRESSIONS` 表，
      于是保持「idle -_- / guest (*^ω^*) / executing (≧∇≦) / error O_o」的旧行为。
    - `manual`：表情只随 `set_expression` 变化，状态怎么流转都不碰它。
      agent 接管后走这条。

    文字（`text_mode`）与屏面（`display_mode` / `power` / `brightness` / `accent`）
    同样是独立轴，总控台可以只接管其中一条，见 `_say` 与 `_on_set_display`。

    用法（进程内，符合联动说明 §10 阶段 A「同一 Python 进程传普通字典」）::

        st = FaceState()
        st.apply({"type": "visitor_detected"})
        st.apply({"type": "order_updated",
                  "items": [{"item_id": "water", "quantity": 2,
                             "source_id": "S2", "stock": "ok"}]})
        st.apply({"type": "confirmed"})

        # agent 接管表情
        st.apply({"type": "set_expression", "expression": "(＾ω＾)"})
        # 交还给状态机推导
        st.apply({"type": "auto_expression"})

    外部模块则通过 server.py 的 HTTP 接口推同样的字典。
    """

    def __init__(self, now_ms=None, session_id="s_demo", labels=None,
                 policy=None, expression=None, expression_mode="policy",
                 text_mode="policy", require_presentation=True, confirmation_ttl_ms=30000):
        self._lock = threading.RLock()
        self._subs = []
        self._clock = now_ms if callable(now_ms) else (lambda: now_ms or int(time.time() * 1000))
        self._labels = dict(DEFAULT_LABELS)
        if labels:
            self._labels.update(labels)
        if policy is not None and not callable(policy):
            raise ValueError("policy 必须是 callable(state) -> str")
        self._policy = policy

        if expression_mode not in EXPRESSION_MODES:
            raise ValueError("expression_mode 只能是 %s" % "/".join(EXPRESSION_MODES))
        self.state = "idle"
        self.expression_mode = expression_mode
        if text_mode not in TEXT_MODES:
            raise ValueError("text_mode 只能是 %s" % "/".join(TEXT_MODES))
        self.text_mode = text_mode
        self._expression = _clean_expression(expression) if expression else EXPRESSIONS["idle"]
        self._policy_text = ("", "")
        self.session_id = session_id
        self.turn_id = None
        self.order_version = 0
        self.confirmation_id = None
        # 确认窗口一次只开一个：复述上屏才开，答过一次（肯定或否定）就关
        self.confirm_open = False
        self.require_presentation = bool(require_presentation)
        self.confirmation_ttl_ms = max(1, int(confirmation_ttl_ms))
        self.confirmation_expires_ms = None
        self.scene = None
        self.lines = []
        self.headline = ""
        self.note = ""
        self.reason = None
        # 联动说明 §9：屏幕演示必须标注尚未执行机器人指向
        self.pointing_executed = False
        self.last_event = None
        self.last_reject = None
        self.updated_ms = self._clock()

        # 屏面通道（与状态机正交，由总控台直接控制）
        self.display_mode = "face"
        self.power = True
        self.brightness = DEFAULT_BRIGHTNESS
        self.accent = DEFAULT_ACCENT
        self.image = None
        self.image_mime = None
        self.image_version = 0
        # 窗口位置自检结果（face.py 每分钟写一次）。纯遥测，不参与渲染，
        # 所以只存不推——否则每秒一次的 SSE 会让 800×800 屏白白重绘。
        self.placement = None
        self._placement_probe = None

    # --------------------------------------------------------- 位置自检遥测

    def set_placement_probe(self, probe):
        """注入「立即自检」的回调（face.py 用它把检查丢进 GTK 主循环）。"""
        self._placement_probe = probe if callable(probe) else None

    def placement_probe(self):
        return self._placement_probe

    def set_placement(self, info):
        """记录一轮位置自检。非字典一律丢掉，免得把 None 之类写进快照。"""
        if not isinstance(info, dict):
            return False
        with self._lock:
            self.placement = dict(info)
            self.placement.setdefault("checked_ms", self._clock())
        return True

    # ------------------------------------------------------------------ 订阅

    def subscribe(self):
        """返回 (queue, unsubscribe)；queue.get() 取快照字典。"""
        import queue

        q = queue.Queue(maxsize=64)
        with self._lock:
            self._subs.append(q)
            snap = self.snapshot()
        q.put(snap)

        def unsub():
            with self._lock:
                if q in self._subs:
                    self._subs.remove(q)

        return q, unsub

    def _broadcast(self):
        snap = self.snapshot()
        for q in list(self._subs):
            try:
                q.put_nowait(snap)
            except Exception:
                pass

    # ------------------------------------------------------------------ 快照

    def _derived_expression(self):
        if self._policy is not None:
            face = _clean_expression(self._policy(self.state))
            if face:
                return face
        # 情境比状态细：同样是 error，漏拿与相机故障想摆的脸不一样
        scene = SCENES.get(self.scene or "")
        if scene and scene["face"]:
            return scene["face"]
        return EXPRESSIONS.get(self.state, "-_-")

    def expression(self):
        """当前表情。manual 模式下只看 agent 写进来的值。"""
        if self.expression_mode == "manual":
            return self._expression
        return self._derived_expression()

    # ------------------------------------------------------------ 文字通道
    #
    # 与表情同构：policy 时由状态流转写屏，manual 时只留草稿不上屏，
    # 交还给 policy 的那一刻草稿才落屏，两条通道互不干扰。

    def _say(self, headline, note=""):
        """记下这一屏该说的话。文字被接管时只留草稿。"""
        self._policy_text = (_clip(headline, MAX_HEADLINE_LEN),
                             _clip(note, MAX_NOTE_LEN))
        if self.text_mode == "policy":
            self.headline, self.note = self._policy_text

    def _apply_text(self):
        if self.text_mode == "policy":
            self.headline, self.note = self._policy_text

    # ------------------------------------------------------------ 屏面通道

    def _display_from(self, payload, has_image=None):
        """挑出并校验 payload 里显式给出的屏面字段，返回 (changes, error)。

        `has_image` 让调用方能预先声明「图马上就有了」，用于上传与切模式同批到达。
        """
        if has_image is None:
            has_image = self.image is not None
        changes = {}
        mode = payload.get("display_mode")
        if mode is not None:
            if mode not in DISPLAY_MODES:
                return None, "display_mode 只能是 %s" % "/".join(DISPLAY_MODES)
            if mode == "image" and not has_image:
                return None, "屏上还没有图片，先 POST /api/image"
            changes["display_mode"] = mode
        if payload.get("power") is not None:
            changes["power"] = bool(payload["power"])
        if payload.get("brightness") is not None:
            try:
                value = int(payload["brightness"])
            except (TypeError, ValueError):
                return None, "brightness 必须是整数"
            if not BRIGHTNESS_MIN <= value <= BRIGHTNESS_MAX:
                return None, "brightness 需在 %d~%d 之间" % (BRIGHTNESS_MIN, BRIGHTNESS_MAX)
            changes["brightness"] = value
        accent = payload.get("accent")
        if accent is not None:
            if accent not in ACCENTS:
                return None, "accent 只能是 %s" % "/".join(ACCENTS)
            changes["accent"] = accent
        return changes, None

    def snapshot(self):
        with self._lock:
            return {
                "schema_version": "1.0",
                "state": self.state,
                "expression": self.expression(),
                "expression_mode": self.expression_mode,
                "expression_auto": self._derived_expression(),
                "headline": self.headline,
                "note": self.note,
                "reason": self.reason,
                "items": [OrderLine.from_any(l).to_dict() for l in self.lines],
                "session_id": self.session_id,
                "turn_id": self.turn_id,
                "order_version": self.order_version,
                "confirmation_id": self.confirmation_id,
                "confirm_open": self.confirm_open,
                "presentation_pending": self.state == "confirm" and self.confirmation_expires_ms is None,
                "confirmation_expires_ms": self.confirmation_expires_ms,
                "scope": "display_only",
                "execution_authorized": False,
                "scene": self.scene,
                "pointing_executed": self.pointing_executed,
                "display_mode": self.display_mode,
                "power": self.power,
                "brightness": self.brightness,
                "accent": self.accent,
                "text_mode": self.text_mode,
                "headline_auto": self._policy_text[0],
                "note_auto": self._policy_text[1],
                "has_image": self.image is not None,
                "image_version": self.image_version,
                "image_mime": self.image_mime,
                "last_event": self.last_event,
                "last_reject": self.last_reject,
                "placement": self.placement,
                "ts_ms": self.updated_ms,
            }

    # ------------------------------------------------------------- 事件入口

    def apply(self, event):
        """喂一个事件字典，返回 {"ok": bool, "state": ..., "reason": ...}。

        非法或过期的事件**不改变界面**，只记在 last_reject 里，
        这样迟到的模型结果不会覆盖更新过的需求（联动说明 §6.6）。
        """
        if isinstance(event, str):
            event = {"type": event}
        if not isinstance(event, dict):
            return self._reject(event, "事件必须是字典")
        etype = event.get("type")
        if etype not in EVENT_TYPES:
            return self._reject(event, "未知事件类型 %r" % (etype,))

        with self._lock:
            stale = self._stale(event)
            if stale:
                return self._reject(event, stale)

            before = self.state
            reject = getattr(self, "_on_" + etype)(event)
            if reject is None and self.state != before:
                # 状态一变就是新的一屏交互，海报 / 大字模式让位给表情与清单
                self.display_mode = "face"
            if reject:
                self.last_reject = {
                    "reason": reject,
                    "event": json.dumps({"type": etype}, ensure_ascii=False),
                    "ts_ms": self._clock(),
                }
                result = {"ok": False, "state": self.state, "reason": reject, "changed": False}
            else:
                self.last_event = {"type": etype, "from": before, "to": self.state}
                self.last_reject = None
                result = {"ok": True, "state": self.state, "changed": before != self.state}
            self.updated_ms = self._clock()
            if not reject:
                self._turn_from(event)
        self._broadcast()
        return result

    def replace(self, payload):
        """直接覆盖显示内容（绕过状态机，供调试与外部自有状态接入）。

        返回 (ok, error)。state 字段必须是已知状态，否则拒绝且不改动画面。
        """
        if not isinstance(payload, dict):
            return False, "payload 必须是字典"
        state = payload.get("state", self.state)
        if state not in EXPRESSIONS:
            return False, "未知状态 %r，可用：%s" % (state, "/".join(STATE_ORDER))
        mode = payload.get("expression_mode", self.expression_mode)
        if mode not in EXPRESSION_MODES:
            return False, "expression_mode 只能是 %s" % "/".join(EXPRESSION_MODES)
        face = _clean_expression(payload.get("expression"))
        # 显式给了表情又没声明归属，就当作 agent 接管
        if face and "expression_mode" not in payload:
            mode = "manual"
        text_mode = payload.get("text_mode", self.text_mode)
        if text_mode not in TEXT_MODES:
            return False, "text_mode 只能是 %s" % "/".join(TEXT_MODES)
        headline = payload.get("headline")
        if headline is None:
            headline = payload.get("text")
        note = payload.get("note")
        # 同理：写了非空文字又没声明归属，就当作接管。`headline: ""` 是「清空」，
        # 不该把文字通道抢过来——否则一次调试覆盖就把状态机的台词全冻住了。
        if (headline or note) and "text_mode" not in payload:
            text_mode = "manual"
        changes, error = self._display_from(payload, has_image=self.image is not None)
        if error:
            return False, error
        scene = payload.get("scene")
        if scene is not None and scene not in SCENES:
            return False, "未知情境 %r，可用：%s" % (scene, "/".join(STATE_ORDER_SCENES))
        with self._lock:
            self.state = state
            # 显式覆盖就是重新铺一屏：没点名的情境与确认窗口不该从上一轮渗漏过来
            self.scene = scene
            self.confirm_open = bool(payload.get(
                "confirm_open", state == "confirm" and bool(payload.get("items"))))
            self.expression_mode = mode
            self.text_mode = text_mode
            if face:
                self._expression = face
            else:
                self._expression = self._derived_expression()
            for key, value in changes.items():
                setattr(self, key, value)
            if headline is not None or note is not None:
                self._policy_text = (
                    _clip(headline if headline is not None else self.headline,
                          MAX_HEADLINE_LEN),
                    _clip(note if note is not None else self.note, MAX_NOTE_LEN))
            self._apply_text()
            self.reason = payload.get("reason")
            self.lines = [OrderLine.from_any(r) for r in (payload.get("items") or [])]
            for key in ("session_id", "turn_id", "confirmation_id"):
                if payload.get(key) is not None:
                    setattr(self, key, payload[key])
            if payload.get("order_version") is not None:
                self.order_version = int(payload["order_version"])
            if payload.get("pointing_executed") is not None:
                self.pointing_executed = bool(payload["pointing_executed"])
            self.updated_ms = self._clock()
            result = self.snapshot()
        self._broadcast()
        return True, None

    def _turn_from(self, event):
        if event.get("turn_id") is not None:
            self.turn_id = event["turn_id"]
        if event.get("pointing_executed") is not None:
            self.pointing_executed = bool(event["pointing_executed"])

    def _stale(self, event):
        if event.get("session_id") is not None and event["session_id"] != self.session_id:
            return "session_id 与当前会话不符"
        if event.get("type") in ("confirmed", "presented", "done"):
            if event.get("confirmation_id") is not None and event["confirmation_id"] != self.confirmation_id:
                return "confirmation_id 与当前清单不符"
            if event.get("order_version") is not None and event["order_version"] != self.order_version:
                return "order_version 与当前清单不符"
        ver = event.get("order_version")
        if ver is None:
            return None
        if type(ver) is not int or ver < 0:
            return "order_version 必须是非负整数"
        if ver < self.order_version:
            return "过期的订单版本 %d（当前 %d）" % (ver, self.order_version)
        return None

    def _reject(self, event, reason):
        with self._lock:
            self.last_reject = {
                "reason": reason,
                "event": event if isinstance(event, (dict, str)) else repr(event),
                "ts_ms": self._clock(),
            }
            snap = self.snapshot()
        self._broadcast()
        return {"ok": False, "state": snap["state"], "reason": reason}

    def _bump_version(self, event):
        ver = event.get("order_version")
        self.order_version = max(self.order_version + 1, int(ver) if ver is not None else 0)

    # ------------------------------------------------------------ 各事件

    def _on_visitor_detected(self, event):
        self.state = "guest"
        self.reason = None
        self.scene = "guest"
        self._say(event.get("text") or SCENES["guest"]["headline"], event.get("note") or "")

    def _on_order_updated(self, event):
        raw_items = event.get("items") or []
        # Explicit operations are deltas; plain items remain the external full-order API.
        delta = any(isinstance(r, dict) and r.get("operation") for r in raw_items)
        rows = {line.item_id: line.to_dict() for line in self.lines} if delta else {}
        for raw in raw_items:
            row = OrderLine.from_any(raw).to_dict()
            op = raw.get("operation", "set_quantity") if isinstance(raw, dict) else "set_quantity"
            if not row["item_id"] or op not in ("set_quantity", "add_quantity", "remove_item"):
                return "无效的清单操作"
            if op == "remove_item":
                rows.pop(row["item_id"], None)
                continue
            if row["quantity"] <= 0:
                return "清单数量必须大于零"
            if op == "add_quantity" and row["item_id"] in rows:
                row["quantity"] += rows[row["item_id"]]["quantity"]
                row["source_id"] = row["source_id"] or rows[row["item_id"]].get("source_id")
            rows[row["item_id"]] = row
        lines = [OrderLine.from_any(r) for r in rows.values()]
        self._bump_version(event)
        self.confirmation_id = None
        self.confirmation_expires_ms = None
        if not lines:
            # 没有清单就没有可确认的东西，回落到询问状态
            self.state = "guest"
            self.scene = "unclear"
            self.confirm_open = False
            self._say(event.get("text") or SCENES["unclear"]["headline"],
                      event.get("note") or "")
            self.lines = []
            return
        self.lines = lines
        self.state = "confirm"
        self.scene = "confirm"
        self.reason = None
        self.confirmation_id = event.get("confirmation_id") or ("c_v%d" % self.order_version)
        # 窗口只开这一个：答过一次就关，改口重下清单会换一个新编号
        self.confirm_open = not self.require_presentation
        if self.confirm_open:
            self.confirmation_expires_ms = self._clock() + self.confirmation_ttl_ms
        self._say(event.get("text") or _default_recite(lines),
                  event.get("note") or _stock_note(lines))

    def _on_presented(self, event):
        if self.state != "confirm" or not self.lines:
            return "当前没有待展示的清单"
        if not all(event.get(k) is not None for k in ("session_id", "order_version", "confirmation_id")):
            return "展示回执缺少清单绑定"
        if self.confirmation_expires_ms is not None and self._clock() >= self.confirmation_expires_ms:
            return "确认窗口已过期，请重新展示新清单"
        if not self.confirm_open:
            self.confirm_open = True
            self.confirmation_expires_ms = self._clock() + self.confirmation_ttl_ms

    def _on_confirmed(self, event):
        if self.confirmation_expires_ms is not None and self._clock() >= self.confirmation_expires_ms:
            self.confirm_open = False
            return "确认窗口已过期"
        if not self.confirm_open:
            # §11「无确认窗口时点头或说好」→ 不确认订单；答过一次的也不重算
            return "当前没有待确认的清单"
        if not all(event.get(k) is not None for k in ("session_id", "order_version", "confirmation_id")):
            return "确认事件缺少清单绑定"
        self.confirm_open = False
        self.state = "executing"
        self.scene = "executing"
        self._say(event.get("text") or SCENES["executing"]["headline"], event.get("note") or "")
        self.reason = None

    def _on_mismatch(self, event):
        self.state = "error"
        self.scene = "wrong"
        self.reason = event.get("reason") or "理解可能有偏差"
        # 用户说拿错了：先承认自己可能没听清，再请对方重说
        self._say(event.get("text") or SCENES["wrong"]["headline"],
                  event.get("note") or "请补充或改正，我再确认一次")
        self.confirm_open = False

    def _on_miss(self, event):
        self.state = "error"
        self.scene = "miss"
        missed = event.get("item_id")
        label = self._labels.get(missed, missed) if missed else None
        self.reason = event.get("reason") or ("漏拿 %s" % label if label else "有物品漏拿")
        self._say(event.get("text") or SCENES["miss"]["headline"],
                  event.get("note") or ("您还有%s没拿" % label if label else "还有物品没拿"))
        self.confirm_open = False

    def _on_done(self, event):
        if event.get("safe_for_pickup") is not True or event.get("placement_verified") is not True:
            return "交付未核验：需要 safe_for_pickup=true 与 placement_verified=true"
        self._clear_order(event)

    def _clear_order(self, event):
        self.state = "idle"
        self.scene = "done" if event.get("text") else "idle"
        self.lines = []
        self.reason = None
        self.confirmation_id = None
        self.confirm_open = False
        self.confirmation_expires_ms = None
        self._say(event.get("text") or "", "")

    def _on_reset(self, event):
        self._clear_order(event)
        self.scene = "idle"
        # 一轮会话结束，表情与文字的归属都交还给 policy，避免上一轮的写法渗漏
        self.expression_mode = "policy"
        self._expression = self._derived_expression()
        self.text_mode = "policy"
        self._say("", "")

    def _on_scene(self, event):
        """按情境名整屏切换：状态 + 表情 + 文字一次给全。

        接管轴仍然优先：表情被 agent 接管时只改状态与文字草稿，
        文字被接管时只更新草稿，屏上那行不动。
        """
        name = event.get("scene") or event.get("name")
        entry = SCENES.get(name) if isinstance(name, str) else None
        if entry is None:
            return "未知情境 %r，可用：%s" % (name, "/".join(STATE_ORDER_SCENES))
        state = event.get("state") or entry["state"]
        if state not in EXPRESSIONS:
            return "未知状态 %r" % (state,)
        self.scene = name
        self.state = state
        if state == "error":
            self.reason = event.get("reason") or entry.get("why")
        elif state != "confirm":
            self.reason = None
        if state != "confirm":
            self.confirm_open = False
        headline = event.get("headline")
        if headline is None:
            headline = event.get("text")
        note = event.get("note")
        self._say(headline if headline is not None else entry["headline"],
                  note if note is not None else entry["note"])

    def _on_set_expression(self, event):
        """agent 接管表情。之后状态怎么流转都不再改动它。"""
        face = _clean_expression(event.get("expression"))
        if not face:
            return "set_expression 需要非空 expression"
        self.expression_mode = "manual"
        self._expression = face

    def _on_auto_expression(self, event):
        """把表情交还给 policy 推导。"""
        self.expression_mode = "policy"
        self._expression = self._derived_expression()

    def _on_set_text(self, event):
        """接管文字。`text` 是 headline 的别名，跟 HTTP 侧保持一致。"""
        headline = event.get("headline")
        if headline is None:
            headline = event.get("text")
        note = event.get("note")
        if headline is None and note is None:
            return "set_text 需要 headline / note"
        self.text_mode = "manual"
        self.headline = _clip(headline, MAX_HEADLINE_LEN)
        self.note = _clip(note, MAX_NOTE_LEN)

    def _on_auto_text(self, event):
        """把文字交还给状态推导，接管期间的草稿被屏上内容取代。"""
        self.text_mode = "policy"
        self._apply_text()

    def _on_set_display(self, event):
        """屏面通道：整屏模式、电源、亮度、配色。不进状态机，也不影响事件次序。"""
        changes, error = self._display_from(event)
        if error:
            return error
        if not changes:
            return "set_display 需要 %s 之一" % "/".join(DISPLAY_FIELDS)
        for key, value in changes.items():
            setattr(self, key, value)
        if changes.get("power") is False:
            # 关屏时把整屏图让出来，避免恢复供电后先闪一张旧海报
            self.display_mode = "face"

    # ------------------------------------------------------------ 图像通道

    def set_image(self, data, mime):
        """收下整屏图字节。字节只留一份，且从不进快照 / SSE。"""
        if not isinstance(data, (bytes, bytearray)):
            return False, "图片必须是二进制字节"
        if not data:
            return False, "图片为空"
        if len(data) > MAX_IMAGE_BYTES:
            return False, "图片超过 %dMB" % (MAX_IMAGE_BYTES // (1024 * 1024))
        base = (mime or "").split(";")[0].strip().lower()
        if base not in IMAGE_TYPES:
            return False, "不支持的图片类型 %s，可用：%s" % (
                base or "未知", "/".join(sorted(IMAGE_TYPES)))
        with self._lock:
            self.image = bytes(data)
            self.image_mime = base
            self.image_version += 1
        self._broadcast()
        return True, None

    def clear_image(self):
        with self._lock:
            if self.image is None:
                return False, "屏上本来就没有图片"
            self.image = None
            self.image_mime = None
            self.image_version += 1
            if self.display_mode == "image":
                self.display_mode = "face"
        self._broadcast()
        return True, None

    def get_image(self):
        """(bytes, mime) —— 供 GET /api/image 用；无图返回 (None, None)。"""
        with self._lock:
            return self.image, self.image_mime


def _default_recite(lines):
    parts = ["%s×%d" % (l.label, l.quantity) for l in lines]
    return "您要 %s，对吗？" % "、".join(parts) if parts else "对吗？"


def _stock_note(lines):
    flagged = [l.label for l in lines if l.stock == "empty"]
    if flagged:
        return "这些已空：%s" % "、".join(flagged)
    low = [l.label for l in lines if l.stock == "low"]
    if low:
        return "这些偏少：%s" % "、".join(low)
    return ""
