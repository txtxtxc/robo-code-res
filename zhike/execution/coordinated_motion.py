"""联合目标纪律：一个时刻只有一个目标。

指南准备节、§3.3 明确：同一时刻仅保留一个目标，新目标取消旧目标（含规划中目标）。
官方 §4 示例 2 用一次 move_joints_linear(named=左+右) 承载双臂联合关节目标；
本节据此把“已验证动作分阶段组合”，每阶段只提交一个目标，轮询完成后再进入下一阶段。

禁止：两个线程/两个 ClientSession 分别发送左右臂运动；两个 move_pose_global 并发冒充双臂规划。
"""

from __future__ import annotations

import math
from typing import Any

from .errors import (
    GRASP_ABORTED,
    GRASP_EMPTY,
    GRIPPER_STALE,
    NOT_ARMED,
    NOT_CONNECTED,
    PLAN_FAILED,
    RELEASE_INCOMPLETE,
    STAGE_FAILED,
    STAGE_TIMEOUT,
    STOPPED,
    InvalidCommand,
)
from .resources import normalize_resources

# 指南 Appendix A：16 维顺序为左臂 7、右臂 7、左夹爪、右夹爪。
LEFT_JOINTS = (
    "left_shoulder_pitch",
    "left_shoulder_roll",
    "left_shoulder_yaw",
    "left_elbow_pitch",
    "left_wrist_yaw",
    "left_wrist_roll",
    "left_wrist_pitch",
)
RIGHT_JOINTS = tuple(name.replace("left_", "right_", 1) for name in LEFT_JOINTS)
JOINT_NAMES = LEFT_JOINTS + RIGHT_JOINTS
JOINT_INDEX = {name: index for index, name in enumerate(JOINT_NAMES)}
# 指南 Appendix A 的 16 维状态顺序：左臂 7、右臂 7、左夹爪、右夹爪（夹爪单位为米）。
# 关节目标（move_joints_linear）只接受 JOINT_NAMES；夹爪走 open/close/set_gripper 工具。
JOINT_STATE_NAMES = JOINT_NAMES + ("left_gripper", "right_gripper")
JOINT_STATE_DIM = len(JOINT_STATE_NAMES)

GRIPPER_TRAVEL_M = 0.047  # 指南：0 闭合，0.047 全开；opening_m 为单指位移

DEFAULT_LIMITS = {
    "speed_scale_min": 0.05,
    "speed_scale_max": 1.0,
    "pose_linear_max_distance_m": 0.15,
    "pose_linear_max_rotation_rad": 0.60,
    "trajectory_max_s": 30.0,
    "first_power_on_speed_scale_max": 0.2,
    "gripper_contact_gap_m_floor": 0.001,
    # 本层软件验收判据，不代表官方机器人精度，也不写入底层控制器。
    "motion_feedback_max_age_s": 0.2,
    "joint_completion_tolerance_rad": 0.02,
    "pose_completion_position_tolerance_m": 0.01,
    "pose_completion_rotation_tolerance_rad": 0.05,
}

JOINT_KINDS = ("joint",)
POSE_KINDS = ("pose_linear", "pose_global")
GRIPPER_KINDS = ("gripper_open", "gripper_close", "gripper_set")
PASSIVE_KINDS = ("hold", "sleep")


# --------------------------------------------------------------------------- 工具返回规范化


def unwrap_tool_result(result: dict) -> tuple[bool, dict, str]:
    """把网关返回的规范化字典拆成 (ok, data, error_message)。

    网关契约：{ok, data, images, raw_content, error}。业务工具拒绝时 data 里是
    {"ok": false, "reason": "..."}，必须当成失败而不是成功。
    """

    if not isinstance(result, dict):
        return False, {}, "工具返回不是字典"
    if result.get("error"):
        err = result["error"]
        if isinstance(err, dict):
            return False, {}, str(err.get("message") or err.get("kind") or "工具错误")
        return False, {}, str(err)
    if result.get("ok") is not True:
        data = result.get("data") if isinstance(result.get("data"), dict) else {}
        reason = str(data.get("reason") or data.get("detail") or "")
        return False, data, reason or "网关报告调用失败"
    data = result.get("data")
    if not isinstance(data, dict):
        return False, {}, "工具文本无法解析为对象"
    if data.get("ok") is False:
        return False, {}, str(data.get("reason") or "工具拒绝执行")
    return True, data, ""


def joint_prefix_arm(name: str) -> str | None:
    if name in LEFT_JOINTS:
        return "left"
    if name in RIGHT_JOINTS:
        return "right"
    return None


