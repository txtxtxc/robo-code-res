"""技能白名单、前置条件与执行请求编译（只读白名单，不接受模型生成的动作）。

要点：
- 动作只能引用配置白名单里的 skill profile；不接受模型生成的程序、路径或关节角。
- 前置条件不满足就明确报错（SKILL_PROFILE_UNVALIDATED / CALIBRATION_MISSING / PRECONDITION_UNMET），
  不用“大概执行”掩盖。
- mock profile 标 simulated=true，只允许在 mode=mock 下使用；真机缺口不会被模拟配置遮住。
"""

from __future__ import annotations

import json
import os
from typing import Any

from . import coordinated_motion as cm
from .errors import (
    CalibrationMissing,
    CapabilityUnsupported,
    ConfigError,
    InvalidCommand,
    SkillError,
    SkillProfileUnknown,
    SkillProfileUnvalidated,
)
from .resources import normalize_resources

PROFILE_REQUIRED_KEYS = ("profile_id", "skill", "stages")
SUPPORTED_SKILLS = ("deliver", "cap_bottle")
PLACEHOLDERS = ("{arm}", "{source_id}", "{drop_id}", "{target_id}", "{item_id}")


def _registry_entry(profile_id: str, config: dict) -> Any:
    registry = (config.get("skills") or {}).get("profiles", config.get("skill_profiles"))
    if registry is None:
        return None
    if isinstance(registry, dict):
        return registry.get(profile_id)
    if isinstance(registry, (list, tuple)):
        for entry in registry:
            if isinstance(entry, str) and entry == profile_id:
                return entry
            if isinstance(entry, dict) and entry.get("profile_id") == profile_id:
                return entry
        return None
    raise ConfigError("skill_profiles 必须是 dict 或 list")


def load_skill_profile(profile_id: str, config: dict) -> dict:
    """按白名单加载技能 profile；不在白名单内一律拒绝。"""

    if not isinstance(profile_id, str) or not profile_id:
        raise InvalidCommand("skill_profile 必须是非空字符串")
    entry = _registry_entry(profile_id, config)
    if entry is None:
        raise SkillProfileUnknown(
            f"skill_profile {profile_id!r} 不在配置白名单内（skills.profiles）"
        )
    if isinstance(entry, dict):
        profile = json.loads(json.dumps(entry))  # 深拷贝，避免调用方修改注册表
    else:
        path = _resolve_profile_path(entry, config)
        if not os.path.isfile(path):
            raise SkillProfileUnknown(f"skill_profile 文件不存在: {path}")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                profile = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"skill_profile 文件不是合法 JSON: {path}: {exc}") from exc
    for key in PROFILE_REQUIRED_KEYS:
        if key not in profile:
            raise ConfigError(f"skill_profile 缺少必填键 {key}: {profile_id}")
    if profile["profile_id"] != profile_id:
        raise ConfigError(
            f"skill_profile 内部 id={profile['profile_id']!r} 与注册名 {profile_id!r} 不一致"
        )
    if profile.get("skill") not in SUPPORTED_SKILLS:
        raise ConfigError(f"未知 skill 类型: {profile.get('skill')!r}")
    if not isinstance(profile.get("stages"), list) or not profile["stages"]:
        raise ConfigError(f"skill_profile 没有任何阶段: {profile_id}")
    return profile


def _resolve_profile_path(entry: str, config: dict) -> str:
    name = entry.strip()
    if os.path.isabs(name):
        return name  # 配置显式给出的绝对路径，仍要求在白名单里
    base = (config.get("skills") or {}).get("dir") or config.get("skills_dir")
    if not base:
        raise ConfigError("配置缺少 skills.dir，无法解析 skill_profile 路径")
    if ".." in name.replace("\\", "/").split("/"):
        raise ConfigError(f"skill_profile 路径不允许包含 ..: {entry!r}")
    if not name.endswith(".json"):
        name += ".json"
    direct = os.path.join(base, name)
    if os.path.isfile(direct) or os.path.isabs(base):
        return direct
    # 相对路径不依赖当前工作目录：再按包位置（<repo>/zhike/execution/skills.py）解析一次
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(os.path.dirname(here))
    candidate = os.path.join(repo, base, name)
    return candidate if os.path.isfile(candidate) else direct


def profile_validation_record(profile: dict) -> dict:
    """给 txc/答辩用的 profile 验证记录。"""

    return {
        "profile_id": profile["profile_id"],
        "skill": profile["skill"],
        "validated": bool(profile.get("validated")),
        "simulated": bool(profile.get("simulated")),
        "stage_count": len(profile.get("stages") or []),
        "requires": dict(profile.get("requires") or {}),
        "notes": list(profile.get("notes") or []),
    }


