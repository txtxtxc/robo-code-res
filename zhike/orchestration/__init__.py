"""版块四 · 调度与集成 —— 屏显状态机 + 自动切换联动层。

只描述「屏幕上现在该显示什么」，不做语音、视觉与运动决策，
也**不决定表情**：表情是独立轴，默认由 policy（含情境表）推导，agent 可随时接管。
纯标准库，可离线单测。
"""

from .links import (AutoLink, norm_vision, order_items, parse_voice, read_vision_file,
                    run_locator, slot_for, voice_events, vision_events)
from .scenes import (ITEM_ALIASES, REASK, SCENES, VISION_SCENES, VOICE_SCENES,
                     answer_kind, get_scene, item_id_for, scene_names)
from .server import FaceServer, make_server
from .state import (
    EXPRESSIONS,
    EXPRESSION_MODES,
    MAX_EXPRESSION_LEN,
    FaceState,
    OrderLine,
    STOCK_SYMBOLS,
)

__all__ = [
    "FaceState",
    "OrderLine",
    "STOCK_SYMBOLS",
    "EXPRESSIONS",
    "EXPRESSION_MODES",
    "MAX_EXPRESSION_LEN",
    "FaceServer",
    "make_server",
    "SCENES",
    "REASK",
    "ITEM_ALIASES",
    "VISION_SCENES",
    "VOICE_SCENES",
    "scene_names",
    "get_scene",
    "item_id_for",
    "answer_kind",
    "AutoLink",
    "parse_voice",
    "norm_vision",
    "voice_events",
    "vision_events",
    "order_items",
    "slot_for",
    "read_vision_file",
    "run_locator",
]
