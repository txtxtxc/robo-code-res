"""离线任务规划演示；D1-D3 为模拟坐标，不接真实视觉、模型或机器人。"""
from .task_planner import plan_delivery

REVISION = "demo-calibration"
NOW = "2026-12-12T10:00:00+08:00"


def _station(drop_id, priority, x, y):
    return {"drop_id": drop_id, "label": f"交付区 {drop_id}", "priority": priority,
            "enabled": True, "center_xy_m": [x, y],
            "drop_region_m": [[x - 0.2, y - 0.2], [x + 0.2, y - 0.2], [x + 0.2, y + 0.2]],
            "station_pose_m": {"x": x, "y": y, "z": 0.75},
            "reachable": True, "occupancy": "free", "capacity": 1}


def stations_config():
    return {"schema_version": 1, "frame": "world_root", "units": "m",
            "calibration_revision": REVISION,
            "stations": [_station("D1", 1, 0.0, 0.0),
                         _station("D2", 2, 2.5, 0.0),
                         _station("D3", 3, 5.0, 0.0)]}


def understanding(turn_id="demo-1"):
    return {"state": "ready", "session_id": "demo", "turn_id": turn_id, "order_version": 0,
            "frame": None,
            "tasks": [{"item_id": "sprite", "display_name": "雪碧", "english_name": "sprite",
                       "quantity": 1, "operation": "set_quantity", "skill": "deliver",
                       "reference_kind": "item"}]}


def target():
    return {"target_id": "T1", "item_id": "sprite", "unique": True,
            "frame": "world_root", "units": "m",
            "source_id": "S2", "source_label": "左侧供料区域 S2",
            "source_label_en": "left supply area S2",
            "source_pose_m": {"x": 1.0, "y": 0.2, "z": 0.9},
            "frame_id": "f1", "image_sha256": "demo-frame",
            "calibration_revision": REVISION, "observed_at": NOW,
            "attributes_verified": True, "spatial_ok": True}


def visitor(x, y):
    return {"visitor_id": "v1", "session_id": "demo",
            "frame": "world_root", "units": "m",
            "service_position_xy_m": [x, y],
            "calibration_revision": REVISION, "observed_at": NOW}


def main():
    print("离线任务规划演示：D1-D3 为模拟坐标，未现场标定。")
    print("不接真实视觉、不调用 PhysBrain、不控制机器人。\n")
    for index, (x, y) in enumerate(((0.3, 0.0), (2.4, 0.1), (4.8, 0.0)), start=1):
        result = plan_delivery(understanding(f"demo-{index}"), [target()], visitor(x, y),
                               stations_config(), active_visitor_id="v1", now=NOW)
        goal = result["goals"][0]
        drop_id = (goal.get("drop") or {}).get("drop_id")
        records = (goal.get("selection") or {}).get("candidates") or []
        distances = ", ".join(f"{record['drop_id']}={record['distance_m']}m"
                              for record in records if record["distance_m"] is not None)
        print(f"客户位置 ({x}, {y}) m：状态 {goal['status']}，选中 {drop_id}")
        print(f"  距离：{distances}")
        print(f"  中文：{goal['instruction_zh']}")
        print(f"  英文：{goal['instruction_en']}")
        print(f"  execution_authorized={goal['execution_authorized']}，"
              f"physbrain_called={goal['physbrain_called']}，preview_only={goal['preview_only']}\n")


if __name__ == "__main__":
    main()
