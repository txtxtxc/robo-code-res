"""确定性交付点选择：在 world_root 米制平面上取离客户最近的可用点。"""
import math


def _finite_xy(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    x, y = value
    for item in (x, y):
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            return None
    return float(x), float(y)


def _distance(customer, station_xy):
    if customer is None or station_xy is None:
        return None
    return round(math.hypot(customer[0] - station_xy[0], customer[1] - station_xy[1]), 6)


def _rejection_reason(station, xy, reservations, ignore_goal):
    if station.get("enabled") is not True:
        return "DISABLED", "交付点未启用"
    if station.get("reachable") is not True:
        return "UNREACHABLE", "执行侧未确认可达"
    if xy is None:
        return "COORDINATE_MISSING", "缺少米制中心坐标"
    occupancy = station.get("occupancy", "unknown")
    if occupancy == "occupied":
        return "OCCUPIED", "交付点已被占用"
    if occupancy == "blocked":
        return "BLOCKED", "交付点通道被阻塞"
    if occupancy != "free":
        return "OCCUPANCY_UNKNOWN", "交付点占用状态未知"
    holders = set(reservations.get(station["drop_id"], ()))
    if ignore_goal is not None:
        holders.discard(ignore_goal)
    if len(holders) >= int(station.get("capacity", 1)):
        return "RESERVED", "交付点已被其他任务预约"
    return None, ""


def select_drop(stations, customer_xy, *, reservations=None, tie_epsilon_m=0.01, ignore_goal=None):
    """返回选择记录；customer_xy 与站点坐标都必须是 world_root 米制。"""
    reservations = reservations or {}
    customer = _finite_xy(customer_xy)
    by_id = {station["drop_id"]: station for station in stations}
    candidates = []
    eligible = []
    for station in stations:
        xy = _finite_xy(station.get("center_xy_m"))
        record = {
            "drop_id": station["drop_id"],
            "label": station.get("label"),
            "distance_m": _distance(customer, xy),
            "status": "eligible",
            "reason_zh": "",
        }
        reason_code, reason_zh = _rejection_reason(station, xy, reservations, ignore_goal)
        if reason_code is not None:
            record["status"] = reason_code
            record["reason_zh"] = reason_zh
        else:
            eligible.append(record)
        candidates.append(record)

    chosen_id = None
    tie = False
    rule = None
    if eligible:
        best_distance = min(record["distance_m"] for record in eligible)
        near = [record for record in eligible
                if abs(record["distance_m"] - best_distance) <= tie_epsilon_m]
        if len(near) > 1:
            chosen = min(near, key=lambda r: (by_id[r["drop_id"]].get("priority", 999), r["drop_id"]))
            tie = True
            rule = "nearest_xy_priority_tiebreak"
        else:
            chosen = near[0]
            rule = "nearest_xy"
        chosen["status"] = "chosen"
        chosen["reason_zh"] = "选为最近可用交付点"
        chosen_id = chosen["drop_id"]

    return {
        "customer_xy_m": list(customer) if customer is not None else None,
        "candidates": candidates,
        "chosen_drop_id": chosen_id,
        "tie": tie,
        "rule": rule,
        "frozen": False,
    }