def _finite_number(value, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidCommand(f"{label} 必须是有限数字") from exc
    if isinstance(value, bool) or not math.isfinite(result):
        raise InvalidCommand(f"{label} 必须是有限数字")
    return result


def clamp_speed(scale: Any, limits: dict) -> tuple[float, str | None]:
    """速度请求低于支持下限时拒绝，高于上限时只允许降速。"""

    try:
        value = _finite_number(scale, "speed_scale")
    except (TypeError, ValueError):
        raise InvalidCommand(f"speed_scale 必须是数字，收到 {scale!r}")
    lo = _finite_number(limits.get("speed_scale_min", DEFAULT_LIMITS["speed_scale_min"]), "speed_scale_min")
    hi = _finite_number(limits.get("speed_scale_max", DEFAULT_LIMITS["speed_scale_max"]), "speed_scale_max")
    if not 0 < lo <= hi <= 1:
        raise InvalidCommand("speed_scale配置区间非法")
    note = None
    if value < lo:
        raise InvalidCommand(f"speed_scale {scale} 低于支持下限 {lo}，拒绝自动提高速度")
    elif value > hi:
        value, note = hi, f"speed_scale {scale} 高于允许上限 {hi}，已夹到上限"
    return value, note


# --------------------------------------------------------------------------- 联合关节目标编译


def compile_joint_stage(stage: dict, limits: dict | None = None) -> dict:
    """把一个 joint 阶段编译成一次 move_joints_linear 调用（唯一目标）。

    规则：
    - 关节名必须在 Appendix A 白名单内；双臂名允许出现在同一 named 里（这是唯一合法双臂入口）。
    - stage["arms"] 必须覆盖 named 里出现的所有臂；both 表示两条臂都动。
    - 只产生一个目标，绝不拆成两次调用。
    """

    lim = dict(DEFAULT_LIMITS)
    if limits:
        lim.update(limits)

    named = stage.get("named")
    if not isinstance(named, dict) or not named:
        raise InvalidCommand("joint 阶段缺少 named 关节字典")
    clean: dict[str, float] = {}
    for name, value in named.items():
        if name not in JOINT_INDEX:
            raise InvalidCommand(f"关节名不在白名单内: {name!r}")
        try:
            clean[name] = _finite_number(value, "joint " + name)
        except (TypeError, ValueError):
            raise InvalidCommand(f"关节 {name} 的值必须是数字，收到 {value!r}")
        if not math.isfinite(clean[name]):
            raise InvalidCommand(f"关节 {name} 的值不是有限数")

    declared = stage.get("arms") or []
    if isinstance(declared, str):
        declared = [declared]
    if not declared:
        raise InvalidCommand("joint 阶段必须声明 arms")
    seen_arms = sorted({joint_prefix_arm(n) for n in clean})
    want = set()
    for arm in declared:
        if arm not in ("left", "right", "both"):
            raise InvalidCommand(f"未知 arm: {arm!r}")
        want.update(["left", "right"] if arm == "both" else [arm])
    if set(seen_arms) != want:
        raise InvalidCommand(
            f"stage.arms={sorted(want)} 与 named 关节所属臂 {seen_arms} 不一致"
        )

    speed, note = clamp_speed(stage.get("speed_scale", lim["speed_scale_max"]), lim)
    duration = stage.get("duration_s")
    if duration is not None:
        duration = _finite_number(duration, "duration_s")
        if duration <= 0:
            raise InvalidCommand("duration_s 必须为正数；自动计算时省略此字段")
        if duration > float(lim.get("trajectory_max_s", 30.0)):
            raise InvalidCommand(
                f"duration_s {duration} 超过单条轨迹上限 {lim['trajectory_max_s']} s"
            )

    arguments: dict[str, Any] = {"named": clean, "speed_scale": speed}
    if duration is not None:
        arguments["duration_s"] = duration
    if stage.get("expires_s") is not None:
        arguments["expires_s"] = _finite_number(stage["expires_s"], "expires_s")
        if arguments["expires_s"] <= 0:
            raise InvalidCommand("expires_s 必须为正数")

    return {
        "tool": "move_joints_linear",
        "arguments": arguments,
        "arms": sorted(want),
        "joints": sorted(clean),
        "notes": [note] if note else [],
    }


def quaternion_angle_rad(a, b) -> float:
    """两个单位四元数之间的旋转角（弧度）。"""

    if not (isinstance(a, (list, tuple)) and len(a) == 4):
        raise InvalidCommand(f"四元数必须是长度 4 的序列，收到 {a!r}")
    if not (isinstance(b, (list, tuple)) and len(b) == 4):
        raise InvalidCommand(f"四元数必须是长度 4 的序列，收到 {b!r}")
    normalized = []
    for quaternion in (a, b):
        values = [_finite_number(value, "四元数分量") for value in quaternion]
        norm = math.sqrt(sum(value * value for value in values))
        if not math.isfinite(norm) or norm <= 1e-9:
            raise InvalidCommand("四元数模长必须为正有限数")
        normalized.append([value / norm for value in values])
    dot = sum(x * y for x, y in zip(*normalized))
    dot = min(1.0, max(-1.0, abs(dot)))
    return 2.0 * math.acos(dot)


def validate_pose_linear(current: dict | None, stage: dict, limits: dict | None = None) -> dict:
    """校验 move_pose_linear 的硬限制：位移 ≤0.15 m、姿态偏差 ≤0.60 rad。

    没有当前末端位姿时不能证明满足限制，直接拒绝，而不是“大概执行”。
    """

    lim = dict(DEFAULT_LIMITS)
    if limits:
        lim.update(limits)
    if not isinstance(current, dict):
        raise InvalidCommand("缺少当前末端位姿，无法校验小范围位移限制")
    pos = current.get("position")
    ori = current.get("orientation")
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3):
        raise InvalidCommand("当前末端位姿缺少 position")
    target = stage.get("pose") or {}
    args = {}
    for key in ("x", "y", "z"):
        if key not in target:
            raise InvalidCommand(f"pose_linear 阶段缺少 {key}")
        args[key] = _finite_number(target[key], key)
    orientation = target.get("orientation")
    if orientation is None:
        if not (isinstance(ori, (list, tuple)) and len(ori) == 4):
            raise InvalidCommand("目标姿态缺失且当前姿态不可用，无法执行 slerp")
        orientation = [float(v) for v in ori]
    if not (isinstance(orientation, (list, tuple)) and len(orientation) == 4):
        raise InvalidCommand("orientation 必须是 qx,qy,qz,qw")
    dist = math.dist([_finite_number(v, "当前末端位置") for v in pos],
                     [args["x"], args["y"], args["z"]])
    if dist > float(lim["pose_linear_max_distance_m"]) + 1e-9:
        raise InvalidCommand(
            f"目标距离 {dist:.3f} m 超过 pose_linear 的 {lim['pose_linear_max_distance_m']} m 上限，"
            "应改走可用的全局规划或分段并重新规划"
        )
    rot = quaternion_angle_rad(ori, orientation)
    if rot > float(lim["pose_linear_max_rotation_rad"]) + 1e-9:
        raise InvalidCommand(
            f"姿态偏差 {rot:.3f} rad 超过 pose_linear 的 {lim['pose_linear_max_rotation_rad']} rad 上限"
        )
    speed, note = clamp_speed(stage.get("speed_scale", lim["speed_scale_max"]), lim)
    args.update(
        {
            "arm": stage["arms"][0],
            "qx": float(orientation[0]),
            "qy": float(orientation[1]),
            "qz": float(orientation[2]),
            "qw": float(orientation[3]),
            "speed_scale": speed,
        }
    )
    return {"tool": "move_pose_linear", "arguments": args, "notes": [note] if note else []}


