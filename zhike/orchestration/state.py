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
}

STATE_ORDER = ("idle", "guest", "confirm", "executing", "error")

# 表情与状态解耦后的两种归属：
#   policy —— 表情由 policy(state) 推导（默认沿用 EXPRESSIONS 表）
#   manual —— 表情只由外部（agent）显式设置，状态流转不再改动它
EXPRESSION_MODES = ("policy", "manual")
MAX_EXPRESSION_LEN = 16

EVENT_TYPES = (
    "visitor_detected",
    "order_updated",
    "confirmed",
    "mismatch",
    "miss",
    "done",
    "reset",
    "set_expression",
    "auto_expression",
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


class FaceState:
    """可变状态机 + 订阅者广播。

    **状态与表情是两个独立轴**：状态机决定「屏上显示哪一屏内容与文字」，
    表情归属由 `expression_mode` 决定 ——

    - `policy`（默认）：表情 = `policy(state)`，未注入 policy 时用 `EXPRESSIONS` 表，
      于是保持「idle -_- / guest (*^ω^*) / executing (≧∇≦) / error O_o」的旧行为。
    - `manual`：表情只随 `set_expression` 变化，状态怎么流转都不碰它。
      agent 接管后走这条。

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
                 policy=None, expression=None, expression_mode="policy"):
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
        self._expression = _clean_expression(expression) if expression else EXPRESSIONS["idle"]
        self.session_id = session_id
        self.turn_id = None
        self.order_version = 0
        self.confirmation_id = None
        self.lines = []
        self.headline = ""
        self.note = ""
        self.reason = None
        # 联动说明 §9：屏幕演示必须标注尚未执行机器人指向
        self.pointing_executed = False
        self.last_event = None
        self.last_reject = None
        self.updated_ms = self._clock()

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
        return EXPRESSIONS.get(self.state, "-_-")

    def expression(self):
        """当前表情。manual 模式下只看 agent 写进来的值。"""
        if self.expression_mode == "manual":
            return self._expression
        return self._derived_expression()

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
                "pointing_executed": self.pointing_executed,
                "last_event": self.last_event,
                "last_reject": self.last_reject,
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
        with self._lock:
            self.state = state
            self.expression_mode = mode
            if face:
                self._expression = face
            else:
                self._expression = self._derived_expression()
            self.headline = payload.get("headline") or payload.get("text") or ""
            self.note = payload.get("note") or ""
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
        ver = event.get("order_version")
        if ver is None:
            return None
        try:
            ver = int(ver)
        except (TypeError, ValueError):
            return "order_version 必须是整数"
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
        if ver is not None:
            self.order_version = int(ver)

    # ------------------------------------------------------------ 各事件

    def _on_visitor_detected(self, event):
        self.state = "guest"
        self.reason = None
        self.headline = event.get("text") or "您好，需要什么请讲"
        self.note = event.get("note") or ""

    def _on_order_updated(self, event):
        lines = [OrderLine.from_any(r) for r in (event.get("items") or [])]
        if not lines:
            # 没有清单就没有可确认的东西，回落到询问状态
            self.state = "guest"
            self.headline = event.get("text") or "没听清，请再说一次"
            self.lines = []
            return
        self._bump_version(event)
        self.lines = lines
        self.state = "confirm"
        self.reason = None
        self.confirmation_id = event.get("confirmation_id") or ("c_v%d" % self.order_version)
        self.headline = event.get("text") or _default_recite(lines)
        self.note = event.get("note") or _stock_note(lines)

    def _on_confirmed(self, event):
        if self.state != "confirm":
            # §11「无确认窗口时点头或说好」→ 不确认订单
            return "当前没有待确认的清单"
        self.state = "executing"
        self.headline = event.get("text") or "好的，马上为您取"
        self.note = event.get("note") or ""
        self.reason = None

    def _on_mismatch(self, event):
        self.state = "error"
        self.reason = event.get("reason") or "理解可能有偏差"
        self.headline = event.get("text") or "抱歉，我理解错了吗？"
        self.note = "请补充或改正，我再确认一次"

    def _on_miss(self, event):
        self.state = "error"
        missed = event.get("item_id")
        label = self._labels.get(missed, missed) if missed else None
        self.reason = event.get("reason") or ("漏拿 %s" % label if label else "有物品漏拿")
        self.headline = event.get("text") or ("您还有%s没拿" % label if label else "还有物品没拿")
        self.note = "请确认后我继续"

    def _on_done(self, event):
        self.state = "idle"
        self.lines = []
        self.reason = None
        self.confirmation_id = None
        self.order_version = 0
        self.headline = event.get("text") or ""
        self.note = ""

    def _on_reset(self, event):
        self._on_done(event)
        self.headline = ""
        # 一轮会话结束，表情归属交还给 policy，避免上一轮 agent 的写法渗漏
        self.expression_mode = "policy"
        self._expression = self._derived_expression()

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
