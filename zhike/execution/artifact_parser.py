"""PhysBrain 原始产物检查：只判断可映射性，绝不驱动硬件。

本 MCP 指南没有定义 PhysBrain 专用空间理解 API 或 .jyson 格式（指南未出现该格式），
因此在取得真实样例前：
- 不假设 .jyson 是标准 JSON 或机器人轨迹；
- 不 eval/exec 模型返回内容；
- 即使能 json.load 也不执行；
- 二维 trace / 像素坐标不伪装成三维轨迹，登记为实际缺口。
"""

from __future__ import annotations

import hashlib
import json
import os

from . import skills as skill_mod
from .errors import ARTIFACT_INVALID, ARTIFACT_UNSUPPORTED

REQUIRED_FIELDS = (
    "request_id",
    "session_id",
    "turn_id",
    "order_version",
    "scene_id",
    "frame_ids",
    "task_type",
    "raw_path",
    "content_sha256",
    "format_version",
    "coordinate_convention",
    "status",
)

DEFAULT_MAX_BYTES = 8 * 1024 * 1024
NORM_TOL = 1e-3


def _invalid(reason: str, investigation: dict | None = None) -> dict:
    return {"status": "invalid", "reason": reason, "profile_id": None,
            "investigation": investigation or {}}


def _unsupported(reason: str, investigation: dict | None = None) -> dict:
    return {"status": "unsupported", "reason": reason, "profile_id": None,
            "investigation": investigation or {}}


def investigate_file(path: str, payload: dict | None = None,
                     artifact: dict | None = None) -> dict:
    """`.jyson 与驱动接入调查表`：记录原始事实，不推断可执行性。"""

    ext = os.path.splitext(path)[1].lower()
    facts = {
        "original_extension": ext,
        "basename": os.path.basename(path),
        "media_type": (artifact or {}).get("media_type"),
        "format_version": (artifact or {}).get("format_version"),
        "task_type": (artifact or {}).get("task_type"),
        "coordinate_convention": (artifact or {}).get("coordinate_convention"),
        "json_loadable": isinstance(payload, dict),
        "top_level_keys": sorted(payload.keys()) if isinstance(payload, dict) else [],
        "needs_extra_planning": None,
        "joint_numbering": None,
        "trajectory_time_semantics": None,
        "scene_link": {"scene_id": (artifact or {}).get("scene_id"),
                       "frame_ids": (artifact or {}).get("frame_ids")},
    }
    if isinstance(payload, dict):
        if "joints" in payload or "joint_positions" in payload:
            facts["joint_numbering"] = payload.get("joint_names") or "未声明（16 维顺序需厂商确认）"
        if "waypoints" in payload or "trajectory" in payload:
            facts["trajectory_time_semantics"] = payload.get("time_unit") or "未声明"
        if payload.get("unit") in ("px", "pixel", "pixels"):
            facts["needs_extra_planning"] = "像素坐标：需像素→三维转换与标定"
        elif payload.get("coordinate_convention") in ("image_uv", "camera_optical"):
            facts["needs_extra_planning"] = "非 world_root：需标定变换后才能规划"
    return facts


def load_payload(raw_path: str, config: dict | None = None) -> dict:
    """读取原始产物：大小上限、编码、SHA256、只做 json.loads，不做任何求值。"""

    cfg = (config or {}).get("artifact") or {}
    max_bytes = int(cfg.get("max_bytes") or DEFAULT_MAX_BYTES)
    if not isinstance(raw_path, str) or not raw_path:
        return {"ok": False, "reason": "raw_path 不是有效字符串", "payload": None,
                "sha256": None, "size": None}
    if not os.path.isfile(raw_path):
        return {"ok": False, "reason": f"raw_path 不存在或不是文件: {raw_path}", "payload": None,
                "sha256": None, "size": None}
    try:
        size = os.path.getsize(raw_path)
    except OSError as exc:
        return {"ok": False, "reason": f"无法读取文件大小: {exc}", "payload": None,
                "sha256": None, "size": None}
    if size > max_bytes:
        return {"ok": False, "reason": f"产物大小 {size} 超过上限 {max_bytes}", "payload": None,
                "sha256": None, "size": size}
    try:
        with open(raw_path, "rb") as handle:
            blob = handle.read(max_bytes + 1)
    except OSError as exc:
        return {"ok": False, "reason": f"读取产物失败: {exc}", "payload": None,
                "sha256": None, "size": size}
    digest = hashlib.sha256(blob).hexdigest()
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError as exc:
        return {"ok": False, "reason": f"产物不是 UTF-8 文本: {exc}", "payload": None,
                "sha256": digest, "size": size}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"ok": False, "reason": f"无法按 JSON 解析（未取得格式规范前不猜结构）: {exc}",
                "payload": None, "sha256": digest, "size": size}
    if not isinstance(payload, dict):
        return {"ok": False, "reason": f"JSON 顶层是 {type(payload).__name__}，不是对象",
                "payload": None, "sha256": digest, "size": size}
    return {"ok": True, "reason": "", "payload": payload, "sha256": digest, "size": size}