def compile_pose_global_stage(stage: dict, limits: dict | None = None) -> dict:
    """move_pose_global 只支持单臂：arms 必须恰好一条臂，否则拒绝。"""

    lim = dict(DEFAULT_LIMITS)
    if limits:
        lim.update(limits)
    arms = stage.get("arms") or []
    if len(arms) != 1 or arms[0] not in ("left", "right"):
        raise InvalidCommand("move_pose_global 只支持单臂，且不能用两次并发冒充双臂规划")
    pose = stage.get("pose") or {}
    need = ("x", "y", "z")
    if not all(k in pose for k in need):
        raise InvalidCommand("pose_global 阶段缺少 x/y/z")
    orientation = pose.get("orientation") or [0.0, 0.0, 0.0, 1.0]
    if len(orientation) != 4:
        raise InvalidCommand("orientation 必须是 qx,qy,qz,qw")
    norm = math.sqrt(sum(_finite_number(v, "四元数分量") ** 2 for v in orientation))
    if not math.isfinite(norm) or norm <= 1e-9:
        raise InvalidCommand("四元数模长为 0")
    speed, note = clamp_speed(stage.get("speed_scale", lim["speed_scale_max"]), lim)
    args = {
        "arm": arms[0],
        "x": _finite_number(pose["x"], "x"),
        "y": _finite_number(pose["y"], "y"),
        "z": _finite_number(pose["z"], "z"),
        "qx": float(orientation[0]) / norm,
        "qy": float(orientation[1]) / norm,
        "qz": float(orientation[2]) / norm,
        "qw": float(orientation[3]) / norm,
        "speed_scale": speed,
    }
    return {"tool": "move_pose_global", "arguments": args, "notes": [note] if note else []}


# --------------------------------------------------------------------------- 阶段编排


def prepare_stage_list(programs: list[dict], mode: str = "coordinated") -> list[dict]:
    """把多个任务的阶段程序合成一条唯一的目标流。

    coordinated：按“阶段序号对齐”，同一序号的 joint 阶段在双臂/资源互不相交时合并为一次
    联合关节目标；夹爪阶段仍是独立命令，按固定顺序等待完成。阶段数不一致时退化为串行。
    serial：一个任务的全部阶段完成后再做下一个，并在说明里写明降级原因。
    """

    if not programs:
        return []
    if mode not in ("coordinated", "serial"):
        raise ValueError(f"未知阶段编排模式: {mode!r}")

    tagged: list[list[dict]] = []
    for program in programs:
        stages = list(program.get("stages") or [])
        task_id = program["task_id"]
        tagged.append([dict(stage, task_ids=[task_id]) for stage in stages])

    if mode == "serial" or len(tagged) == 1:
        return _reindex([stage for stages in tagged for stage in stages])

    if len({len(stages) for stages in tagged}) != 1:
        flat = [stage for stages in tagged for stage in stages]
        for stage in flat:
            stage["notes"] = list(stage.get("notes") or []) + [
                "各任务阶段数不同，按串行降级执行"
            ]
        return _reindex(flat)

    merged: list[dict] = []
    for index in range(len(tagged[0])):
        column = [stages[index] for stages in tagged]
        if all(stage.get("kind") == "joint" for stage in column) and _can_merge(column):
            merged.append(_merge_joint_column(column))
        else:
            merged.extend(column)
    return _reindex(merged)


def _can_merge(column: list[dict]) -> bool:
    arms: list[str] = []
    for stage in column:
        stage_arms = stage.get("arms") or []
        if not stage_arms or any(arm not in ("left", "right") for arm in stage_arms):
            return False  # 单任务占 both 时不能与别的任务并行
        arms.extend(stage_arms)
    if len(arms) != len(set(arms)):
        return False
    resources: list[str] = []
    for stage in column:
        resources.extend(normalize_resources(stage.get("resources")))
    return len(resources) == len(set(resources))


