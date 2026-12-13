"""官方 MCP 工具封装（drivers/mcp.py）。

边界（依据指南 1.1）：
- 服务运行在机器人侧 PC 的 ROS2 开发包内，Streamable HTTP，地址 http://<robot_pc_ip>:8765/mcp。
- 本层只做工具调用与语义映射；30 Hz 插值流由 motion_server 产生，100 Hz 运控在下层。
- 网关由 txc 的 zhike/infrastructure/mcp_gateway.py 提供：list_tools()/call_tool()/close()。
  la 只依赖注入，不自己维护第二套凭据和重连策略。
- 工具真正可用以 tools/list 为准；capabilities().tools 不含策略组。
"""

from __future__ import annotations

import json

from .. import coordinated_motion as cm
from ..errors import (
    NOT_ARMED,
    STOP_UNSUPPORTED,
    DriverNotConfigured,
)
from .base import DriverBase, ToolTransport

REQUIRED_TOOLS = (
    "capabilities",
    "get_status",
    "get_joint_state",
    "get_ee_state",
    "get_gripper_state",
    "arm",
    "disarm",
    "stop",
    "hold",
    "move_joints_linear",
    "move_pose_linear",
    "move_pose_global",
    "open_gripper",
    "close_gripper",
    "set_gripper",
)


def _normalize(name: str, result) -> dict:
    """把网关返回规范成 {ok, data, images, raw_content, error}，保留图像与错误，不只取 content[0].text。"""

    if isinstance(result, dict) and set(result) >= {"ok", "data"}:
        return {
            "ok": result.get("ok") is True,
            "data": result.get("data") if isinstance(result.get("data"), dict) else None,
            "images": list(result.get("images") or []),
            "raw_content": list(result.get("raw_content") or []),
            "error": result.get("error"),
        }
    text = None
    if isinstance(result, str):
        text = result
    elif isinstance(result, dict):
        text = result.get("text")
    if not text:
        return {"ok": False, "data": None, "images": [], "raw_content": [],
                "error": {"kind": "protocol", "message": f"{name}: 网关返回结构不可识别"}}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"ok": False, "data": None, "images": [], "raw_content": [text],
                "error": {"kind": "parse", "message": f"{name}: 文本不是 JSON: {exc}"}}
    if not isinstance(data, dict):
        return {"ok": False, "data": None, "images": [], "raw_content": [text],
                "error": {"kind": "parse", "message": f"{name}: JSON 顶层不是对象"}}
    if data.get("ok") is False:
        return {"ok": False, "data": data, "images": [], "raw_content": [text],
                "error": {"kind": "tool_rejected", "message": str(data.get("reason") or "工具拒绝")}}
    return {"ok": True, "data": data, "images": [], "raw_content": [text], "error": None}


class McpTransport(ToolTransport):
    """基于 txc 网关的最小传输层；一轮调用一个工具。"""

    def __init__(self, gateway, default_timeout_s: float = 10.0):
        self._gateway = gateway
        self._default_timeout_s = float(default_timeout_s)
        self._tools: list[str] | None = None

    def _gateway_tool_names(self) -> list[str]:
        raw = self._gateway.list_tools()
        names = []
        for entry in raw or []:
            if isinstance(entry, str):
                names.append(entry)
            elif isinstance(entry, dict) and entry.get("name"):
                names.append(str(entry["name"]))
        return names

    def discover(self, refresh: bool = False) -> list[str]:
        if self._tools is None or refresh:
            self._tools = self._gateway_tool_names()
        return list(self._tools)

    def call(self, name: str, arguments: dict, timeout_s: float | None = None,
             stage: dict | None = None) -> dict:
        timeout = float(timeout_s if timeout_s is not None else self._default_timeout_s)
        try:
            result = self._gateway.call_tool(name, dict(arguments), timeout_s=timeout)
        except TimeoutError as exc:
            return {"ok": False, "data": None, "images": [], "raw_content": [],
                    "error": {"kind": "timeout", "message": f"{name}: 超时 {exc}"}}
        except Exception as exc:  # noqa: BLE001 - 网络/鉴权错误都要变成结构化错误
            return {"ok": False, "data": None, "images": [], "raw_content": [],
                    "error": {"kind": "connection", "message": f"{name}: {type(exc).__name__}: {exc}"}}
        return _normalize(name, result)

    def close(self) -> None:
        try:
            self._gateway.close()
        except Exception:  # noqa: BLE001 - 关闭失败不掩盖主流程
            pass