def _pick_position(payload: dict) -> tuple[list | None, str]:
    candidates = ("position_m", "position", "translation", "translation_m", "xyz")
    for key in candidates:
        value = payload.get(key)
        if isinstance(value, dict):
            keys = ("x", "y", "z")
            if all(k in value for k in keys):
                return [value["x"], value["y"], value["z"]], key + "{}"
        if isinstance(value, list):
            return value, key
    return None, "缺失"


def validate_coordinates(payload: dict, config: dict | None = None) -> dict:
    """校验三维坐标：单位米、坐标系可接受、四元数单位长度、无二维冒充。"""

    cfg = (config or {}).get("artifact") or {}
    accepted_frames = list(cfg.get("accepted_frames") or ["world_root"])
    frame = payload.get("coordinate_frame") or payload.get("frame_id")
    convention = payload.get("coordinate_convention")
    unit = str(payload.get("unit") or cfg.get("default_unit") or "m").lower()
    if unit in ("px", "pixel", "pixels"):
        return {"ok": False, "reason": "单位是像素：二维信息不能直接变成三维运动目标",
                "needs_planning": True}
    if unit not in ("m", "meter", "meters", "metre", "metres"):
        return {"ok": False, "reason": f"单位 {unit!r} 未确认（内部统一米，未知则不可执行）",
                "needs_planning": True}
    position, source = _pick_position(payload)
    if position is None:
        return {"ok": False, "reason": "缺少三维坐标（未标定时禁止产生可执行三维目标）",
                "needs_planning": True}
    if len(position) == 2:
        return {"ok": False, "reason": "坐标只有两维（二维 trace），不能伪装成三维轨迹",
                "needs_planning": True}
    if len(position) != 3:
        return {"ok": False, "reason": f"坐标维度是 {len(position)}，期望 x/y/z 三元素"}
    try:
        numbers = [float(value) for value in position]
    except (TypeError, ValueError):
        return {"ok": False, "reason": "坐标含非数值元素"}
    if any(abs(value) > 10.0 for value in numbers):
        return {"ok": False, "reason": f"坐标 {numbers} 超出 10 m 范围，疑似单位错误"}
    if frame is not None and frame not in accepted_frames:
        return {
            "ok": False,
            "reason": (f"坐标系 {frame!r} 不在可接受集合 {accepted_frames}；"
                       "camera_optical 等坐标系必须标定变换后才能给运动层"),
            "needs_planning": True,
        }
    orientation = payload.get("orientation_xyzw") or payload.get("orientation")
    if orientation is not None:
        if not (isinstance(orientation, list) and len(orientation) == 4):
            return {"ok": False, "reason": "orientation 必须是 qx,qy,qz,qw 四元素"}
        try:
            values = [float(value) for value in orientation]
        except (TypeError, ValueError):
            return {"ok": False, "reason": "orientation 含非数值元素"}
        norm = sum(value * value for value in values) ** 0.5
        if abs(norm - 1.0) > NORM_TOL:
            return {"ok": False, "reason": f"四元数模长 {norm:.4f} 不是单位长度"}
        orientation = values
    return {
        "ok": True,
        "reason": "",
        "position_m": numbers,
        "orientation_xyzw": orientation,
        "coordinate_frame": frame,
        "coordinate_convention": convention,
        "source": source,
    }