def _merge_joint_column(column: list[dict]) -> dict:
    named: dict[str, float] = {}
    resources: list[str] = []
    task_ids: list[str] = []
    notes: list[str] = []
    sim_ms = 0
    timeout = 0.0
    for stage in column:
        named.update(stage["named"])
        resources.extend(normalize_resources(stage.get("resources")))
        task_ids.extend(stage["task_ids"])
        notes.extend(stage.get("notes") or [])
        sim_ms = max(sim_ms, int(stage.get("sim_duration_ms") or 0))
        timeout = max(timeout, float(stage.get("timeout_s") or 0.0))
    arms = sorted({arm for stage in column for arm in stage["arms"]})
    task_arms: dict[str, list[str]] = {}
    for stage in column:
        for task_id in stage["task_ids"]:
            task_arms[task_id] = list(stage["arms"])
    return {
        "name": "joint[" + "+".join(stage.get("name", "?") for stage in column) + "]",
        "kind": "joint",
        "arms": arms,
        "task_arms": task_arms,
        "named": named,
        "speed_scale": min(float(stage.get("speed_scale", 1.0)) for stage in column),
        "duration_s": None,
        "timeout_s": timeout,
        "sim_duration_ms": sim_ms,
        "resources": normalize_resources(resources),
        "expect": None,
        "task_ids": sorted(set(task_ids)),
        "notes": notes + ["双臂合并为一次联合关节目标，未并发第二条运动流"],
    }


def _reindex(stages: list[dict]) -> list[dict]:
    for index, stage in enumerate(stages):
        stage["index"] = index
        stage.setdefault("task_ids", [])
        stage.setdefault("resources", [])
        stage.setdefault("notes", [])
    return stages


# --------------------------------------------------------------------------- 提交与轮询


def reason_code(text: str) -> str:
    """把服务端 reason 文案映射成稳定错误码（文案仍完整保留在 detail）。"""

    low = (text or "").lower()
    if "confirm=true" in low or "requires confirm" in low or "not armed" in low:
        return NOT_ARMED
    if "planner" in low and "unavailable" in low:
        return PLAN_FAILED
    if "policy" in low and "joint channel" in low:
        return "POLICY_HOLDS_CHANNEL"
    if "realsense" in low or "real sense" in low:
        return "TOOL_UNSUPPORTED"
    if "no frame" in low:
        return "CAMERA_UNAVAILABLE"
    if "farther than" in low:
        return "MOVE_TOO_FAR"
    return STAGE_FAILED


def submit_joint_stage(transport, compiled: dict, stage: dict | None = None) -> dict:
    """提交一次联合关节目标；ok=true 只代表受理，不代表到达。"""

    return transport.call(compiled["tool"], dict(compiled["arguments"]), timeout_s=10.0, stage=stage)


def _parse_ee_arm(data: dict, arm: str) -> dict | None:
    arms = data.get("arms")
    if isinstance(arms, dict) and isinstance(arms.get(arm), dict):
        return arms[arm]
    if isinstance(data.get(arm), dict):
        return data[arm]
    return None


def get_current_ee(transport, arm: str, limits: dict | None = None) -> dict | None:
    """读取新鲜末端位姿；失败返回 None，由调用方拒绝而不是“大概执行”。"""

    result = transport.call("get_ee_state", {"arm": arm}, timeout_s=5.0)
    ok, data, _ = unwrap_tool_result(result)
    if not ok:
        return None
    entry = _parse_ee_arm(data, arm)
    if entry is None or not _fresh_feedback(entry, data, _completion_limits(limits)["motion_feedback_max_age_s"]):
        return None
    return entry


def _completion_limits(limits: dict | None = None) -> dict:
    result = {}
    for name in ("motion_feedback_max_age_s", "joint_completion_tolerance_rad",
                 "pose_completion_position_tolerance_m", "pose_completion_rotation_tolerance_rad"):
        value = _finite_number((limits or {}).get(name, DEFAULT_LIMITS[name]), name)
        if not math.isfinite(value) or value <= 0:
            raise InvalidCommand(f"{name} 必须是正有限数（软件完成判据）")
        result[name] = value
    return result


def _fresh_feedback(entry: dict, container: dict, max_age_s: float = 0.2) -> bool:
    # 与只读探测的 0.2 s 标准一致；缺少年龄不能作为新鲜证据。
    age = entry.get("age_s", container.get("age_s"))
    return (isinstance(age, (int, float)) and not isinstance(age, bool)
            and math.isfinite(age) and 0 <= age <= max_age_s)