def resolve_arm(task: dict, profile: dict, config: dict) -> str:
    arm = task.get("arm") or "auto"
    if arm in ("left", "right", "both"):
        return arm
    if arm != "auto":
        raise InvalidCommand(f"未知 arm: {arm!r}")
    fallback = profile.get("default_arm") or (config.get("execution") or {}).get("default_arm")
    if fallback in ("left", "right", "both"):
        return fallback
    raise InvalidCommand("arm=auto 且没有可用的默认臂配置，拒绝猜测左右臂")


def _render_value(value: Any, ctx: dict, poses: dict) -> Any:
    if isinstance(value, str):
        for key, replacement in ctx.items():
            if replacement is None:
                continue
            token = "{" + key + "}"
            if value == token:
                return replacement
            if token in value:
                value = value.replace(token, str(replacement))
        return value
    if isinstance(value, dict):
        if "pose_ref" in value:
            ref = value["pose_ref"]
            if ref not in poses:
                raise CalibrationMissing(
                    f"pose_ref {ref!r} 在配置 poses 中不存在，未标定不能生成可执行三维目标"
                )
            resolved = poses[ref]
            if not isinstance(resolved, dict):
                raise CalibrationMissing(f"pose_ref {ref!r} 的配置不是对象")
            return _render_value(dict(resolved), ctx, poses)
        rendered = {}
        for key, item in value.items():
            new_key = _render_value(key, ctx, poses) if isinstance(key, str) else key
            rendered[new_key] = _render_value(item, ctx, poses)
        return rendered
    if isinstance(value, list):
        return [_render_value(item, ctx, poses) for item in value]
    return value


def render_stage(template: dict, ctx: dict, config: dict) -> dict:
    """把 profile 阶段模板渲染成可编译阶段；占位符与 pose_ref 都在这里解析。"""

    poses = (config.get("poses") or {})
    stage: dict[str, Any] = {}
    for key, value in template.items():
        stage[key] = _render_value(value, ctx, poses)
    arms = stage.get("arms") or []
    if isinstance(arms, str):
        arms = [arms]
    stage["arms"] = [arm for arm in arms if arm]
    if stage.get("kind") == "joint":
        named = stage.get("named")
        if not isinstance(named, dict) or not named:
            raise InvalidCommand("joint 阶段渲染后缺少 named")
    resources = normalize_resources(stage.get("resources") or [])
    stage["resources"] = resources
    stage.setdefault("speed_scale", (config.get("limits") or {}).get("first_power_on_speed_scale_max", 0.2))
    stage.setdefault("timeout_s", 20.0)
    return stage


def _route_matches(route: dict, task: dict, arm: str) -> bool:
    task_item = task.get("item_id")
    if task_item is not None and route.get("item_id") not in (None, task_item):
        return False
    # 1.1 TaskStep 本身不带 item_id（品类在计划条目里）：此时只按料位/交付位/臂匹配，
    # 并在注释中保留“品类身份仍需计划层核对”的事实。
    if route.get("source_id") not in (None, task.get("source_id")):
        return False
    if route.get("drop_id") not in (None, task.get("drop_id")):
        return False
    arms = route.get("arms") or []
    if not arms:
        return False
    if arm == "both":
        return "both" in arms or ("left" in arms and "right" in arms)
    return arm in arms or "both" in arms


def find_route(capabilities: dict, task: dict, arm: str) -> dict | None:
    for route in capabilities.get("routes") or []:
        if _route_matches(route, task, arm):
            return route
    return None


# --------------------------------------------------------------------------- 前置条件


