"""zhike.protocol —— 公共消息（1.0/1.1）定义与形状校验（txc / 版块四）。

边界：la 的 `zhike.execution.executor` 是执行期权威（能力、资源冲突、确认、journal）；
本模块只负责跨模块消息的字段、命名与可序列化的稳定形式，不复制第二套执行校验。
资源命名与 `zhike/execution/resources.py` 是同一份契约，tests/protocol 会交叉核对。

Issue A（待 la 支持）：`task_step` 的 action 目前只接受 transfer_one / cap_bottle，
`pre_position` 与 `hand_over` 已在 TASK_ACTIONS_PROPOSED 里占位，未启用。
Issue B：`health_snapshot` 由 txc 定形，字段全部只读建议，不触发 hold/stop。
"""

from __future__ import annotations

import json
import re

SCHEMA_VERSIONS = ("1.0", "1.1")

# 与 executor 的 LEGACY_ACTIONS + V11_ACTIONS 一致；新增动作必须先改 la 再改这里
COMMAND_ACTIONS = ("execute_task", "execute_batch",
                   "transfer_one", "dual_transfer", "point", "return_ready")
V11_ACTIONS = ("execute_task", "execute_batch")
TASK_ACTIONS = ("transfer_one", "cap_bottle")
TASK_ACTIONS_PROPOSED = ("pre_position", "hand_over")
ARMS = ("left", "right", "both", "auto")

_ARM_RE = re.compile(r"^arm:(left|right)$")
_SOURCE_RE = re.compile(r"^source:(S[1-9][0-9]*)$")
_DROP_RE = re.compile(r"^drop:(D_[A-Z0-9_]+)$")
_FIXTURE_RE = re.compile(r"^fixture:(F_[A-Z0-9_]+)$")
_OBJECT_RE = re.compile(r"^object:(.+)$")
_ZONE_RE = re.compile(r"^zone:([A-Za-z0-9_]+)$")
_RESOURCE_RES = (_ARM_RE, _SOURCE_RE, _DROP_RE, _FIXTURE_RE, _OBJECT_RE, _ZONE_RE)


def is_valid_resource(name) -> bool:
    return isinstance(name, str) and any(rx.match(name) for rx in _RESOURCE_RES)


def default_resources(*, arm=None, source_id=None, drop_id=None,
                      target_id=None, fixture_id=None) -> list:
    """按固定命名拼出任务占用的资源；场景/通道区域由 profile 侧补充。"""
    names = []
    if arm in ("left", "right"):
        names.append(f"arm:{arm}")
    if arm == "both":
        names.extend(["arm:left", "arm:right"])
    if source_id:
        names.append(f"source:{source_id}")
    if drop_id:
        names.append(f"drop:{drop_id}")
    if fixture_id:
        names.append(f"fixture:{fixture_id}")
    if target_id:
        names.append(f"object:{target_id}")
    return sorted(set(names))


def capabilities(*, supports_dual_transfer=False, supports_cap_bottle=False,
                 supports_bimanual_grasp=False, supports_hand_over=False,
                 supports_execute_batch=False, supported_actions=None,
                 max_parallel_tasks=1) -> dict:
    """能力清单：未验证的一律 false，不为界面好看而预开。"""
    return {
        "supports_dual_transfer": bool(supports_dual_transfer),
        "supports_cap_bottle": bool(supports_cap_bottle),
        "supports_bimanual_grasp": bool(supports_bimanual_grasp),
        "supports_hand_over": bool(supports_hand_over),
        "supports_execute_batch": bool(supports_execute_batch),
        "supported_actions": list(supported_actions or list(V11_ACTIONS)),
        "max_parallel_tasks": int(max_parallel_tasks),
    }


def task_step(*, task_id, action, arm, skill_profile, source_id, drop_id=None,
              request_id=None, item_id=None, target_id=None, partner_target_id=None,
              reference_id=None, expected_scene_id=None, resources=None,
              fixture_id=None) -> dict:
    """1.1 的单条就绪任务；依赖必须在外部已完成，批内不隐含顺序。"""
    step = {
        "task_id": task_id,
        "request_id": request_id,
        "reference_id": reference_id,
        "action": action,
        "item_id": item_id,
        "target_id": target_id,
        "partner_target_id": partner_target_id,
        "source_id": source_id,
        "drop_id": drop_id,
        "arm": arm,
        "skill_profile": skill_profile,
        "expected_scene_id": expected_scene_id,
        "depends_on": [],
        "resources": list(resources) if resources is not None else default_resources(
            arm=arm, source_id=source_id, drop_id=drop_id,
            target_id=target_id, fixture_id=fixture_id),
    }
    return step


def command(*, action, command_id, session_id, order_version, created_at_ms,
            schema_version="1.1", tasks=None, plan_id=None, targets=None, arm=None,
            grasp_profile=None, expected_scene_id=None, confirmation_id=None) -> dict:
    """执行命令信封。1.1 用 tasks，1.0 用 targets，混用直接判错。"""
    message = {
        "schema_version": schema_version,
        "command_id": command_id,
        "session_id": session_id,
        "order_version": int(order_version),
        "created_at_ms": int(created_at_ms),
        "action": action,
        "plan_id": plan_id,
        "targets": list(targets or []),
        "arm": arm,
        "grasp_profile": grasp_profile,
        "expected_scene_id": expected_scene_id,
        "confirmation_id": confirmation_id,
        "tasks": [dict(step) for step in (tasks or [])],
    }
    return message