def _motion_feedback(transport, stage: dict) -> dict:
    """用当前目标与实测位置核验到位，不复用上一条轨迹的 progress。"""
    kind = stage.get("kind")
    tool = "get_joint_state" if kind in JOINT_KINDS else "get_ee_state"
    args = {} if kind in JOINT_KINDS else {"arm": stage["arms"][0]}
    ok, data, message = unwrap_tool_result(transport.call(tool, args, timeout_s=5.0))
    if not ok:
        return {"state": "unknown", "error_code": "MOTION_FEEDBACK_MISSING",
                "detail": message, "progress": 0.0}
    try:
        lim = _completion_limits(stage.get("_completion_limits"))
        if kind in JOINT_KINDS:
            if not _fresh_feedback(data, data, lim["motion_feedback_max_age_s"]):
                raise ValueError("关节反馈过旧或缺少 age_s")
            names, positions = data.get("names"), data.get("positions")
            if names is None and positions is None and isinstance(data.get("joints"), dict):
                # 官方原始载荷；统一网关也可以把它补成 names/positions。
                if not all(isinstance(value, dict) for value in data["joints"].values()):
                    raise ValueError("关节映射中包含非法项")
                names = list(data["joints"])
                positions = [data["joints"][name].get("position") for name in names]
            if not isinstance(names, (list, tuple)) or not isinstance(positions, (list, tuple)):
                raise ValueError("关节反馈缺少 names/positions")
            if len(names) != len(positions) or len(set(names)) != len(names):
                raise ValueError("关节反馈维度不一致或关节名称重复")
            measured = dict(zip(names, positions))
            target = stage.get("named") or {}
            if not target or any(name not in measured for name in target):
                raise ValueError("反馈缺少目标关节")
            errors = [abs(float(measured[name]) - float(value)) for name, value in target.items()]
            # 软件到位判据，不修改控制器的硬件限位、增益或速度。
            tolerance = lim["joint_completion_tolerance_rad"]
            reached = all(math.isfinite(value) and value <= tolerance for value in errors)
            if not all(math.isfinite(value) for value in errors):
                raise ValueError("关节反馈包含非有限数")
            detail = f"实测最大关节误差 {max(errors):.6f} rad（软件容差 {tolerance}）"
        else:
            entry = _parse_ee_arm(data, stage["arms"][0])
            if entry is None or not _fresh_feedback(entry, data, lim["motion_feedback_max_age_s"]):
                raise ValueError("末端反馈过旧或缺少 age_s")
            target = stage.get("_completion_pose") or stage.get("pose") or {}
            position = entry.get("position")
            if not isinstance(position, (list, tuple)) or len(position) != 3:
                raise ValueError("末端反馈缺少三维 position")
            errors = [float(position[i]) - float(target[key])
                      for i, key in enumerate(("x", "y", "z"))]
            if not all(math.isfinite(value) for value in errors):
                raise ValueError("末端反馈包含非有限数")
            distance = math.sqrt(sum(value * value for value in errors))
            orientation = target.get("orientation")
            if orientation is None:
                raise ValueError("缺少当前阶段的目标姿态，不能确认到位")
            measured_orientation = entry.get("orientation")
            normalized = []
            for quaternion in (measured_orientation, orientation):
                if not isinstance(quaternion, (list, tuple)) or len(quaternion) != 4:
                    raise ValueError("末端姿态必须包含四个有限数")
                values = [float(value) for value in quaternion]
                norm = math.sqrt(sum(value * value for value in values))
                if not all(math.isfinite(value) for value in values) or norm <= 1e-9:
                    raise ValueError("末端姿态非有限数或模长为零")
                normalized.append([value / norm for value in values])
            angle = quaternion_angle_rad(*normalized)
            if not math.isfinite(angle):
                raise ValueError("末端姿态非法")
            reached = (distance <= lim["pose_completion_position_tolerance_m"]
                       and angle <= lim["pose_completion_rotation_tolerance_rad"])
            detail = f"实测末端误差 {distance:.6f} m / {angle:.6f} rad"
    except (TypeError, ValueError, KeyError, InvalidCommand) as exc:
        return {"state": "unknown", "error_code": "MOTION_FEEDBACK_INVALID",
                "detail": str(exc), "progress": 0.0}
    return {"state": "completed" if reached else "running", "error_code": None,
            "detail": detail, "progress": 1.0 if reached else 0.0}


def _motion_state(transport, stage: dict, clock, deadline_ms: int, should_stop) -> dict:
    probe = getattr(transport, "submission_state", None)
    if callable(probe):
        info = probe() or {}
        if info.get("state") == "rejected":
            reason = str(info.get("reason") or "目标被服务端拒绝")
            return {"state": "failed", "error_code": reason_code(reason), "detail": reason,
                    "progress": 0.0}
    result = transport.call("get_status", {}, timeout_s=5.0)
    ok, data, message = unwrap_tool_result(result)
    if not ok:
        return {"state": "unknown", "error_code": NOT_CONNECTED, "detail": message, "progress": 0.0}
    status = data.get("status") if isinstance(data.get("status"), dict) else data
    if status.get("stopped"):
        return {"state": "cancelled", "error_code": STOPPED, "detail": "服务端报告已停止",
                "progress": 0.0}
    downstream = status.get("downstream") or {}
    if (status.get("armed") is not True or downstream.get("available") is not True
            or downstream.get("authorized") is not True
            or downstream.get("state") != "RUNNING"):
        return {"state": "unknown", "error_code": "MOTION_NOT_TRACKING",
                "detail": "当前 arm/下游运行或授权证据不足，禁止继续派发目标",
                "progress": 0.0}
    if "active_source" in downstream and not downstream["active_source"]:
        return {"state": "unknown", "error_code": "MOTION_NOT_TRACKING",
                "detail": "下游没有活动命令源", "progress": 0.0}
    planning = status.get("planning") or {}
    if isinstance(planning, dict) and planning:
        return {"state": "running", "error_code": None, "detail": "规划中（旧轨迹已冻结）",
                "progress": 0.0}
    error = status.get("last_plan_error")
    if error:
        return {"state": "failed", "error_code": PLAN_FAILED, "detail": str(error), "progress": 0.0}
    return _motion_feedback(transport, stage)


