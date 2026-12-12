"""organizer 适配入口。

官方开发包的运行方式与专用接口仍待现场核对（指南给的是 MCP 工具面）。本层保留一个入口：
- 已注入官方 gateway/接口时，委托同一套 MCP 实现执行；
- 未配置时明确抛 DriverNotConfigured，不以 mock 冒充真机，也不编造 SDK 函数。
这样项目里始终只有一条真机写入通道。
"""

from __future__ import annotations

from ..errors import DRIVER_NOT_CONFIGURED, DriverNotConfigured
from .base import DriverBase
from .mcp import McpDriver


class OrganizerDriver(DriverBase):
    mode = "real"
    name = "organizer"

    def __init__(self, config: dict | None = None, clock=None, gateway=None):
        super().__init__(config, clock)
        gateway = gateway if gateway is not None else self.config.get("gateway")
        if gateway is None:
            raise DriverNotConfigured(
                "organizer 适配未配置：需要官方开发包接口或 txc 注入的 MCP gateway。"
                f"（{DRIVER_NOT_CONFIGURED}）缺项：ROS2 开发包路径、服务地址、token、tools/list 结果"
            )
        self._impl = McpDriver(self.config, clock, gateway=gateway)

    # ---- 委托 -----------------------------------------------------------
    def transport(self):
        return self._impl.transport()

    def get_capabilities(self) -> dict:
        caps = dict(self._impl.get_capabilities())
        caps.setdefault("mode", "real")
        caps["adapter"] = "organizer"
        return caps

    def submit_skill(self, programs, stages, task_ids, now_ms, should_stop=None,
                     on_event=None, command_id=None) -> dict:
        return self._impl.submit_skill(programs, stages, task_ids, now_ms,
                                       should_stop=should_stop, on_event=on_event,
                                       command_id=command_id)

    def poll(self, command_id: str) -> dict:
        return self._impl.poll(command_id)

    def stop(self, command_id, now_ms) -> dict:
        return self._impl.stop(command_id, now_ms)

    def arm(self, confirm: bool) -> dict:
        return self._impl.arm(confirm)

    def disarm(self) -> dict:
        return self._impl.disarm()

    def status(self) -> dict:
        return self._impl.status()

    @property
    def armed(self):
        return self._impl.armed

    def close(self) -> None:
        self._impl.close()
        super().close()