def validate_preconditions(task: dict, profile: dict, capabilities: dict, config: dict,
                           mode: str = "mock") -> dict:
    """检查 profile 与任务的前置条件；返回解析后的 arm 等上下文，不满足就抛错。"""

    arm = resolve_arm(task, profile, config)
    simulated = bool(profile.get("simulated"))
    if simulated and mode != "mock":
        raise SkillProfileUnvalidated(
            f"{profile['profile_id']} 是模拟 profile（simulated=true），不能用于 mode={mode}"
        )
    if not profile.get("validated") and mode != "mock":
        raise SkillProfileUnvalidated(
            f"{profile['profile_id']} 尚未通过真机验证（validated=false），能力未验证前不得启用"
        )

    requires = dict(profile.get("requires") or {})
    applies = (profile.get("applies_to") or {})
    action = task.get("action") or "transfer_one"
    action_whitelist = applies.get("actions")
    if action_whitelist and action not in action_whitelist:
        raise SkillError(
            f"profile {profile['profile_id']} 适用动作 {action_whitelist}，收到 {action!r}"
        )
    supported = capabilities.get("supported_actions") or []
    if action not in supported:
        raise CapabilityUnsupported(f"当前能力清单不支持动作 {action!r}")

    for flag in requires.get("capability_flags") or []:
        if not capabilities.get(flag):
            raise CapabilityUnsupported(f"能力 {flag}=false，profile {profile['profile_id']} 不可用")

    # 先校验任务自身字段是否完整，再谈路线；缺 drop_id 是任务问题，不是路线问题。
    skill = profile["skill"]
    if skill == "deliver":
        if not task.get("source_id"):
            raise SkillError("取放任务缺少 source_id")
        if not task.get("drop_id"):
            raise SkillError("取放任务缺少 drop_id（transfer_one 必填）")
    if skill == "cap_bottle" and not task.get("target_id"):
        raise SkillError("组装任务缺少瓶子的 target_id，不能随意找一个盖子")
    if int(task.get("quantity") or 1) != 1:
        raise SkillError("一个执行步骤只处理一份物料：数量 2 必须展开成两份可追踪任务")

    if requires.get("routes", True):
        route = find_route(capabilities, task, arm)
        if route is None:
            raise CapabilityUnsupported(
                f"没有经过验证的路线: item={task.get('item_id')} source={task.get('source_id')} "
                f"drop={task.get('drop_id')} arm={arm}"
            )
    else:
        route = None

    if requires.get("calibration"):
        revision = (config.get("hardware_profile") or {}).get("calibration_revision")
        if not revision:
            raise CalibrationMissing(
                "hardware_profile.calibration_revision 为空：未标定不能生成可执行三维目标"
            )

    return {"arm": arm, "route": route}


def build_execution_request(task: dict, profile: dict, capabilities: dict, config: dict,
                            mode: str = "mock", limits: dict | None = None) -> dict:
    """把任务 + profile 编译成一条阶段程序（供 executor 提交给驱动）。"""

    pre = validate_preconditions(task, profile, capabilities, config, mode)
    arm = pre["arm"]
    ctx = {
        "arm": arm if arm != "both" else "left",
        "source_id": task.get("source_id"),
        "drop_id": task.get("drop_id"),
        "target_id": task.get("target_id"),
        "item_id": task.get("item_id"),
    }
    stages: list[dict] = []
    for index, template in enumerate(profile["stages"]):
        if not isinstance(template, dict):
            raise ConfigError(f"profile {profile['profile_id']} 阶段 {index} 不是对象")
        stage = render_stage(template, ctx, config)
        stage["index"] = index
        stage["name"] = stage.get("name") or f"stage_{index}"
        if stage.get("kind") == "joint":
            # 提前做编译校验：关节名、双臂声明、speed_scale、轨迹时长都在提交前失败。
            cm.compile_joint_stage(stage, limits)
        stages.append(stage)
    if not stages:
        raise ConfigError(f"profile {profile['profile_id']} 没有可执行阶段")

    resources: list[str] = []
    if arm == "both":
        resources.extend(["arm:left", "arm:right"])
    else:
        resources.append(f"arm:{arm}")
    for stage in stages:
        resources.extend(stage.get("resources") or [])
    for template_resource in profile.get("resources_template") or []:
        rendered = _render_value(template_resource, ctx, config.get("poses") or {})
        if isinstance(rendered, str) and "{" not in rendered:
            resources.append(rendered)

    return {
        "task_id": task["task_id"],
        "request_id": task.get("request_id"),
        "reference_id": task.get("reference_id"),
        "skill": profile["skill"],
        "action": task.get("action") or "transfer_one",
        "profile_id": profile["profile_id"],
        "profile_validated": bool(profile.get("validated")),
        "simulated": bool(profile.get("simulated")),
        "arm": arm,
        "arms": sorted({arm for stage in stages for arm in stage["arms"]}),
        "source_id": task.get("source_id"),
        "drop_id": task.get("drop_id"),
        "target_id": task.get("target_id"),
        "item_id": task.get("item_id"),
        "resources": normalize_resources(resources),
        "stages": stages,
        "expected_scene_id": task.get("expected_scene_id"),
        "notes": list(profile.get("notes") or []),
    }
