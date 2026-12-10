"""驱动抽象层。

真实可用方法一律以厂商实现映射为准：这里只固定“器无关”的四个动作
（get_capabilities / submit_skill / poll / stop）与一个可选的状态探针。
驱动不实现逆运动学、不直接写电机、不自己拼 30 Hz 流——那是官方 motion_server 的职责。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from .. import coordinated_motion as cm
from ..errors import DriverUnsupported, StopUnsupported
from ..resources import normalize_resources

TERMINAL_DRIVER_STATES = ("completed", "failed", "unknown", "cancelled", "rejected")


class ToolTransport:
    """最小传输接口：一次工具调用 → 规范化字典 {ok, data, images, raw_content, error}。

    mock 与 MCP 共用同一套阶段编排代码，mock 才不会“模拟出一套和真机不同的语义”。
    call() 可以带 stage 元数据（模拟时长等），真实实现忽略它。
    """

    def call(self, name: str, arguments: dict, timeout_s: float | None = None,
             stage: dict | None = None) -> dict:  # pragma: no cover - 接口说明
        raise NotImplementedError

    def submission_state(self) -> dict | None:  # 可选：最近一次目标是否被服务端拒绝
        return None

    def close(self) -> None:  # pragma: no cover - 接口说明
        return None


class DriverBase(ABC):
    """执行器与具体厂商/网关之间的边界。"""

    mode = "unknown"
    name = "base"

    def __init__(self, config: dict | None = None, clock=None):
        self.config = dict(config or {})
        self._clock = clock
        self._last = {}
        self._closed = False

    # ---- 必须由实现提供 -------------------------------------------------
    @abstractmethod
    def transport(self):
        """返回 ToolTransport 兼容对象。"""

    @abstractmethod
    def get_capabilities(self) -> dict:
        """返回驱动能证明的能力；未验证的一律 false。"""

    # ---- 通用实现 -------------------------------------------------------
    def submit_skill(self, programs: list[dict], stages: list[dict], task_ids: list[str],
                     now_ms: int, should_stop=None, on_event=None,
                     command_id: str | None = None) -> dict:
        """在唯一目标流上执行阶段序列（一个批次只有这一条流）。"""

        limits = dict(self.config.get("limits") or {})
        runner = cm.StageRunner(
            self.transport(), self._clock, limits,
            poll_ms=int(self.config.get("poll_ms") or 100),
        )
        result = runner.run(stages, task_ids, should_stop=should_stop, on_event=on_event)
        self._last = {"command_id": command_id, **result}
        return result

    def poll(self, command_id: str) -> dict:
        """驱动侧最近状态；执行器的账本才是权威来源，这里只作补充证据。"""

        if self._last.get("command_id") == command_id:
            return dict(self._last)
        return {"command_id": command_id, "state": "idle",
                "detail": "驱动未持有该命令（由执行器账本判定）"}

    def stop(self, command_id: str | None, now_ms: int) -> dict:
        raise StopUnsupported("该驱动没有实现停止通道")

    def arm(self, confirm: bool) -> dict:
        raise DriverUnsupported("该驱动不支持 arm 接口")

    def disarm(self) -> dict:
        raise DriverUnsupported("该驱动不支持 disarm 接口")

    def status(self, timeout_s: float | None = None) -> dict:
        result = self.transport().call("get_status", {}, timeout_s=timeout_s or 5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if not ok:
            return {"available": False, "detail": message}
        return {"available": True, "status": data.get("status", data)}

    def gripper_state(self, timeout_s: float | None = None) -> dict:
        """夹爪状态摘要；只读，失败返回 available=False，不用空字典掩盖。"""

        result = self.transport().call("get_gripper_state", {}, timeout_s=timeout_s or 5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if not ok:
            return {"available": False, "detail": message, "arms": {}}
        command = data.get("command") or {}
        arms = {}
        for arm, entry in command.items():
            if not isinstance(entry, dict):
                continue
            arms[arm] = {
                "phase": entry.get("phase"),
                "held": entry.get("held"),
                "opening_m": entry.get("opening_m", entry.get("measured_m")),
                "contact_gap_m": entry.get("contact_gap_m"),
                "aborted": entry.get("aborted"),
            }
        return {"available": True, "detail": "", "arms": arms}

    @property
    def armed(self) -> bool | None:
        """None 表示无法确认（不能当作 false，也不能当作可用）。"""

        return None

    @property
    def requires_arming(self) -> bool:
        return self.mode == "real"

    def require_resources(self, resources: list[str]) -> list[str]:
        return normalize_resources(resources)

    def make_program_envelope(self, programs: list[dict]) -> dict[str, Any]:
        return {
            "programs": programs,
            "resources": normalize_resources([r for p in programs for r in p.get("resources", [])]),
            "arms": sorted({arm for p in programs for arm in p.get("arms", [])}),
        }

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.transport().close()
        except Exception:  # noqa: BLE001 - 关闭失败不应掩盖主流程错误
            pass
