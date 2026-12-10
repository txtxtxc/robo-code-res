"""RobotAdapter：执行版块唯一对外的类（zhike.execution.RobotAdapter）。

职责：把 1.0/1.1 命令接到唯一驱动通道上，提供能力、受理、轮询、停止与产物检查。
不负责：任务计划、确认流程、订单账本（txc）、视觉核验（ml）、语言（ctl）。
"""

from __future__ import annotations

from . import coordinated_motion as cm
from .artifact_parser import ArtifactInspector
from .clock import SystemClock, clock_from_config
from .drivers import create_driver
from .errors import ConfigError, InvalidCommand
from .executor import ExecutionExecutor
from .journal import Journal, default_journal_path

SUPPORTED_PROTOCOL_VERSIONS = ("1.0", "1.1")


class RobotAdapter:
    """所有公开方法返回普通 dict；异常只用于参数/配置错误。"""

    def __init__(self, config: dict):
        if not isinstance(config, dict):
            raise ValueError("RobotAdapter 需要 dict 配置")
        self.config = dict(config)
        self._validate_config()
        self.protocol_version = str(self.config.get("protocol_version") or "1.1")
        self.mode = str(self.config.get("mode") or self.config.get("driver") or "mock")
        self.clock = clock_from_config(self.config)
        journal_cfg = dict(self.config.get("journal") or {})
        self.journal = Journal(
            journal_cfg.get("path") or default_journal_path(),
            fsync=bool(journal_cfg.get("fsync", True)),
        )
        self._recovered: list[dict] = []
        if journal_cfg.get("recover_on_startup", True):
            self._recovered = self.journal.recover_pending(self.clock.now_ms())
        self.driver = create_driver(self.config, self.clock, gateway=self.config.get("gateway"))
        self.executor = ExecutionExecutor(self.config, self.driver, self.journal, self.clock)
        self.inspector = ArtifactInspector(self.config)
        self._closed = False

    # ---- 配置 -----------------------------------------------------------
    def _validate_config(self) -> None:
        version = str(self.config.get("protocol_version") or "1.1")
        if version not in SUPPORTED_PROTOCOL_VERSIONS:
            raise ConfigError(
                f"protocol_version {version!r} 不在 {SUPPORTED_PROTOCOL_VERSIONS} 内"
            )
        mode = str(self.config.get("mode") or self.config.get("driver") or "")
        if mode not in ("mock", "mcp", "organizer", "real"):
            raise ConfigError(f"未知 mode: {mode!r}（可选 mock/mcp/organizer）")
        skills_cfg = dict(self.config.get("skills") or {})
        if not skills_cfg.get("profiles") and not self.config.get("skill_profiles"):
            raise ConfigError("配置缺少 skills.profiles 白名单（动作只能来自白名单）")
        if mode in ("mcp", "organizer", "real") and not self.config.get("gateway"):
            raise ConfigError(
                "真机模式必须注入 gateway（txc 的 MCP 基础设施）；未配置就明确报错，不以 mock 冒充真机"
            )
        hardware = dict(self.config.get("hardware_profile") or {})
        if mode in ("mcp", "organizer", "real") and not hardware.get("calibration_revision"):
            # 不是硬错误：允许先做只读探测，但必须在能力/日志里显示未标定。
            self.config.setdefault("_notes", []).append(
                "hardware_profile.calibration_revision 为空：真机三维目标不可执行，先做只读探测"
            )
        if self.config.get("motion_submission_mode") not in (None, "single_global_target"):
            raise ConfigError("motion_submission_mode 只接受 single_global_target")
        if self.config.get("dual_arm_mode") not in (None, "coordinated_joint_target"):
            raise ConfigError("dual_arm_mode 只接受 coordinated_joint_target")
        limits = dict(self.config.get("limits") or {})
        lo = float(limits.get("speed_scale_min", cm.DEFAULT_LIMITS["speed_scale_min"]))
        hi = float(limits.get("speed_scale_max", cm.DEFAULT_LIMITS["speed_scale_max"]))
        if not (0.0 < lo <= hi <= 1.0):
            raise ConfigError(f"speed_scale 区间非法: [{lo}, {hi}]，允许 0.05..1.0")

    # ---- 契约方法 -------------------------------------------------------
    def capabilities(self) -> dict:
        caps = self.executor.capabilities()
        caps["schema_version"] = self.protocol_version
        notes = list(caps.get("notes") or [])
        if cm.GRIPPER_TRAVEL_M != 0.047:  # pragma: no cover - 常量被改动时的保护
            notes.append("夹爪行程常量与指南 0.047 m 不一致，需按实测标定")
        if self.protocol_version == "1.0":
            caps["notes"] = notes
        else:
            caps["notes"] = notes
        return caps

    def submit(self, command: dict, now_ms: int | None = None) -> dict:
        if not isinstance(command, dict):
            raise ValueError("submit 需要 dict 命令（公共协议消息）")
        return self.executor.submit(command, self._require_ms(now_ms))

    def poll(self, command_id: str, now_ms: int | None = None) -> dict:
        if not isinstance(command_id, str) or not command_id:
            raise ValueError("poll 需要非空 command_id 字符串")
        return self.executor.poll(command_id, self._require_ms(now_ms))

    def request_stop(self, command_id: str, now_ms: int | None = None) -> dict:
        if not isinstance(command_id, str) or not command_id:
            raise ValueError("request_stop 需要非空 command_id 字符串")
        return self.executor.request_stop(command_id, self._require_ms(now_ms))

    def inspect_artifact(self, artifact: dict, context: dict | None = None) -> dict:
        if not isinstance(artifact, dict):
            raise ValueError("inspect_artifact 需要 dict 产物描述")
        return self.inspector.inspect(artifact, context)

    # ---- 现场人工操作（不提供任何自动 arm） -------------------------------
    def arm(self, confirm: bool = False) -> dict:
        """只有现场人员明确 confirm=true 才转发；程序里不存在自动 arm 路径。"""

        if confirm is not True:
            return {"ok": False, "armed": None, "error_code": "NOT_ARMED",
                    "detail": "arm 必须由现场人员确认工作区/速度/周围人员后显式 confirm=true"}
        return self.driver.arm(True)

    def disarm(self) -> dict:
        return self.driver.disarm()

    def status(self) -> dict:
        return self.driver.status()

    # ---- 交接信息 -------------------------------------------------------
    def recovered_commands(self) -> list[dict]:
        """启动时被标 unknown 的在途命令，交给 txc 显示“待核对”，不得自动重放。"""

        return [dict(item) for item in self._recovered]

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.executor.close()
        finally:
            self.journal.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def _require_ms(self, now_ms) -> int:
        if now_ms is None:
            clock = self.clock
            return int(clock.now_ms())
        if isinstance(now_ms, bool) or not isinstance(now_ms, int):
            raise ValueError("now_ms 必须是整数毫秒")
        if now_ms < 0:
            raise ValueError("now_ms 不能为负")
        return now_ms


def build_adapter(config: dict) -> RobotAdapter:
    """便捷构造函数（与 RobotAdapter(config) 等价）。"""

    return RobotAdapter(config)
