"""声音控制台的连接口与本地演示实现。

本 part 只覆盖“监听开关 -> 模拟/外部 ASR 文本 -> 离线理解 -> 页面输出与日志”。
不打开麦克风，不调用相机或前台屏，也不上传任何录音。

VoicePort 的现场替换位置：
- 录音与 ASR：zhike.language.auto_recording_app / asr.transcribe_take
- 理解：visual_language_agent.UnderstandingAgent（本文件会自动尝试加载）
- 外部接入：把 final transcript（可带已有 understanding）POST 到
  /api/asr/ingest，见 README。
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import threading
import time
from typing import Callable, Optional, Protocol


class VoicePort(Protocol):
    def start(self) -> dict: ...
    def stop(self) -> dict: ...
    def ingest(self, payload: dict) -> dict: ...
    def snapshot(self) -> dict: ...


# ---------------------------------------------------------------------------
# 理解引擎：优先复用真实离线 Agent，缺依赖时退回有限演示规则。
# ---------------------------------------------------------------------------

_ITEM_KEYWORDS = (
    ("water", "瓶装水", ("瓶装水", "矿泉水", "水")),
    ("coke", "可口可乐", ("可口可乐", "可乐")),
    ("sprite", "雪碧", ("雪碧",)),
    ("fanta", "芬达", ("芬达",)),
    ("paper", "宣传资料", ("宣传资料", "资料", "传单")),
    ("souvenir", "纪念品", ("纪念品",)),
)
_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_VISUAL_MARKERS = ("这个", "那个", "这瓶", "那瓶", "左边", "右边",
                   "长得像", "看起来像", "外观")


def _demo_quantity(text: str) -> int:
    for token in text:
        if token.isdigit():
            index = text.index(token)
            digits = ""
            for char in text[index:]:
                if not char.isdigit():
                    break
                digits += char
            return max(1, min(20, int(digits) if digits else 1))
    for char in text:
        if char in _CN_DIGITS and char != "零":
            return _CN_DIGITS[char]
    return 1


def _demo_item(text: str):
    for item_id, name, keywords in _ITEM_KEYWORDS:
        if any(word in text for word in keywords):
            return item_id, name
    return None, None


def demo_understand(text: str, session_id: str, turn_id: str) -> dict:
    """有限演示规则，只用于没有安装真实理解 Agent 的机器。"""
    raw = text.strip()
    base = {
        "session_id": session_id,
        "turn_id": turn_id,
        "raw_text": raw,
        "normalized_text": raw,
        "execution_authorized": False,
        "physbrain_called": False,
        "changes": [],
        "tasks": [],
        "frame": None,
        "physbrain_preview": None,
    }
    if any(word in raw for word in ("取消", "算了", "不要了")):
        return {**base, "state": "cancelled", "route": None,
                "clarification": None, "error": None}
    item_id, display_name = _demo_item(raw)
    has_visual = any(marker in raw for marker in _VISUAL_MARKERS)
    if has_visual:
        quantity = _demo_quantity(raw)
        reference = {"kind": "pointing", "raw_text": raw}
        if item_id:
            reference["item_id_hint"] = item_id
        if "左" in raw:
            reference["spatial_constraint"] = {"direction": "left", "raw_text": "左边"}
        elif "右" in raw:
            reference["spatial_constraint"] = {"direction": "right", "raw_text": "右边"}
        return {
            **base,
            "state": "waiting_vision",
            "route": "visual",
            "changes": [{"operation": "set_quantity", "quantity": quantity,
                         "reference": reference}],
            "clarification": None,
            "error": None,
        }
    if item_id:
        quantity = _demo_quantity(raw)
        return {
            **base,
            "state": "ready",
            "route": "language_only",
            "changes": [{"operation": "set_quantity", "quantity": quantity,
                         "reference": {"kind": "item", "raw_text": raw,
                                       "item_id": item_id}}],
            "tasks": [{
                "item_id": item_id,
                "display_name": display_name,
                "quantity": quantity,
                "operation": "set_quantity",
                "skill": "deliver",
                "reference_kind": "item",
                "semantic_only": True,
            }],
            "clarification": None,
            "error": None,
        }
    return {
        **base,
        "state": "clarifying",
        "route": None,
        "clarification": "演示规则只支持水、可乐、雪碧、芬达、宣传资料和纪念品；请换个说法。",
        "error": None,
    }


def build_understanding(force_demo=False):
    """返回 (understand, engine_name, note)。失败信息会显示在页面和日志。"""
    if force_demo:
        return demo_understand, "demo_rules", "已按 --demo-engine 强制使用演示规则"
    try:
        import transitions  # noqa: F401
        from visual_language_agent.agent import UnderstandingAgent
        UnderstandingAgent()
    except Exception as exc:  # 缺依赖属于可选降级，不伪装成真实引擎
        return demo_understand, "demo_rules", "%s: %s" % (type(exc).__name__, exc)

    def understand(text, session_id, turn_id):
        return UnderstandingAgent().start_turn(
            text, session_id=session_id, turn_id=turn_id)

    return understand, "visual_language_agent", None


# ---------------------------------------------------------------------------
# 演示语音通道：监听只改变本地状态，语音文本由页面或外部桥接注入。
# ---------------------------------------------------------------------------

class MockVoice:
    MAX_TEXT_LEN = 200

    def __init__(self, understand: Callable[[str, str, str], dict], engine: str):
        self._lock = threading.RLock()
        self._understand = understand
        self.engine = engine
        self._status = "idle"
        self._session_id: Optional[str] = None
        self._turn = 0
        self._latest: Optional[dict] = None
        self._started_at_ms: Optional[int] = None

    def start(self) -> dict:
        with self._lock:
            if self._status != "listening":
                self._session_id = "voice-demo-%s-%s" % (
                    time.strftime("%H%M%S"),
                    hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:6])
                self._turn = 0
                self._status = "listening"
                self._started_at_ms = int(time.time() * 1000)
            return self.snapshot()

    def stop(self) -> dict:
        with self._lock:
            self._status = "idle"
            self._started_at_ms = None
            return self.snapshot()

    def _next_turn_id(self) -> str:
        self._turn += 1
        return "turn-%04d" % self._turn

    def ingest(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("VOICE_PAYLOAD_INVALID")
        with self._lock:
            if self._status != "listening":
                raise ValueError("VOICE_NOT_LISTENING")
            transcript = payload.get("transcript") if isinstance(
                payload.get("transcript"), dict) else {}
            text = payload.get("text", transcript.get("text"))
            if not isinstance(text, str) or not text.strip():
                raise ValueError("VOICE_EMPTY_TEXT")
            text = text.strip()
            if len(text) > self.MAX_TEXT_LEN:
                raise ValueError("VOICE_TEXT_TOO_LONG")
            session_id = self._session_id or "voice-demo-session"
            turn_id = self._next_turn_id()
            source = payload.get("source", transcript.get("source", "demo"))
            mock = source != "external"
            provider = (payload.get("provider")
                        or transcript.get("provider") or "demo-preset")
            inference_s = payload.get("inference_s", transcript.get("inference_s"))
            understanding = payload.get("understanding")
            if understanding is None:
                understanding = self._understand(text, session_id, turn_id)
            if not isinstance(understanding, dict) or not understanding.get("state"):
                raise ValueError("VOICE_UNDERSTANDING_INVALID")
            understanding = deepcopy(understanding)
            understanding.setdefault("session_id", session_id)
            understanding.setdefault("turn_id", turn_id)
            understanding.setdefault("raw_text", text)
            self._latest = {
                "transcript": {
                    "text": text,
                    "asr_status": "final",
                    "provider": provider,
                    "source": "external" if not mock else "demo",
                    "mock": bool(mock),
                    "inference_s": inference_s,
                    "session_id": session_id,
                    "turn_id": turn_id,
                },
                "understanding": understanding,
                "received_at_ms": int(time.time() * 1000),
            }
            return self.snapshot()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "status": self._status,
                "listening": self._status == "listening",
                "mock": True,
                "engine": self.engine,
                "session_id": self._session_id,
                "turn_id": (self._latest["transcript"]["turn_id"]
                            if self._latest else None),
                "started_at_ms": self._started_at_ms,
                "latest": deepcopy(self._latest),
            }


__all__ = [
    "VoicePort", "MockVoice", "build_understanding", "demo_understand",
]
