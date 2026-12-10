"""执行版块的错误类型与错误码。

约定（来自公共契约）：
- 参数非法抛 ValueError；外部后端未配置抛 RuntimeError 或其子类。
- 命令受理后的设备异常通过 RobotFeedback 回传，不靠异常偷偷把 real 切成 mock。
- 错误必须有明确异常或结构化结果，不能用空字符串/空字典隐藏。
"""

from __future__ import annotations

# ---- 错误码常量：最终写进 RobotFeedback.error_code / task_results.error_code ----
INVALID_COMMAND = "INVALID_COMMAND"
UNSUPPORTED_ACTION = "UNSUPPORTED_ACTION"
PROTOCOL_VERSION_MISMATCH = "PROTOCOL_VERSION_MISMATCH"
COMMAND_CONFLICT = "COMMAND_CONFLICT"
COMMAND_IN_PROGRESS = "COMMAND_IN_PROGRESS"
CAPABILITY_UNSUPPORTED = "CAPABILITY_UNSUPPORTED"
RESOURCE_CONFLICT = "RESOURCE_CONFLICT"
SKILL_PROFILE_UNKNOWN = "SKILL_PROFILE_UNKNOWN"
SKILL_PROFILE_UNVALIDATED = "SKILL_PROFILE_UNVALIDATED"
CALIBRATION_MISSING = "CALIBRATION_MISSING"
PRECONDITION_UNMET = "PRECONDITION_UNMET"
DRIVER_NOT_CONFIGURED = "DRIVER_NOT_CONFIGURED"
DRIVER_UNSUPPORTED = "DRIVER_UNSUPPORTED"
DRIVER_ERROR = "DRIVER_ERROR"
STOP_UNSUPPORTED = "STOP_UNSUPPORTED"
NOT_ARMED = "NOT_ARMED"
NOT_CONNECTED = "NOT_CONNECTED"
JOURNAL_ERROR = "JOURNAL_ERROR"
CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
ARTIFACT_INVALID = "ARTIFACT_INVALID"
ARTIFACT_UNSUPPORTED = "ARTIFACT_UNSUPPORTED"
COORDINATE_FRAME_UNSUPPORTED = "COORDINATE_FRAME_UNSUPPORTED"
CALIBRATION_REVISION_MISMATCH = "CALIBRATION_REVISION_MISMATCH"
COORDINATE_INVALID = "COORDINATE_INVALID"
TRANSFORM_UNAVAILABLE = "TRANSFORM_UNAVAILABLE"
RECOVERED_UNKNOWN = "RECOVERED_UNKNOWN"
STAGE_TIMEOUT = "STAGE_TIMEOUT"
STAGE_FAILED = "STAGE_FAILED"
PLAN_FAILED = "PLAN_FAILED"
GRASP_EMPTY = "GRASP_EMPTY"
GRASP_ABORTED = "GRASP_ABORTED"
GRASP_UNCERTAIN = "GRASP_UNCERTAIN"
RELEASE_INCOMPLETE = "RELEASE_INCOMPLETE"
GRIPPER_STALE = "GRIPPER_STALE"
STOPPED = "STOPPED"
STOP_REQUESTED = "STOP_REQUESTED"


class ExecutionError(RuntimeError):
    """执行版块异常的基类，携带稳定错误码。"""

    code = "EXECUTION_ERROR"

    def __init__(self, message: str, *, code: str | None = None, detail: dict | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code
        self.message = message
        self.detail = detail or {}

    def as_dict(self) -> dict:
        return {"error_code": self.code, "detail": self.message, "extra": dict(self.detail)}


class ConfigError(ExecutionError):
    """配置缺项或取值非法；构造 RobotAdapter 时抛出。"""

    code = CONFIGURATION_ERROR


class InvalidCommand(ExecutionError):
    code = INVALID_COMMAND


class UnsupportedAction(ExecutionError):
    code = UNSUPPORTED_ACTION


class ProtocolVersionMismatch(ExecutionError):
    code = PROTOCOL_VERSION_MISMATCH


class CommandConflict(ExecutionError):
    """同一 command_id 携带了不同内容。"""

    code = COMMAND_CONFLICT


class CapabilityUnsupported(ExecutionError):
    code = CAPABILITY_UNSUPPORTED


class ResourceConflict(ExecutionError):
    code = RESOURCE_CONFLICT


class SkillError(ExecutionError):
    code = PRECONDITION_UNMET


class SkillProfileUnknown(SkillError):
    code = SKILL_PROFILE_UNKNOWN


class SkillProfileUnvalidated(SkillError):
    code = SKILL_PROFILE_UNVALIDATED


class CalibrationMissing(SkillError):
    code = CALIBRATION_MISSING


class DriverNotConfigured(ExecutionError):
    """真机驱动/网关未配置：明确报错，绝不以 mock 冒充。"""

    code = DRIVER_NOT_CONFIGURED


class DriverUnsupported(ExecutionError):
    code = DRIVER_UNSUPPORTED


class DriverError(ExecutionError):
    code = DRIVER_ERROR


class StopUnsupported(ExecutionError):
    code = STOP_UNSUPPORTED


class NotArmed(ExecutionError):
    code = NOT_ARMED


class JournalError(ExecutionError):
    code = JOURNAL_ERROR


class ArtifactInvalid(ExecutionError):
    code = ARTIFACT_INVALID


class CoordinatesError(ExecutionError):
    """三维目标/坐标系不满足可执行条件（与 PhysBrain 文件格式无关）。"""

    code = COORDINATE_INVALID
