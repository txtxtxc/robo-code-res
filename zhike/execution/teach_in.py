"""把现场录到的关节值（teach-in 记录）转换成可加载的动作包 profile。

为什么需要：装机当天用 `ros2 topic echo /joint_states` 或 studio 读数抄下来的 16 维，
直接手改 JSON 容易漏括号、写错关节名。这里给出固定记录格式 + 校验 + 生成器，
生成后仍是普通 profile（白名单、阶段、占位符全部复用现有执行链）。

安全默认：生成的包永远是 `simulated=true / validated=false`；
只有显式 `--real --evidence "..."` 才改成真机可用，并把证据写进 notes。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Any

from .coordinated_motion import JOINT_NAMES
from .errors import ConfigError

SKILLS = ("deliver", "cap_bottle")
GRIPPER_ACTIONS = ("open", "close", "set")
GRIPPER_MAX_OPENING_M = 0.047


def _finite(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} 必须是数字，收到 {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"{where} 必须是有限数")
    return number


def build_profile(record: dict, real: bool = False, evidence: str | None = None) -> dict:
    """把 teach-in 记录编译成 profile；参数不合法一律 ConfigError。"""

    if not isinstance(record, dict):
        raise ConfigError("teach-in 记录必须是 JSON 对象")
    profile_id = record.get("profile_id")
    if not isinstance(profile_id, str) or not profile_id:
        raise ConfigError("缺少 profile_id")
    skill = record.get("skill")
    if skill not in SKILLS:
        raise ConfigError(f"skill 必须是 {SKILLS} 之一，收到 {skill!r}")
    steps = record.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ConfigError("steps 必须是非空列表")

    stages: list[dict] = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ConfigError(f"第 {index} 步必须是对象")
        name = step.get("name") or f"step{index}"
        has_joint = "joints" in step
        has_gripper = "gripper" in step
        if has_joint == has_gripper:
            raise ConfigError(f"{name}: joints 与 gripper 必须二选一")
        speed = _finite(step.get("speed_scale", 0.1), f"{name}.speed_scale")
        if not 0.05 <= speed <= 1.0:
            raise ConfigError(f"{name}.speed_scale 超出 0.05–1.0")
        timeout = _finite(step.get("timeout_s", 8), f"{name}.timeout_s")
        if timeout <= 0:
            raise ConfigError(f"{name}.timeout_s 必须为正")

        if has_joint:
            joints = step["joints"]
            if not isinstance(joints, dict) or not joints:
                raise ConfigError(f"{name}.joints 必须是非空对象")
            named: dict[str, float] = {}
            for joint, value in joints.items():
                if joint not in JOINT_NAMES:
                    raise ConfigError(
                        f"{name}: 未知关节 {joint!r}（只接受白名单 14 个关节名）")
                number = _finite(value, f"{name}.{joint}")
                if abs(number) > math.pi * 2:
                    raise ConfigError(f"{name}.{joint} 超出 ±2π，疑似单位或符号错误")
                named[joint] = number
            stages.append({
                "name": name,
                "kind": "joint",
                "arms": ["{arm}"],
                "named": named,
                "speed_scale": speed,
                "timeout_s": timeout,
                "sim_duration_ms": 100,
                "resources": ["arm:{arm}"],
            })
            continue

        gripper = step["gripper"]
        if not isinstance(gripper, dict):
            raise ConfigError(f"{name}.gripper 必须是对象")
        action = gripper.get("action")
        if action not in GRIPPER_ACTIONS:
            raise ConfigError(f"{name}: gripper.action 必须是 {GRIPPER_ACTIONS}")
        stage: dict[str, Any] = {
            "name": name,
            "kind": f"gripper_{action}",
            "arms": ["{arm}"],
            "timeout_s": timeout,
            "sim_duration_ms": 100,
            "resources": ["arm:{arm}"],
        }
        if action == "set":
            opening = _finite(gripper.get("opening_m", None), f"{name}.opening_m")
            if not 0.0 <= opening <= GRIPPER_MAX_OPENING_M:
                raise ConfigError(
                    f"{name}.opening_m 超出 0–{GRIPPER_MAX_OPENING_M} m（单指位移）")
            stage["opening_m"] = opening
        if action == "close" and gripper.get("min_opening_m") is not None:
            minimum = _finite(gripper["min_opening_m"], f"{name}.min_opening_m")
            if minimum < 0:
                raise ConfigError(f"{name}.min_opening_m 不能为负")
            stage["min_opening_m"] = minimum
        stages.append(stage)

    notes = list(record.get("notes") or [])
    notes.append("由 teach_in 从现场记录生成；关节值来自实际示教/读数")
    if real:
        if not evidence or not evidence.strip():
            raise ConfigError("--real 必须同时给出 --evidence，写清验证时间与方式")
        validated, simulated = True, False
        notes.append(f"真机验证证据：{evidence.strip()}")
    else:
        validated, simulated = False, True
        notes.append("占位/示教生成，真机验证前保持 simulated=true、validated=false")

    profile = {
        "profile_id": profile_id,
        "skill": skill,
        "protocol_version": record.get("protocol_version", "1.1"),
        "validated": validated,
        "simulated": simulated,
        "applies_to": dict(record.get("applies_to") or {}),
        "default_arm": record.get("default_arm", "left"),
        "requires": dict(record.get("requires") or {"routes": True, "calibration": True}),
        "stages": stages,
        "notes": notes,
    }
    return profile


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="teach_in",
                                     description="把现场关节记录转换成动作包 profile")
    parser.add_argument("--record", required=True, help="teach-in 记录 JSON")
    parser.add_argument("--out", required=True, help="输出 profile JSON")
    parser.add_argument("--real", action="store_true",
                        help="标记为真机已验证（必须同时给 --evidence）")
    parser.add_argument("--evidence", default=None, help="真机验证证据（时间/方式/结果）")
    args = parser.parse_args(argv)
    try:
        with open(args.record, "r", encoding="utf-8") as handle:
            record = json.load(handle)
        profile = build_profile(record, real=args.real, evidence=args.evidence)
    except (OSError, json.JSONDecodeError, ConfigError) as exc:
        print(f"生成失败：{exc}", file=sys.stderr)
        return 2
    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(profile, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    mode = "真机已验证" if profile["validated"] else "mock-only（待真机验证）"
    print(f"已生成 {args.out}：{len(profile['stages'])} 个阶段，{mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
