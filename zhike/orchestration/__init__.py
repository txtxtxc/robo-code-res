"""版块四 · 调度与集成 —— 屏显状态机。

只描述「屏幕上现在该显示什么」，不做语音、视觉与运动决策，
也**不决定表情**：表情是独立轴，默认由 policy 推导，agent 可随时接管。
纯标准库，可离线单测。

`mock_run` 是离线联调入口（`python3 -m zhike.orchestration.mock_run`），不进 `__all__`。
"""

from .state import (
    EXPRESSIONS,
    EXPRESSION_MODES,
    MAX_EXPRESSION_LEN,
    FaceState,
    OrderLine,
    STOCK_SYMBOLS,
)
from .server import FaceServer, make_server

__all__ = [
    "FaceState",
    "OrderLine",
    "STOCK_SYMBOLS",
    "EXPRESSIONS",
    "EXPRESSION_MODES",
    "MAX_EXPRESSION_LEN",
    "FaceServer",
    "make_server",
]