def goal_from_task(command_id, step, *, goal=None) -> dict:
    """把理解侧的 TaskGoal 与本模块的 task_step 绑成一个可追踪条目（给前端/日志用）。"""
    return {
        "command_id": command_id,
        "task_id": step.get("task_id"),
        "item_id": (step.get("item_id")),
        "arm": step.get("arm"),
        "source_id": step.get("source_id"),
        "drop_id": step.get("drop_id"),
        "goal": dict(goal or {}),
        "execution_authorized": False,
    }


def health_snapshot(health, *, ts_ms, mode=None, state=None, in_flight=None) -> dict:
    """采纳 la 的 `RobotAdapter.health()` 输出为公共快照，但语义限定为只读建议。"""
    alerts = []
    for alert in list((health or {}).get("alerts") or []):
        item = dict(alert) if isinstance(alert, dict) else {"code": str(alert)}
        item["advisory_only"] = True
        alerts.append(item)
    return {
        "schema_version": "1.1",
        "ts_ms": int(ts_ms),
        "mode": mode if mode is not None else (health or {}).get("mode"),
        "state": state,
        "in_flight": list(in_flight or []),
        "alerts": alerts,
        "advisory_only": True,
        "note": "健康快照不自动 hold/stop；处置由人或调度层显式决定",
    }


def validate_message(message) -> dict:
    """只校消息形状与版本一致性；返回 {"ok": bool, "errors": [...]}，不抛异常。"""
    errors = []
    if not isinstance(message, dict):
        return {"ok": False, "errors": ["消息必须是对象"]}
    version = message.get("schema_version")
    if version not in SCHEMA_VERSIONS:
        errors.append(f"schema_version 非法: {version!r}")
    for field in ("command_id", "session_id"):
        value = message.get(field)
        if not isinstance(value, str) or not value:
            errors.append(f"{field} 必须是非空字符串")
    order_version = message.get("order_version")
    if isinstance(order_version, bool) or not isinstance(order_version, int) or order_version < 0:
        errors.append("order_version 必须是非负整数")
    created_at_ms = message.get("created_at_ms")
    if isinstance(created_at_ms, bool) or not isinstance(created_at_ms, int) or created_at_ms < 0:
        errors.append("created_at_ms 必须是非负整数")
    action = message.get("action")
    if action not in COMMAND_ACTIONS:
        errors.append(f"未知 action: {action!r}")
    for resource in _message_resources(message):
        if not is_valid_resource(resource):
            errors.append(f"资源命名不合规: {resource!r}")
    if version == "1.0":
        if message.get("plan_id") is not None or message.get("tasks"):
            errors.append("1.0 不得携带 plan_id/tasks")
        for target in message.get("targets") or []:
            if isinstance(target, dict) and any(
                    key in target for key in ("skill_profile", "partner_target_id",
                                              "attributes", "reference_id")):
                errors.append("1.0 的 targets 里不得塞 1.1 字段")
    elif version == "1.1":
        if action in V11_ACTIONS:
            errors.extend(_validate_v11_tasks(message))
        elif action in COMMAND_ACTIONS:
            if message.get("tasks"):
                errors.append("旧 action 在 1.1 下 tasks 必须为空")
            if message.get("plan_id") is not None:
                errors.append("旧 action 在 1.1 下 plan_id 必须为 null")
    return {"ok": not errors, "errors": errors}


def canonical_json(value) -> str:
    """稳定序列化，供 journal/幂等键使用。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _message_resources(message):
    names = []
    for step in message.get("tasks") or []:
        if isinstance(step, dict):
            names.extend(step.get("resources") or [])
    return names


def _validate_v11_tasks(message):
    errors = []
    steps = message.get("tasks")
    if not isinstance(steps, list) or not steps:
        return [f"action={message.get('action')} 需要非空 tasks"]
    if message.get("targets"):
        errors.append("1.1 的 tasks 命令 targets 必须为空列表")
    if not isinstance(message.get("plan_id"), str) or not message.get("plan_id"):
        errors.append("1.1 的 tasks 命令需要非空 plan_id")
    if message.get("action") == "execute_task" and len(steps) != 1:
        errors.append("execute_task 必须恰好一个 task")
    if message.get("action") == "execute_batch" and len(steps) < 2:
        errors.append("execute_batch 至少两个 task")
    seen = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            errors.append(f"tasks[{index}] 必须是对象")
            continue
        task_id = step.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            errors.append(f"tasks[{index}].task_id 必须是非空字符串")
        elif task_id in seen:
            errors.append(f"task_id 重复: {task_id}")
        else:
            seen.add(task_id)
        if step.get("action") not in TASK_ACTIONS:
            pending = "（pre_position/hand_over 待 Issue A 启用）" \
                if step.get("action") in TASK_ACTIONS_PROPOSED else ""
            errors.append(f"tasks[{index}].action={step.get('action')!r} 不支持{pending}")
        if step.get("arm") not in ARMS:
            errors.append(f"tasks[{index}].arm 非法: {step.get('arm')!r}")
        profile = step.get("skill_profile")
        if not isinstance(profile, str) or not profile:
            errors.append(f"tasks[{index}].skill_profile 必须是非空字符串")
        if not step.get("source_id"):
            errors.append(f"tasks[{index}].source_id 必填（料位不写死）")
        if step.get("action") == "transfer_one" and not step.get("drop_id"):
            errors.append(f"tasks[{index}].drop_id 对 transfer_one 必填")
        if step.get("depends_on"):
            errors.append(f"tasks[{index}].depends_on 必须为空（就绪任务批）")
    return errors
