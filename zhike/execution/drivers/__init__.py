"""驱动工厂：mode 决定实现，未知/缺配置一律明确报错。"""

from __future__ import annotations

from ..errors import ConfigError
from .base import DriverBase, ToolTransport
from .mcp import McpDriver
from .mock import MockDriver
from .organizer import OrganizerDriver

DRIVER_KINDS = ("mock", "mcp", "organizer", "real")


def create_driver(config: dict | None = None, clock=None, gateway=None) -> DriverBase:
    """按 config.driver 创建驱动。

    config["driver"] 取值：mock / mcp / organizer；`real` 是 mcp 的别名
    （RobotAdapter 允许 mode=real，不能因为少了 driver 键就报"未知驱动"）。
    未显式给出时看 config["mode"]；两者都没有则报错，不默认接真机。
    """

    cfg = dict(config or {})
    kind = str(cfg.get("driver") or cfg.get("mode") or "").strip().lower()
    if not kind:
        raise ConfigError("配置缺少 driver/mode，不能猜测要连真机还是用 mock")
    if kind == "mock":
        return MockDriver(cfg, clock)
    if kind in ("mcp", "real"):
        return McpDriver(cfg, clock, gateway=gateway)
    if kind == "organizer":
        return OrganizerDriver(cfg, clock, gateway=gateway)
    raise ConfigError(f"未知 driver: {kind!r}（可选 {', '.join(DRIVER_KINDS)}）")


__all__ = ["DriverBase", "ToolTransport", "MockDriver", "McpDriver", "OrganizerDriver",
           "create_driver", "DRIVER_KINDS"]