def _gripper_entry(transport, arm: str) -> tuple[dict | None, str]:
    result = transport.call("get_gripper_state", {}, timeout_s=5.0)
    ok, data, message = unwrap_tool_result(result)
    if not ok:
        return None, message
    command = data.get("command")
    if isinstance(command, dict) and isinstance(command.get(arm), dict):
        return command[arm], ""
    grippers = data.get("grippers")
    if isinstance(grippers, dict) and isinstance(grippers.get(arm), dict):
        return grippers[arm], ""
    return None, "夹爪状态缺少该臂字段"


def _gripper_state(transport, stage: dict, clock, deadline_ms: int, should_stop) -> dict:
    arm = stage["arms"][0]
    entry, message = _gripper_entry(transport, arm)
    if entry is None:
        return {"state": "unknown", "error_code": GRIPPER_STALE, "detail": message, "progress": 0.0}
    phase = str(entry.get("phase") or "")
    expect = {"phase": ["contact"], "held": True} if stage.get("kind") == "gripper_close" else {
        "phase": ["done"], "held": False}
    expect.update(stage.get("expect") or {})
    evidence = {
        "phase": phase,
        "held": entry.get("held"),
        "contact_gap_m": entry.get("contact_gap_m"),
        "opening_m": entry.get("opening_m", entry.get("measured_m")),
        "aborted": entry.get("aborted"),
    }
    if phase in ("no_feedback", "stale_feedback"):
        return {"state": "unknown", "error_code": GRIPPER_STALE,
                "detail": f"夹爪反馈异常（{phase}）：先查链路，禁止循环重试闭合",
                "progress": 0.0, "evidence": evidence}
    if phase == "aborted":
        return {"state": "failed", "error_code": GRASP_ABORTED,
                "detail": f"夹爪护栏触发: {entry.get('aborted')}", "progress": 0.0,
                "evidence": evidence}
    if phase not in ("contact", "done", "aborted", "no_feedback", "stale_feedback"):
        return {"state": "running", "error_code": None, "detail": "夹爪斜坡进行中",
                "progress": 0.0, "evidence": evidence}
    want_phases = tuple(expect.get("phase") or ())
    if want_phases and phase not in want_phases:
        if phase == "contact" and "contact" not in want_phases:
            code = RELEASE_INCOMPLETE if stage.get("kind") == "gripper_open" else STAGE_FAILED
            return {"state": "failed", "error_code": code,
                    "detail": f"期望 phase={want_phases}，实际 contact（可能有阻碍或未到位）",
                    "progress": 0.0, "evidence": evidence}
        if phase == "done" and "done" not in want_phases:
            return {"state": "failed", "error_code": GRASP_EMPTY,
                    "detail": "close_gripper 到达目标开度但未接触：空夹或未夹到物料",
                    "progress": 0.0, "evidence": evidence}
        return {"state": "running", "error_code": None,
                "detail": f"等待夹爪 phase（当前 {phase}）", "progress": 0.0,
                "evidence": evidence}
    want_held = expect.get("held")
    if want_held is True and entry.get("held") is not True:
        return {"state": "running", "error_code": None, "detail": "等待 held 判定",
                "progress": 0.0, "evidence": evidence}
    if want_held is False and entry.get("held") is not False:
        return {"state": "running", "error_code": None, "detail": "等待夹爪松开",
                "progress": 0.0, "evidence": evidence}
    return {"state": "completed", "error_code": None,
            "detail": f"夹爪阶段完成（phase={phase}, held={entry.get('held')}）",
            "progress": 1.0, "evidence": evidence}


def poll_stage(transport, clock, stage: dict, started_ms: int, should_stop=None) -> dict:
    """轮询当前阶段直到完成、失败、未知或超时。

    只看“受理返回”或旧 progress=1 都不算完成：这里核对当前授权、规划状态、
    新鲜实测目标误差及夹爪反馈。
    """

    timeout_s = float(stage.get("timeout_s") or 20.0)
    deadline = int(started_ms + timeout_s * 1000)
    poll_ms = int(stage.get("poll_ms") or 100)
    kind = stage.get("kind")
    while True:
        if should_stop is not None and should_stop():
            return {"state": "cancelled", "error_code": STOPPED, "detail": "收到停止请求",
                    "progress": 0.0}
        if int(clock.now_ms()) > deadline:
            return {"state": "unknown", "error_code": STAGE_TIMEOUT,
                    "detail": f"超过 timeout_s={timeout_s} 仍未能确认完成，状态未知",
                    "progress": 0.0}
        if kind in JOINT_KINDS or kind in POSE_KINDS:
            current = _motion_state(transport, stage, clock, deadline, should_stop)
        elif kind in GRIPPER_KINDS:
            current = _gripper_state(transport, stage, clock, deadline, should_stop)
        elif kind == "sleep":
            clock.sleep_ms(int(stage.get("sim_duration_ms") or stage.get("wait_ms") or 0))
            return {"state": "completed", "error_code": None, "detail": "等待结束",
                    "progress": 1.0}
        elif kind == "hold":
            return {"state": "completed", "error_code": None, "detail": "已请求 hold",
                    "progress": 1.0}
        else:
            return {"state": "failed", "error_code": STAGE_FAILED,
                    "detail": f"未知阶段类型 {kind!r}", "progress": 0.0}
        if current["state"] in ("completed", "failed", "unknown", "cancelled"):
            return current
        clock.sleep_ms(poll_ms)
        if should_stop is not None and should_stop():
            return {"state": "cancelled", "error_code": STOPPED, "detail": "收到停止请求",
                    "progress": 0.0}
        # 注入时钟（ManualClock）如果没人推进，虚拟时间永远不到 deadline：
        # 必须显式退出，否则工作线程会静默死循环。
        if getattr(clock, "last_timeout", False):
            return {"state": "unknown", "error_code": STAGE_TIMEOUT,
                    "detail": "注入时钟未被推进：无法确认阶段完成（不是设备超时，也不是成功）",
                    "progress": 0.0}