def inspect_artifact(artifact: dict, context: dict | None = None,
                     config: dict | None = None) -> dict:
    """判断 PhysBrain 产物是否可映射到已登记技能 profile。

    返回 {"status": mapped|unsupported|invalid, "reason": str, "profile_id": str|null,
          "investigation": {...}}。
    注意：mapped 只表示“可映射到白名单 profile”，绝不代表已获得运动授权或已标定。
    """

    cfg = (config or {}).get("artifact") or {}
    context = dict(context or {})
    if not isinstance(artifact, dict):
        return _invalid("artifact 必须是对象")
    if artifact.get("status") == "unsupported":
        return _unsupported("ml 已将该产物标记为 unsupported", {"artifact_status": "unsupported"})
    missing = [name for name in REQUIRED_FIELDS if name not in artifact]
    if missing:
        return _invalid(f"PhysBrainArtifact 缺少必填字段: {', '.join(missing)}")
    if artifact.get("status") not in ("received", "validated", "unsupported"):
        return _invalid(f"artifact.status 非法: {artifact.get('status')!r}")

    raw_path = artifact.get("raw_path")
    loaded = load_payload(raw_path, config)
    investigation = investigate_file(str(raw_path), loaded.get("payload"), artifact)
    if not loaded["ok"]:
        reason = str(loaded.get("reason") or "产物无法读取")
        if loaded.get("sha256") and "JSON" in reason:
            return _unsupported(reason, investigation)
        return _invalid(reason, investigation)

    expected_sha = str(artifact.get("content_sha256") or "")
    if expected_sha and expected_sha != loaded["sha256"]:
        return _invalid(
            f"content_sha256 与文件实际 sha256 不一致（声明 {expected_sha[:12]}…，实际 "
            f"{loaded['sha256'][:12]}…）",
            investigation,
        )

    versions = list(cfg.get("supported_format_versions") or [])
    format_version = artifact.get("format_version")
    if not versions:
        return _unsupported(
            "未登记任何支持的 format_version：尚无真实 PhysBrain/.jyson 样例，不能假定格式",
            investigation,
        )
    if format_version not in versions:
        return _unsupported(
            f"format_version {format_version!r} 不在已登记版本 {versions} 内", investigation
        )

    conventions = list(cfg.get("accepted_conventions") or ["world_root"])
    convention = artifact.get("coordinate_convention") or loaded["payload"].get(
        "coordinate_convention"
    )
    if convention not in conventions:
        return _unsupported(
            f"coordinate_convention {convention!r} 不可直接执行（可接受 {conventions}）；"
            "二维/相机光学坐标系必须经标定变换，登记为实际缺口",
            investigation,
        )

    coords = validate_coordinates(loaded["payload"], config)
    if not coords["ok"]:
        status = "unsupported" if coords.get("needs_planning") else "invalid"
        return {"status": status, "reason": coords["reason"], "profile_id": None,
                "investigation": investigation}

    payload_revision = loaded["payload"].get("calibration_revision") or context.get(
        "calibration_revision"
    )
    hardware_revision = ((config or {}).get("hardware_profile") or {}).get(
        "calibration_revision"
    )
    if not payload_revision:
        return _unsupported(
            "产物未声明 calibration_revision：未标定不能产生可执行三维目标", investigation
        )
    if hardware_revision and payload_revision != hardware_revision:
        return _unsupported(
            f"标定版本不一致：产物 {payload_revision!r} vs 部署 {hardware_revision!r}；"
            "桌面高度/相机安装变化后旧标定失效",
            investigation,
        )

    task_type = str(artifact.get("task_type") or "")
    mapping = dict(cfg.get("task_type_profile_map") or {})
    profile_id = mapping.get(task_type)
    if not profile_id:
        return _unsupported(
            f"task_type {task_type!r} 未映射到白名单技能 profile；不能直接灌入运动驱动",
            investigation,
        )
    try:
        profile = skill_mod.load_skill_profile(profile_id, config or {})
    except Exception as exc:  # noqa: BLE001 - 白名单/profile 缺项都按不支持处理
        return _unsupported(f"profile {profile_id!r} 不可用: {exc}", investigation)
    if not profile.get("validated") and str((config or {}).get("mode") or "mock") != "mock":
        return _unsupported(
            f"profile {profile_id!r} 尚未通过真机验证（validated=false）", investigation
        )
    if profile.get("skill") != "deliver":
        return _unsupported(
            f"profile {profile_id!r} 的技能是 {profile.get('skill')!r}，不是位置映射技能",
            investigation,
        )

    investigation = dict(investigation)
    investigation["mapped_position_m"] = coords["position_m"]
    investigation["mapped_coordinate_frame"] = coords["coordinate_frame"]
    return {
        "status": "mapped",
        "reason": (f"可映射到 profile {profile_id}；仍需校验标定、能力、已确认订单与现场运行条件，"
                   "本结果不驱动硬件"),
        "profile_id": profile_id,
        "investigation": investigation,
    }


class ArtifactInspector:
    """判断可映射性的薄封装；每次调用都重新读取文件与配置。"""

    def __init__(self, config: dict | None = None):
        self.config = dict(config or {})

    def inspect(self, artifact: dict, context: dict | None = None) -> dict:
        return inspect_artifact(artifact, context, self.config)

