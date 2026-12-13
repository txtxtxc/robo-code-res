"""离线任务规划器：理解结果 + 视觉观察 + D1-D3 配置 → 结构化任务与三段式提示词。"""
import json
import math
from copy import deepcopy
from datetime import datetime

from .drop_selector import select_drop
from .task_goal import TaskGoal
from .task_prompt_builder import build_instructions

FRAME = "world_root"
UNITS = "m"
DEFAULT_MAX_FUTURE_SKEW_S = 5.0
_OCCUPANCY = ("free", "occupied", "unknown", "blocked")
_PRIORITY = {"failed": 0, "needs_clarification": 1, "waiting_target": 2,
             "waiting_visitor": 3, "waiting_drop": 4}
_EXPECTED_PRIORITY = {"D1": 1, "D2": 2, "D3": 3}


def _finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _finite_xy(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    if not all(_finite_number(item) for item in value):
        return None
    return [float(value[0]), float(value[1])]


def _finite_xyz(value):
    if not isinstance(value, dict):
        return None
    if not all(_finite_number(value.get(axis)) for axis in ("x", "y", "z")):
        return None
    return {"x": float(value["x"]), "y": float(value["y"]), "z": float(value["z"])}


def _non_empty_text(value):
    return isinstance(value, str) and bool(value.strip())


def _observation_coordinate_issue(observation, missing):
    declared_frame = observation.get("frame")
    if declared_frame is not None and declared_frame != FRAME:
        return ("failed", "OBSERVATION_FRAME_MISMATCH",
                f"观察坐标系为 {declared_frame}，规划器只接受 {FRAME}；"
                "不得用相机或像素坐标计算米制距离。", missing)
    declared_units = observation.get("units")
    if declared_units is not None and declared_units != UNITS:
        return ("failed", "OBSERVATION_UNITS_MISMATCH",
                f"观察单位为 {declared_units}，规划器只接受 {UNITS}。", missing)
    return None


def _spatial_relation(constraint):
    if isinstance(constraint, dict):
        return constraint.get("relation") or constraint.get("raw_text")
    return constraint


def _validate_future_skew(value):
    if not _finite_number(value) or value < 0:
        raise ValueError("MAX_FUTURE_SKEW_INVALID")
    return float(value)


def _parse_time(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    else:
        raise ValueError("TIME_INVALID")
    if parsed.tzinfo is None:
        raise ValueError("TIME_NOT_AWARE")
    return parsed


def validate_stations_config(data):
    if not isinstance(data, dict):
        raise ValueError("STATION_CONFIG_INVALID")
    if data.get("frame") != FRAME:
        raise ValueError("UNSUPPORTED_FRAME")
    if data.get("units") != UNITS:
        raise ValueError("UNSUPPORTED_UNITS")
    stations = data.get("stations")
    if not isinstance(stations, list):
        raise ValueError("STATION_CONFIG_INVALID")
    normalized = []
    seen = set()
    for raw in stations:
        if not isinstance(raw, dict):
            raise ValueError("STATION_INVALID")
        drop_id = raw.get("drop_id")
        if drop_id not in _EXPECTED_PRIORITY:
            raise ValueError(f"STATION_INVALID: {drop_id}")
        if drop_id in seen:
            raise ValueError(f"DUPLICATE_DROP_ID: {drop_id}")
        seen.add(drop_id)
        if type(raw.get("priority")) is not int or raw.get("priority") != _EXPECTED_PRIORITY[drop_id]:
            raise ValueError(f"STATION_INVALID: {drop_id} priority")
        enabled = raw.get("enabled") is True
        reachable = raw.get("reachable")
        if reachable is not None and not isinstance(reachable, bool):
            raise ValueError(f"STATION_INVALID: {drop_id} reachable")
        occupancy = raw.get("occupancy", "unknown")
        if occupancy not in _OCCUPANCY:
            raise ValueError(f"STATION_INVALID: {drop_id} occupancy")
        capacity = raw.get("capacity", 1)
        if type(capacity) is not int or capacity < 1:
            raise ValueError(f"STATION_INVALID: {drop_id} capacity")
        center = None
        if raw.get("center_xy_m") is not None:
            center = _finite_xy(raw.get("center_xy_m"))
            if center is None:
                raise ValueError(f"STATION_INVALID: {drop_id} center_xy_m")
        region = None
        if raw.get("drop_region_m") is not None:
            raw_region = raw.get("drop_region_m")
            if not isinstance(raw_region, list) or len(raw_region) < 3:
                raise ValueError(f"STATION_INVALID: {drop_id} drop_region_m")
            region = []
            for point in raw_region:
                xy = _finite_xy(point)
                if xy is None:
                    raise ValueError(f"STATION_INVALID: {drop_id} drop_region_m")
                region.append(xy)
        pose = None
        if raw.get("station_pose_m") is not None:
            pose = _finite_xyz(raw.get("station_pose_m"))
            if pose is None:
                raise ValueError(f"STATION_INVALID: {drop_id} station_pose_m")
        if enabled and (center is None or region is None):
            raise ValueError(f"STATION_INVALID: {drop_id} enabled requires center_xy_m and drop_region_m")
        normalized.append({
            "drop_id": drop_id,
            "label": raw.get("label") or f"交付区 {drop_id}",
            "priority": raw["priority"],
            "enabled": enabled,
            "center_xy_m": center,
            "drop_region_m": region,
            "station_pose_m": pose,
            "reachable": reachable,
            "occupancy": occupancy,
            "capacity": capacity,
        })
    if seen != set(_EXPECTED_PRIORITY):
        raise ValueError("STATIONS_D1_TO_D3_REQUIRED")
    return {
        "schema_version": data.get("schema_version", 1),
        "frame": FRAME,
        "units": UNITS,
        "calibration_revision": data.get("calibration_revision"),
        "stations": normalized,
    }


def load_stations_config(path):
    with open(path, encoding="utf-8") as handle:
        return validate_stations_config(json.load(handle))


def _evaluate_visitor(visitor, active_visitor_id, config_revision, revision_error,
                      now_dt, max_age, max_future_skew_s):
    if revision_error:
        return None, None
    if not isinstance(visitor, dict):
        return ("waiting_visitor", "VISITOR_MISSING",
                "缺少当前客户的服务位置观察。", ["visitor_position"]), None
    coordinate_issue = _observation_coordinate_issue(visitor, ["visitor_observation"])
    if coordinate_issue is not None:
        return coordinate_issue, None
    if not _non_empty_text(active_visitor_id):
        return ("needs_clarification", "VISITOR_NOT_BOUND",
                "会话尚未绑定当前客户，无法确定服务对象。", ["active_visitor_id"]), None
    if visitor.get("visitor_id") != active_visitor_id:
        return ("needs_clarification", "VISITOR_MISMATCH",
                "客户观察与会话绑定的客户不一致。", ["active_visitor_id"]), None
    xy = _finite_xy(visitor.get("service_position_xy_m"))
    if xy is None:
        return ("waiting_visitor", "VISITOR_MISSING",
                "客户观察缺少米制服务位置。", ["visitor_position"]), None
    if visitor.get("calibration_revision") != config_revision:
        return ("failed", "CALIBRATION_REVISION_MISMATCH",
                "客户观察与交付点配置的标定版本不一致。", ["calibration_revision"]), None
    try:
        observed_at = _parse_time(visitor.get("observed_at"))
    except (ValueError, TypeError):
        return ("waiting_visitor", "OBSERVATION_TIME_INVALID",
                "客户观察时间无效。", ["visitor_observation"]), None
    future_skew_s = (observed_at - now_dt).total_seconds()
    if future_skew_s > max_future_skew_s:
        return ("waiting_visitor", "OBSERVATION_FROM_FUTURE",
                "客户观察时间晚于当前时间且超过允许时钟偏差，请重新确认。",
                ["visitor_observation"]), None
    if (now_dt - observed_at).total_seconds() > max_age:
        return ("waiting_visitor", "OBSERVATION_STALE",
                "客户观察已过期，请重新确认当前客户位置。", ["visitor_observation"]), None
    return None, {
        "visitor_id": active_visitor_id,
        "service_position_xy_m": xy,
        "calibration_revision": config_revision,
        "observed_at": visitor.get("observed_at"),
    }


def _evaluate_target(observation, item, frame, config_revision, now_dt, max_age,
                     max_future_skew_s):
    coordinate_issue = _observation_coordinate_issue(observation, ["target_observation"])
    if coordinate_issue is not None:
        return coordinate_issue, None
    target_id = observation.get("target_id")
    if not _non_empty_text(target_id):
        return ("waiting_target", "TARGET_PROVENANCE_MISSING",
                "视觉结果缺少目标编号。", ["target_id"]), None
    if observation.get("unique") is not True:
        return ("waiting_target", "TARGET_NOT_UNIQUE",
                "视觉结果未能确定唯一实物目标。", ["unique_target"]), None
    if item.get("visual_attributes") and observation.get("attributes_verified") is not True:
        return ("needs_clarification", "ATTRIBUTES_UNVERIFIED",
                "外观条件尚未由视觉验证，请核对具体物品。", ["attributes_verified"]), None
    constraint = item.get("spatial_constraint")
    if constraint:
        evidence = observation.get("spatial_constraint")
        if evidence is not None and _spatial_relation(evidence) != _spatial_relation(constraint):
            return ("needs_clarification", "SPATIAL_MISMATCH",
                    f"位置条件“{constraint}”与视觉回执“{evidence}”不一致。",
                    ["spatial_ok"]), None
        if observation.get("spatial_ok") is not True:
            return ("needs_clarification", "SPATIAL_UNVERIFIED",
                    f"位置条件“{constraint}”未被视觉明确验证（spatial_ok 必须为 true）。",
                    ["spatial_ok"]), None
    source_pose = _finite_xyz(observation.get("source_pose_m"))
    if (source_pose is None or not _non_empty_text(observation.get("source_id"))
            or not _non_empty_text(observation.get("source_label"))):
        return ("waiting_target", "SOURCE_MISSING",
                "缺少目标源位置或源位姿。", ["source_pose"]), None
    if not (_non_empty_text(observation.get("frame_id"))
            and _non_empty_text(observation.get("image_sha256"))
            and observation.get("observed_at")):
        return ("waiting_target", "TARGET_PROVENANCE_MISSING",
                "缺少目标观察的图像来源证据。", ["target_provenance"]), None
    if observation.get("calibration_revision") != config_revision:
        return ("failed", "CALIBRATION_REVISION_MISMATCH",
                "目标观察与交付点配置的标定版本不一致。", ["calibration_revision"]), None
    try:
        observed_at = _parse_time(observation.get("observed_at"))
    except (ValueError, TypeError):
        return ("waiting_target", "OBSERVATION_TIME_INVALID",
                "目标观察时间无效。", ["target_observation"]), None
    future_skew_s = (observed_at - now_dt).total_seconds()
    if future_skew_s > max_future_skew_s:
        return ("waiting_target", "OBSERVATION_FROM_FUTURE",
                "目标观察时间晚于当前时间且超过允许时钟偏差，请重新确认实物。",
                ["target_observation"]), None
    if (now_dt - observed_at).total_seconds() > max_age:
        return ("waiting_target", "OBSERVATION_STALE",
                "目标观察已过期，请重新确认实物。", ["target_observation"]), None
    if item.get("reference_kind") in ("pointing", "rank"):
        frame_id = frame.get("frame_id") if isinstance(frame, dict) else None
        frame_hash = frame.get("image_sha256") if isinstance(frame, dict) else None
        if (not _non_empty_text(frame_id) or not _non_empty_text(frame_hash)
                or frame_id != observation.get("frame_id")
                or frame_hash != observation.get("image_sha256")):
            return ("needs_clarification", "FRAME_MISMATCH",
                    "指代所用的图像与视觉结果不是同一帧；必须同时提供 frame_id 和 image_sha256。",
                    ["same_frame"]), None
    return None, {
        "target_id": target_id,
        "source_id": observation.get("source_id"),
        "source_label": observation.get("source_label"),
        "source_label_en": observation.get("source_label_en"),
        "source_pose_m": source_pose,
        "frame_id": observation.get("frame_id"),
        "image_sha256": observation.get("image_sha256"),
        "calibration_revision": observation.get("calibration_revision"),
        "observed_at": observation.get("observed_at"),
    }


def _station_unusable(station, reservations, goal_id):
    if station.get("enabled") is not True:
        return "交付点未启用"
    if station.get("reachable") is not True:
        return "执行侧未确认可达"
    if _finite_xy(station.get("center_xy_m")) is None:
        return "缺少米制中心坐标"
    occupancy = station.get("occupancy", "unknown")
    if occupancy != "free":
        return f"占用状态为 {occupancy}"
    holders = set(reservations.get(station["drop_id"], ()))
    holders.discard(goal_id)
    if len(holders) >= int(station.get("capacity", 1)):
        return "已被其他任务预约"
    return None


def _drop_info(station):
    return {
        "drop_id": station["drop_id"],
        "label": station.get("label"),
        "center_xy_m": deepcopy(station.get("center_xy_m")),
        "drop_region_m": deepcopy(station.get("drop_region_m")),
        "station_pose_m": deepcopy(station.get("station_pose_m")),
        "priority": station.get("priority"),
    }


def _customer_record(visitor_info):
    return {
        "visitor_id": visitor_info["visitor_id"],
        "service_position_xy_m": list(visitor_info["service_position_xy_m"]),
    }


def _select_for(goal_id, config, visitor_info, reservations, tie_epsilon_m, frozen):
    forced = frozen.get(goal_id)
    stations = config["stations"]
    if forced:
        station = next((item for item in stations if item["drop_id"] == forced), None)
        reason = "不在交付点配置中" if station is None else _station_unusable(station, reservations, goal_id)
        if reason is not None:
            return None, None, ("needs_clarification", "FROZEN_DROP_UNUSABLE",
                                f"已冻结的交付点 {forced} 当前不可用（{reason}）。", [])
        cx, cy = visitor_info["service_position_xy_m"]
        dx, dy = station["center_xy_m"]
        distance = round(math.hypot(cx - dx, cy - dy), 6)
        selection = {
            "customer": _customer_record(visitor_info),
            "candidates": [{"drop_id": forced, "label": station.get("label"),
                            "distance_m": distance, "status": "chosen",
                            "reason_zh": "沿用已冻结交付点"}],
            "chosen_drop_id": forced,
            "tie": False,
            "rule": "frozen",
            "frozen": True,
        }
        reservations.setdefault(forced, set()).add(goal_id)
        return selection, _drop_info(station), None

    raw = select_drop(stations, visitor_info["service_position_xy_m"],
                      reservations=reservations, tie_epsilon_m=tie_epsilon_m)
    chosen_id = raw["chosen_drop_id"]
    selection = {
        "customer": _customer_record(visitor_info),
        "candidates": raw["candidates"],
        "chosen_drop_id": chosen_id,
        "tie": raw["tie"],
        "rule": raw["rule"],
        "frozen": False,
    }
    if chosen_id is None:
        rejected = "；".join(f"{record['drop_id']}:{record['reason_zh']}"
                            for record in raw["candidates"] if record["status"] != "eligible")
        reason_zh = "没有可用交付点。" + (rejected or "请检查交付点配置与标定。")
        return selection, None, ("waiting_drop", "NO_DROP_AVAILABLE", reason_zh, ["drop_point"])
    station = next(item for item in stations if item["drop_id"] == chosen_id)
    reservations.setdefault(chosen_id, set()).add(goal_id)
    return selection, _drop_info(station), None


def _plan(understanding, target_observations, visitor_observation, stations_config, *,
          active_visitor_id, now, max_observation_age_s, max_future_skew_s,
          tie_epsilon_m, reservations, frozen):
    config = validate_stations_config(stations_config)
    now_dt = _parse_time(now)
    max_future_skew_s = _validate_future_skew(max_future_skew_s)
    reservations = {drop_id: set(goal_ids) for drop_id, goal_ids in (reservations or {}).items()}
    frozen = dict(frozen or {})
    target_observations = target_observations or []

    if not isinstance(understanding, dict):
        raise ValueError("INVALID_UNDERSTANDING")
    if "state" in understanding and understanding.get("state") != "ready":
        state = understanding.get("state")
        return {"status": "not_ready", "goals": [],
                "reason_code": "UNDERSTANDING_NOT_READY",
                "reason_zh": f"理解状态为 {state}，只有 ready 快照才能进入规划。"}
    session_id = understanding.get("session_id") or ""
    turn_id = understanding.get("turn_id") or ""
    order_version = understanding.get("order_version", 0)
    if type(order_version) is not int:
        order_version = 0
    frame = understanding.get("frame") if isinstance(understanding.get("frame"), dict) else None
    tasks = understanding.get("tasks")
    if not isinstance(tasks, list):
        tasks = []

    config_revision = config.get("calibration_revision")
    revision_error = not _non_empty_text(config_revision)
    visitor_issue, visitor_info = _evaluate_visitor(
        visitor_observation, active_visitor_id, config_revision, revision_error,
        now_dt, max_observation_age_s, max_future_skew_s)

    used_targets = set()
    goals = []
    for task_index, task in enumerate(tasks, start=1):
        if not isinstance(task, dict) or task.get("operation") == "remove_item":
            continue
        quantity = task.get("quantity")
        if type(quantity) is not int or not 1 <= quantity <= 20:
            raise ValueError("INVALID_QUANTITY")
        item = {
            "item_id": task.get("item_id"),
            "display_name": task.get("display_name") or task.get("item_id"),
            "english_name": task.get("english_name"),
            "visual_attributes": deepcopy(task.get("visual_attributes") or []),
            "spatial_constraint": deepcopy(task.get("spatial_constraint")),
            "reference_kind": task.get("reference_kind") or "item",
        }
        for unit_index in range(1, quantity + 1):
            goal_id = (f"{session_id}:{turn_id}:v{order_version}:"
                       f"t{task_index}:{item['item_id']}:{unit_index}")
            issues = []
            target_info = None
            selection = None
            drop_info = None
            if revision_error:
                issues.append(("failed", "CALIBRATION_REVISION_MISSING",
                               "交付点配置缺少标定版本，禁止规划。", ["calibration_revision"]))
            else:
                observation = None
                candidate_issue = None
                for candidate in target_observations:
                    if not isinstance(candidate, dict):
                        continue
                    if candidate.get("target_id") in used_targets:
                        continue
                    if candidate.get("item_id") != item["item_id"]:
                        continue
                    if candidate.get("unique") is not True:
                        continue
                    issue, info = _evaluate_target(
                        candidate, item, frame, config_revision, now_dt,
                        max_observation_age_s, max_future_skew_s)
                    if issue is not None:
                        if candidate_issue is None:
                            candidate_issue = issue
                        continue
                    observation, target_info = candidate, info
                    break
                if observation is None:
                    issues.append(candidate_issue or
                                  ("waiting_target", "TARGET_MISSING",
                                   f"缺少第 {unit_index} 件物品的可用唯一目标观察。",
                                   [f"target_unit_{unit_index}"]))
                else:
                    used_targets.add(observation.get("target_id"))
                if visitor_issue is not None:
                    issues.append(visitor_issue)
                if not issues and target_info and visitor_info:
                    selection, drop_info, drop_issue = _select_for(
                        goal_id, config, visitor_info, reservations, tie_epsilon_m, frozen)
                    if drop_issue is not None:
                        issues.append(drop_issue)

            issues.sort(key=lambda issue: _PRIORITY[issue[0]])
            if issues:
                status, reason_code, reason_zh, _ = issues[0]
                missing = sorted({entry for issue in issues for entry in issue[3]})
            else:
                status, reason_code, reason_zh = "task_ready", None, ""
                missing = []
            completion = {}
            if status == "task_ready":
                completion = {
                    "condition_zh": f"物品已释放并稳定放置在 {drop_info['drop_id']} 区域内。",
                    "condition_en": f"The item is released and rests stably inside {drop_info['drop_id']}.",
                }
            goal = TaskGoal(
                goal_id=goal_id,
                session_id=session_id,
                turn_id=turn_id,
                order_version=order_version,
                active_visitor_id=active_visitor_id,
                item=item,
                quantity=1,
                unit_index=unit_index,
                units_total=quantity,
                status=status,
                reason_code=reason_code,
                reason_zh=reason_zh,
                missing=missing,
                target=target_info,
                drop=drop_info,
                selection=selection,
                completion=completion,
            )
            if status == "task_ready":
                instructions = build_instructions(goal.to_dict())
                goal.instruction_zh = instructions["instruction_zh"]
                goal.instruction_en = instructions["instruction_en"]
            goals.append(goal.to_dict())

    all_ready = bool(goals) and all(goal["status"] == "task_ready" for goal in goals)
    return {"status": "task_ready" if all_ready else "not_ready", "goals": goals}


def plan_delivery(understanding, target_observations, visitor_observation, stations_config, *,
                  active_visitor_id, now, max_observation_age_s=30.0,
                  max_future_skew_s=DEFAULT_MAX_FUTURE_SKEW_S,
                  tie_epsilon_m=0.01, reservations=None):
    return _plan(understanding, target_observations, visitor_observation, stations_config,
                 active_visitor_id=active_visitor_id, now=now,
                 max_observation_age_s=max_observation_age_s,
                 max_future_skew_s=max_future_skew_s,
                 tie_epsilon_m=tie_epsilon_m, reservations=reservations, frozen=None)


class TaskPlanner:
    """带预约与冻结的离线规划器；不执行运动。"""

    def __init__(self, stations_config, *, tie_epsilon_m=0.01,
                 max_future_skew_s=DEFAULT_MAX_FUTURE_SKEW_S):
        self._config = validate_stations_config(stations_config)
        self._tie_epsilon_m = tie_epsilon_m
        self._max_future_skew_s = _validate_future_skew(max_future_skew_s)
        self._reservations = {}
        self._frozen = {}
        self._last_plan = {}
        self._goal_meta = {}

    @property
    def stations_config(self):
        return deepcopy(self._config)

    def _release_goal(self, goal_id):
        drop_id = self._frozen.pop(goal_id, None)
        if drop_id is not None:
            holders = self._reservations.get(drop_id)
            if holders is not None:
                holders.discard(goal_id)
                if not holders:
                    self._reservations.pop(drop_id, None)

    def _supersede_older_versions(self, session_id, turn_id, order_version):
        for goal_id, meta in list(self._goal_meta.items()):
            if (meta["session_id"] == session_id and meta["turn_id"] == turn_id
                    and meta["order_version"] < order_version):
                self._release_goal(goal_id)
                self._last_plan.pop(goal_id, None)
                self._goal_meta.pop(goal_id, None)

    def plan(self, understanding, target_observations, visitor_observation, *,
             active_visitor_id, now, max_observation_age_s=30.0):
        if isinstance(understanding, dict):
            session_id = understanding.get("session_id") or ""
            turn_id = understanding.get("turn_id") or ""
            order_version = understanding.get("order_version", 0)
            if type(order_version) is not int:
                order_version = 0
            if "state" not in understanding or understanding.get("state") == "ready":
                self._supersede_older_versions(session_id, turn_id, order_version)
        result = _plan(understanding, target_observations, visitor_observation, self._config,
                       active_visitor_id=active_visitor_id, now=now,
                       max_observation_age_s=max_observation_age_s,
                       max_future_skew_s=self._max_future_skew_s,
                       tie_epsilon_m=self._tie_epsilon_m,
                       reservations=self._reservations, frozen=self._frozen)
        if not result["goals"] and result.get("reason_code") == "UNDERSTANDING_NOT_READY":
            return deepcopy(result)
        self._last_plan = {goal["goal_id"]: deepcopy(goal) for goal in result["goals"]}
        for goal in result["goals"]:
            self._goal_meta[goal["goal_id"]] = {
                "session_id": goal.get("session_id") or "",
                "turn_id": goal.get("turn_id") or "",
                "order_version": goal.get("order_version", 0),
            }
        return deepcopy(result)

    def confirm(self, goal_id):
        goal = self._last_plan.get(goal_id)
        if goal is None or goal.get("status") != "task_ready" or not goal.get("drop"):
            return {"ok": False, "goal_id": goal_id, "reason": "GOAL_NOT_READY"}
        drop_id = goal["drop"]["drop_id"]
        capacity = next(station["capacity"] for station in self._config["stations"]
                        if station["drop_id"] == drop_id)
        holders = self._reservations.setdefault(drop_id, set())
        if len(holders - {goal_id}) >= capacity:
            return {"ok": False, "goal_id": goal_id, "reason": "DROP_UNAVAILABLE"}
        holders.add(goal_id)
        self._frozen[goal_id] = drop_id
        goal["selection"]["frozen"] = True
        self._last_plan[goal_id] = goal
        return {"ok": True, "goal_id": goal_id, "drop_id": drop_id}

    def release(self, goal_id):
        self._release_goal(goal_id)

    def is_reserved(self, drop_id):
        return bool(self._reservations.get(drop_id))