def validate_stage_timing(stage):
    for key in ("timeout_s", "poll_ms"):
        if key in stage and _finite_number(stage[key], key) <= 0:
            raise InvalidCommand(key + " 必须为有限正数")
    if "poll_ms" in stage and int(_finite_number(stage["poll_ms"], "poll_ms")) < 1:
        raise InvalidCommand("poll_ms不能小于1毫秒")
    if "wait_ms" in stage and _finite_number(stage["wait_ms"], "wait_ms") < 0:
        raise InvalidCommand("wait_ms 不能为负")


def validate_stage_static(stage, limits=None):
    """Validate the whole skill before submitting its first motor target."""
    validate_stage_timing(stage)
    kind = stage.get("kind")
    if kind in JOINT_KINDS:
        compile_joint_stage(stage, limits)
    elif kind == "pose_global":
        compile_pose_global_stage(stage, limits)
    elif kind == "pose_linear":
        arms = stage.get("arms") or []
        if len(arms) != 1 or arms[0] not in ("left", "right"):
            raise InvalidCommand("pose_linear必须指定单臂")
        pose = stage.get("pose") or {}
        for key in ("x", "y", "z"):
            if key not in pose:
                raise InvalidCommand("pose_linear缺少坐标: " + key)
            _finite_number(pose[key], key)
        if pose.get("orientation") is not None:
            quaternion_angle_rad(pose["orientation"], [0, 0, 0, 1])
        lim = dict(DEFAULT_LIMITS); lim.update(limits or {})
        clamp_speed(stage.get("speed_scale", lim["speed_scale_max"]), lim)
    elif kind in GRIPPER_KINDS:
        if stage.get("arms") not in (["left"], ["right"]):
            raise InvalidCommand("夹爪阶段必须指定单臂")
        key = "opening_m" if kind == "gripper_set" else "min_opening_m"
        if kind != "gripper_open":
            value = _finite_number(stage.get(key, 0.0 if kind == "gripper_close" else None), key)
            if not 0 <= value <= GRIPPER_TRAVEL_M:
                raise InvalidCommand(key + "超出夹爪行程")
    elif kind not in PASSIVE_KINDS:
        raise InvalidCommand("未知阶段类型: " + str(kind))


def execute_stage(transport, clock, stage: dict, limits: dict | None = None,
                  should_stop=None) -> dict:
    """提交并等待一个阶段；返回该阶段的最终状态。"""

    validate_stage_timing(stage)
    kind = stage.get("kind")
    notes = list(stage.get("notes") or [])
    if kind in JOINT_KINDS + POSE_KINDS:
        stage = dict(stage, _completion_limits=_completion_limits(limits))
    if kind == "joint":
        compiled = compile_joint_stage(stage, limits)
        notes.extend(compiled["notes"])
    elif kind == "pose_linear":
        arm = (stage.get("arms") or [None])[0]
        current = get_current_ee(transport, arm, limits) if arm else None
        compiled = validate_pose_linear(current, stage, limits)
        notes.extend(compiled["notes"])
    elif kind == "pose_global":
        compiled = compile_pose_global_stage(stage, limits)
        notes.extend(compiled["notes"])
    elif kind in ("gripper_open", "gripper_close", "gripper_set"):
        arm = (stage.get("arms") or [None])[0]
        if arm not in ("left", "right"):
            raise InvalidCommand("夹爪阶段必须指定单臂 left/right")
        arguments = {"arm": arm}
        if kind == "gripper_close":
            # 指南示例是 min_opening_m: 0.0；不能默认发负数（真机会拒绝/行为未定义）。
            match = 0.0
            if stage.get("min_opening_m") is not None:
                match = _finite_number(stage["min_opening_m"], "min_opening_m")
            if match < 0:
                raise InvalidCommand("min_opening_m 不能为负（单位米，0 表示闭合）")
            arguments["min_opening_m"] = match
            tool = "close_gripper"
        elif kind == "gripper_open":
            tool = "open_gripper"
        else:
            if stage.get("opening_m") is None:
                raise InvalidCommand("gripper_set 阶段缺少 opening_m")
            arguments["opening_m"] = _finite_number(stage["opening_m"], "opening_m")
            tool = "set_gripper"
        compiled = {"tool": tool, "arguments": arguments, "notes": []}
    elif kind == "hold":
        compiled = {"tool": "hold", "arguments": {}, "notes": []}
    elif kind == "sleep":
        return poll_stage(transport, clock, stage, clock.now_ms(), should_stop)
    else:
        raise InvalidCommand(f"未知阶段类型 {kind!r}")

    started_ms = clock.now_ms()
    if should_stop is not None and should_stop():
        return {"state": "cancelled", "error_code": STOPPED,
                "detail": "停止请求已锁定，未提交本阶段目标", "progress": 0.0}
    if kind in POSE_KINDS:
        args = compiled["arguments"]
        stage = dict(stage, _completion_pose={
            "x": args["x"], "y": args["y"], "z": args["z"],
            "orientation": [args[key] for key in ("qx", "qy", "qz", "qw")]})
    result = transport.call(compiled["tool"], dict(compiled["arguments"]),
                            timeout_s=10.0, stage=stage)
    ok, _data, message = unwrap_tool_result(result)
    if not ok:
        # 超时/断连/协议错误发生时，目标可能已被服务端受理；只有明确拒绝才是 failed。
        payload = result.get("data") if isinstance(result, dict) else None
        error = result.get("error") if isinstance(result, dict) else None
        rejected = (isinstance(payload, dict) and payload.get("ok") is False) or (
            isinstance(error, dict) and error.get("kind") == "tool_rejected")
        return {"state": "failed" if rejected else "unknown",
                "error_code": reason_code(message), "detail": message,
                "progress": 0.0, "notes": notes}
    outcome = poll_stage(transport, clock, stage, started_ms, should_stop)
    outcome["notes"] = list(outcome.get("notes") or []) + notes
    return outcome


