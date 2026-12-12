"""资源锁命名与冲突判定。

公共契约固定命名：arm:left、arm:right、source:S1、drop:D_LEFT、zone:shared、fixture:F_CAP、
object:<target_id>。场景和 profile 提供所经过的区域，不只锁目标位置。
"""

from __future__ import annotations

import re

ARM_LEFT = "arm:left"
ARM_RIGHT = "arm:right"
ZONE_SHARED = "zone:shared"

_ARM_RE = re.compile(r"^arm:(left|right)$")
_SOURCE_RE = re.compile(r"^source:(S[1-9][0-9]*)$")
_DROP_RE = re.compile(r"^drop:(D_[A-Z0-9_]+)$")
_FIXTURE_RE = re.compile(r"^fixture:(F_[A-Z0-9_]+)$")
_OBJECT_RE = re.compile(r"^object:(.+)$")
_ZONE_RE = re.compile(r"^zone:([A-Za-z0-9_]+)$")

VALID_ARMS = ("left", "right", "both")


def arm_resource(arm: str) -> str:
    if arm == "left":
        return ARM_LEFT
    if arm == "right":
        return ARM_RIGHT
    raise ValueError(f"arm_resource 只接受 left/right，收到 {arm!r}")


def arm_resources(arms) -> list[str]:
    out = []
    for arm in arms:
        if arm == "both":
            out.extend([ARM_LEFT, ARM_RIGHT])
        else:
            out.append(arm_resource(arm))
    return out


def source_resource(source_id: str) -> str:
    return f"source:{source_id}"


def drop_resource(drop_id: str) -> str:
    return f"drop:{drop_id}"


def fixture_resource(fixture_id: str) -> str:
    return f"fixture:{fixture_id}"


def object_resource(target_id: str) -> str:
    return f"object:{target_id}"


def is_valid_resource(name: str) -> bool:
    if not isinstance(name, str) or not name:
        return False
    return any(
        rx.match(name)
        for rx in (_ARM_RE, _SOURCE_RE, _DROP_RE, _FIXTURE_RE, _OBJECT_RE, _ZONE_RE)
    )


def normalize_resources(resources) -> list[str]:
    """去重 + 稳定排序 + 校验命名。遇到非法命名抛 ValueError（配置/程序错误）。"""

    if resources is None:
        return []
    if isinstance(resources, str):
        resources = [resources]
    seen: dict[str, None] = {}
    for item in resources:
        if not isinstance(item, str):
            raise ValueError(f"资源名必须是字符串，收到 {item!r}")
        name = item.strip()
        if not is_valid_resource(name):
            raise ValueError(f"资源名不符合固定命名: {name!r}")
        seen[name] = None
    return sorted(seen)


def conflicting_resources(left, right) -> list[str]:
    """返回两组资源中同时出现的项（即需要互斥的部分）。"""

    a = set(normalize_resources(left))
    b = set(normalize_resources(right))
    return sorted(a & b)


def resources_disjoint(left, right) -> bool:
    return not conflicting_resources(left, right)


def check_batch_conflicts(resource_sets: list[list[str]]) -> list[dict]:
    """检查一批任务之间是否有资源冲突，返回冲突明细列表。

    每条明细：{"left_index": i, "right_index": j, "resources": [...]}。
    """

    conflicts = []
    for i in range(len(resource_sets)):
        for j in range(i + 1, len(resource_sets)):
            shared = conflicting_resources(resource_sets[i], resource_sets[j])
            if shared:
                conflicts.append({"left_index": i, "right_index": j, "resources": shared})
    return conflicts