class McpDriver(DriverBase):
    """真机路径：所有运动都通过同一条工具通道，绝不并发两条运动流。"""

    mode = "real"
    name = "mcp"

    def __init__(self, config: dict | None = None, clock=None, gateway=None):
        super().__init__(config, clock)
        gateway = gateway if gateway is not None else self.config.get("gateway")
        if gateway is None:
            raise DriverNotConfigured(
                "mode=real 需要注入 txc 的 MCP gateway（config['gateway'] 或构造参数）；"
                "未配置就明确报错，不以 mock 冒充真机"
            )
        self._transport = McpTransport(
            gateway, default_timeout_s=float(self.config.get("mcp_timeout_s") or 10.0)
        )
        self._armed: bool | None = None
        self._tools: list[str] = []

    def transport(self) -> McpTransport:
        return self._transport

    def probe(self, required: tuple[str, ...] = REQUIRED_TOOLS) -> dict:
        """只读探测：initialize/tools/list/capabilities，不发运动命令。"""

        tools = self._transport.discover(refresh=True)
        self._tools = tools
        missing = [name for name in required if name not in tools]
        caps = self.get_capabilities()
        return {
            "ok": not missing,
            "tools": tools,
            "missing": missing,
            "capabilities": caps,
            "detail": "只读探测完成" if not missing else f"缺少工具: {', '.join(missing)}",
        }

    def get_capabilities(self) -> dict:
        result = self._transport.call("capabilities", {}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        tools = self._transport.discover()
        if not ok:
            return {
                "mode": "real",
                "available": False,
                "detail": f"capabilities 不可用: {message}",
                "tools": tools,
                "supports_stop": "stop" in tools,
                "supports_bimanual_hold": "hold" in tools,
                "planner_available": False,
                "driver_version": "lite-mcp/1.1",
                "armed": None,
            }
        interfaces = list(data.get("interfaces") or [])
        planning = data.get("planning") or {}
        cameras = data.get("cameras") or {}
        self._armed = data.get("armed") if data.get("armed") in (True, False) else None
        return {
            "mode": "real",
            "available": True,
            "interfaces": interfaces,
            "available_modes": list(data.get("available_modes") or []),
            "pose_frame": data.get("pose_frame"),
            "rate_hz": data.get("rate_hz"),
            "limits": data.get("limits") or {},
            "planner_available": "pose_global" in interfaces
            and str(planning.get("state") or "") == "ready",
            "planning": planning,
            "cameras": cameras,
            "tools": tools,
            "supports_stop": "stop" in tools,
            "supports_bimanual_hold": "hold" in tools,
            "driver_version": "lite-mcp/1.1",
            "armed": self._armed,
        }

    @property
    def armed(self) -> bool | None:
        # 现场可由另一客户端 disarm/stop 或重启服务；缓存不构成当前授权。
        self._armed = None
        try:
            status = self.status()
            inner = status.get("status") or {}
            if status.get("available") and type(inner.get("armed")) is bool:
                self._armed = inner["armed"]
        except Exception:  # noqa: BLE001 - 读不到当前授权必须拒绝派发
            return None
        return self._armed

    def arm(self, confirm: bool) -> dict:
        if confirm is not True:
            return {"ok": False, "armed": None, "error_code": NOT_ARMED,
                    "detail": "arm 必须由现场人员 confirm=true"}
        result = self._transport.call("arm", {"confirm": True}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if ok:
            self._armed = True
            return {"ok": True, "armed": True, "error_code": None,
                    "detail": str(data.get("detail") or "已 arm（只表示记录人工决定，不代表运动安全）")}
        return {"ok": False, "armed": None, "error_code": cm.reason_code(message), "detail": message}

    def disarm(self) -> dict:
        result = self._transport.call("disarm", {}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if ok:
            self._armed = False
            return {"ok": True, "armed": False, "error_code": None,
                    "detail": str(data.get("detail") or "已 disarm（不主动停止运动）")}
        return {"ok": False, "armed": None, "error_code": "DISARM_FAILED", "detail": message}

    def stop(self, command_id: str | None, now_ms: int) -> dict:
        if "stop" not in self._transport.discover(refresh=True):
            return {"ok": False, "stopped": False, "error_code": STOP_UNSUPPORTED,
                    "detail": "服务端未注册 stop 工具：STOP_UNSUPPORTED，请使用现场确认的停止流程"}
        result = self._transport.call("stop", {}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if ok:
            self._armed = False
            return {"ok": True, "stopped": True, "error_code": None,
                    "detail": str(data.get("detail")
                                  or "已停止流并取消规划；不保证立即机械停住，下游仍有自己的超时")}
        code = STOP_UNSUPPORTED if "STOP_UNSUPPORTED" in message else "STOP_FAILED"
        return {"ok": False, "stopped": False, "error_code": code, "detail": message}

    def hold(self) -> dict:
        result = self._transport.call("hold", {}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        return {"ok": ok, "detail": message or str(data.get("detail") or "已 hold（仍保持 armed）")}