class StageRunner:
    """按唯一目标流执行阶段序列，并把结果逐任务归并。

    一个批次里只使用这一条流：某阶段失败时，受影响任务按实际证据报告（failed/unknown），
    不启动第二条独立运动流补救；状态未知时冻结整个唯一目标流，禁止后续阶段覆盖在途目标。
    """

    TERMINAL = ("completed", "failed", "unknown", "cancelled")

    def __init__(self, transport, clock, limits: dict | None = None, poll_ms: int = 100):
        self._transport = transport
        self._clock = clock
        self._limits = dict(DEFAULT_LIMITS)
        if limits:
            self._limits.update(limits)
        self._poll_ms = poll_ms

    def run(self, stages: list[dict], task_ids: list[str], should_stop=None,
            on_event=None) -> dict:
        task_results = {
            task_id: {"task_id": task_id, "state": "running", "error_code": None,
                      "detail": "已进入执行队列"}
            for task_id in task_ids
        }
        dead = set()
        executed: list[dict] = []
        for stage in stages:
            affected = [t for t in stage.get("task_ids", []) if t not in dead]
            if not affected:
                continue
            if should_stop is not None and should_stop():
                for task_id in task_ids:
                    if task_id not in dead:
                        dead.add(task_id)
                        task_results[task_id].update(
                            {"state": "cancelled", "error_code": STOPPED,
                             "detail": "收到停止请求，未完成的阶段不再提交"}
                        )
                break
            stage_for_run = stage
            all_task_ids = list(stage.get("task_ids") or [])
            if (len(affected) < len(all_task_ids) and stage.get("kind") == "joint"
                    and stage.get("task_arms")):
                # 合并阶段里有任务已失败：只保留仍存活任务那条臂的关节，绝不带着已死任务的臂继续动。
                arms = {arm for task_id in affected for arm in stage["task_arms"].get(task_id, [])}
                named = {name: value for name, value in stage["named"].items()
                         if joint_prefix_arm(name) in arms}
                if not named:
                    continue
                stage_for_run = dict(stage, named=named, arms=sorted(arms),
                                     name=str(stage.get("name")) + "(仅剩余任务)")
            try:
                outcome = execute_stage(self._transport, self._clock, stage_for_run, self._limits,
                                        should_stop)
            except InvalidCommand as exc:
                outcome = {"state": "failed", "error_code": exc.code, "detail": str(exc),
                           "progress": 0.0}
            executed.append(
                {"index": stage.get("index"), "name": stage.get("name"),
                 "kind": stage.get("kind"), "task_ids": affected,
                 "state": outcome.get("state"), "error_code": outcome.get("error_code"),
                 "detail": outcome.get("detail"), "notes": outcome.get("notes") or []}
            )
            if on_event is not None:
                on_event(executed[-1])
            if outcome.get("state") in ("failed", "unknown", "cancelled"):
                for task_id in affected:
                    dead.add(task_id)
                    task_results[task_id].update(
                        {"state": outcome.get("state"), "error_code": outcome.get("error_code"),
                         "detail": outcome.get("detail")}
                    )
                if outcome.get("state") in ("unknown", "cancelled"):
                    for task_id in task_ids:
                        if task_id not in dead:
                            dead.add(task_id)
                            task_results[task_id].update(
                                state=outcome["state"],
                                error_code=("MOTION_CHANNEL_BLOCKED"
                                            if outcome["state"] == "unknown" else STOPPED),
                                detail="前序阶段未知或已取消，后续阶段未提交")
                    break
        for task_id, record in task_results.items():
            if record["state"] == "running":
                record["state"] = "completed"
                record["detail"] = "全部控制阶段完成（不代表物品或组装已核验）"
        states = [record["state"] for record in task_results.values()]
        if not states:
            batch_state = "failed"
        elif all(state == "completed" for state in states):
            batch_state = "completed"
        elif any(state in ("unknown", "failed", "cancelled") for state in states):
            batch_state = "unknown" if "unknown" in states else "failed"
            if all(state == "cancelled" for state in states):
                batch_state = "cancelled"
        else:
            batch_state = "running"
        return {"state": batch_state, "task_results": task_results,
                "stages": executed, "notes": []}
