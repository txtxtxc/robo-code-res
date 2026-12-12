"""离线任务规划器测试：选点、冻结、标定与提示词；无网络、无设备、无模型。"""
import unittest
from pathlib import Path

from visual_language_agent.agent import UnderstandingAgent
from visual_language_agent.task_planner import (
    TaskPlanner,
    load_stations_config,
    plan_delivery,
    validate_stations_config,
)
from visual_language_agent.task_prompt_builder import build_instructions

REV = "cal-test-1"
NOW = "2026-12-12T10:00:00+08:00"
FRAME = {"frame_id": "f1", "image_sha256": "sha-f1"}


def station(drop_id, priority, center, *, enabled=True, reachable=True,
            occupancy="free", capacity=1):
    region = pose = None
    if center is not None:
        x, y = center
        region = [[x - 0.1, y - 0.1], [x + 0.1, y - 0.1], [x + 0.1, y + 0.1]]
        pose = {"x": x, "y": y, "z": 0.75}
    return {"drop_id": drop_id, "label": f"交付区 {drop_id}", "priority": priority,
            "enabled": enabled, "center_xy_m": list(center) if center is not None else None,
            "drop_region_m": region, "station_pose_m": pose,
            "reachable": reachable, "occupancy": occupancy, "capacity": capacity}


def make_stations(**overrides):
    specs = {
        "D1": {"priority": 1, "center": (0.0, 0.0)},
        "D2": {"priority": 2, "center": (2.0, 0.0)},
        "D3": {"priority": 3, "center": (4.0, 0.0)},
    }
    for drop_id, override in overrides.items():
        specs[drop_id].update(override)
    return [station(drop_id, spec["priority"], spec["center"],
                    **{key: value for key, value in spec.items() if key not in ("priority", "center")})
            for drop_id, spec in specs.items()]


def default_config(*, revision=REV, stations=None):
    return {"schema_version": 1, "frame": "world_root", "units": "m",
            "calibration_revision": revision,
            "stations": stations if stations is not None else make_stations()}


def understanding(quantity=1, *, item_id="sprite", display_name="雪碧",
                  english_name="sprite", reference_kind="item", frame=None,
                  session_id="s1", turn_id="t1", order_version=0, **extra_task):
    task = {"item_id": item_id, "display_name": display_name,
            "english_name": english_name, "quantity": quantity,
            "operation": "set_quantity", "skill": "deliver",
            "reference_kind": reference_kind}
    task.update(extra_task)
    return {"state": "ready", "session_id": session_id, "turn_id": turn_id,
            "order_version": order_version, "frame": frame, "tasks": [task]}


def target(target_id="T1", *, item_id="sprite", unique=True, source_id="S2",
           source_label="左侧供料区域 S2", pose=(1.0, 0.2, 0.9),
           frame_id="f1", digest="sha-f1", revision=REV,
           observed_at=NOW, **extra):
    return {"target_id": target_id, "item_id": item_id, "unique": unique,
            "frame": "world_root", "units": "m",
            "source_id": source_id, "source_label": source_label,
            "source_pose_m": {"x": pose[0], "y": pose[1], "z": pose[2]} if pose else None,
            "frame_id": frame_id, "image_sha256": digest,
            "calibration_revision": revision, "observed_at": observed_at,
            "attributes_verified": True, "spatial_ok": True, **extra}


def visitor(xy=(0.0, 0.0), *, visitor_id="v1", revision=REV, observed_at=NOW, **extra):
    return {"visitor_id": visitor_id, "session_id": "s1",
            "frame": "world_root", "units": "m",
            "service_position_xy_m": list(xy) if xy is not None else None,
            "calibration_revision": revision, "observed_at": observed_at, **extra}


class TaskPlannerTest(unittest.TestCase):
    def test_invalid_first_candidate_does_not_hide_valid_target(self):
        for invalid in (target("old", observed_at="2026-12-12T09:00:00+08:00"),
                        target("uncalibrated", revision="other"),
                        target("missing-pose", pose=None)):
            with self.subTest(invalid=invalid["target_id"]):
                result = self.plan(targets=[invalid, target("valid")])
                self.assertEqual(result["status"], "task_ready")
                self.assertEqual(result["goals"][0]["target"]["target_id"], "valid")

    def test_invalid_observation_does_not_reserve_same_target_id(self):
        result = self.plan(targets=[target("T1", pose=None), target("T1")])
        self.assertEqual(result["status"], "task_ready")

    def test_each_unit_still_requires_a_distinct_valid_target(self):
        result = self.plan(request=understanding(quantity=2),
                           targets=[target("bad", pose=None), target("T1")])
        self.assertEqual(result["goals"][0]["status"], "task_ready")
        self.assertEqual(result["goals"][1]["reason_code"], "SOURCE_MISSING")

    def test_structured_visual_attributes_survive_planning(self):
        attrs = {"color": ["红色"]}
        result = self.plan(request=understanding(visual_attributes=attrs))
        self.assertEqual(result["goals"][0]["item"]["visual_attributes"], attrs)
        result["goals"][0]["item"]["visual_attributes"]["color"].append("绿色")
        self.assertEqual(attrs, {"color": ["红色"]})

    def plan(self, config=None, *, request=None, targets=None, sighting=None, **kwargs):
        return plan_delivery(
            request or understanding(),
            targets if targets is not None else [target()],
            sighting if sighting is not None else visitor(),
            config or default_config(),
            active_visitor_id="v1", now=NOW, **kwargs)

    def test_nearest_point_for_three_customer_zones(self):
        for customer_xy, expected in (((0.2, 0.0), "D1"),
                                      ((1.8, 0.0), "D2"),
                                      ((3.9, 0.0), "D3")):
            result = self.plan(sighting=visitor(customer_xy))
            self.assertEqual(result["status"], "task_ready")
            self.assertEqual(result["goals"][0]["drop"]["drop_id"], expected)

    def test_occupied_nearest_falls_back_to_next(self):
        result = self.plan(default_config(stations=make_stations(D2={"occupancy": "occupied"})),
                           sighting=visitor((1.8, 0.0)))
        goal = result["goals"][0]
        self.assertEqual(goal["status"], "task_ready")
        self.assertEqual(goal["drop"]["drop_id"], "D1")
        statuses = {record["drop_id"]: record["status"] for record in goal["selection"]["candidates"]}
        self.assertEqual(statuses["D2"], "OCCUPIED")

    def test_excludes_disabled_unreachable_unknown_blocked(self):
        config = default_config(stations=make_stations(
            D1={"enabled": False},
            D2={"reachable": False},
            D3={"occupancy": "blocked"}))
        result = self.plan(config, sighting=visitor((0.0, 0.0)))
        goal = result["goals"][0]
        self.assertEqual(goal["status"], "waiting_drop")
        self.assertEqual(goal["reason_code"], "NO_DROP_AVAILABLE")
        statuses = {record["drop_id"]: record["status"] for record in goal["selection"]["candidates"]}
        self.assertEqual(statuses["D1"], "DISABLED")
        self.assertEqual(statuses["D2"], "UNREACHABLE")
        self.assertEqual(statuses["D3"], "BLOCKED")

        unknown = self.plan(default_config(stations=make_stations(D1={"occupancy": "unknown"})),
                            sighting=visitor((0.0, 0.0)))
        self.assertEqual(unknown["goals"][0]["drop"]["drop_id"], "D2")
        statuses = {record["drop_id"]: record["status"]
                    for record in unknown["goals"][0]["selection"]["candidates"]}
        self.assertEqual(statuses["D1"], "OCCUPANCY_UNKNOWN")

    def test_distance_tie_resolved_by_priority(self):
        result = self.plan(sighting=visitor((3.0, 0.0)))
        goal = result["goals"][0]
        self.assertEqual(goal["drop"]["drop_id"], "D2")
        self.assertTrue(goal["selection"]["tie"])
        self.assertEqual(goal["selection"]["rule"], "nearest_xy_priority_tiebreak")

    def test_customer_move_before_and_after_confirm(self):
        planner = TaskPlanner(default_config())
        first = planner.plan(understanding(), [target()], visitor((0.2, 0.0)),
                             active_visitor_id="v1", now=NOW)
        goal_id = first["goals"][0]["goal_id"]
        self.assertEqual(first["goals"][0]["drop"]["drop_id"], "D1")
        moved = planner.plan(understanding(), [target()], visitor((3.9, 0.0)),
                             active_visitor_id="v1", now=NOW)
        self.assertEqual(moved["goals"][0]["drop"]["drop_id"], "D3")
        back = planner.plan(understanding(), [target()], visitor((0.2, 0.0)),
                            active_visitor_id="v1", now=NOW)
        self.assertEqual(back["goals"][0]["drop"]["drop_id"], "D1")

        confirmed = planner.confirm(goal_id)
        self.assertEqual(confirmed, {"ok": True, "goal_id": goal_id, "drop_id": "D1"})
        frozen = planner.plan(understanding(), [target()], visitor((3.9, 0.0)),
                              active_visitor_id="v1", now=NOW)
        self.assertEqual(frozen["goals"][0]["drop"]["drop_id"], "D1")
        self.assertTrue(frozen["goals"][0]["selection"]["frozen"])
        self.assertTrue(planner.is_reserved("D1"))

        planner.release(goal_id)
        self.assertFalse(planner.is_reserved("D1"))
        released = planner.plan(understanding(), [target()], visitor((3.9, 0.0)),
                                active_visitor_id="v1", now=NOW)
        self.assertEqual(released["goals"][0]["drop"]["drop_id"], "D3")

    def test_calibration_revision_missing_fails_goal(self):
        result = self.plan(default_config(revision=None))
        goal = result["goals"][0]
        self.assertEqual(goal["status"], "failed")
        self.assertEqual(goal["reason_code"], "CALIBRATION_REVISION_MISSING")
        self.assertIsNone(goal["instruction_zh"])
        self.assertIsNone(goal["drop"])

    def test_calibration_revision_mismatch_fails_goal(self):
        visitor_result = self.plan(sighting=visitor((0.0, 0.0), revision="cal-other"))
        self.assertEqual(visitor_result["goals"][0]["status"], "failed")
        self.assertEqual(visitor_result["goals"][0]["reason_code"],
                         "CALIBRATION_REVISION_MISMATCH")

        target_result = self.plan(targets=[target(revision="cal-other")])
        self.assertEqual(target_result["goals"][0]["status"], "failed")
        self.assertEqual(target_result["goals"][0]["reason_code"],
                         "CALIBRATION_REVISION_MISMATCH")

    def test_stale_observations_are_not_used(self):
        stale = "2026-12-12T09:55:00+08:00"
        target_result = self.plan(targets=[target(observed_at=stale)])
        self.assertEqual(target_result["goals"][0]["status"], "waiting_target")
        self.assertEqual(target_result["goals"][0]["reason_code"], "OBSERVATION_STALE")

        visitor_result = self.plan(sighting=visitor((0.0, 0.0), observed_at=stale))
        self.assertEqual(visitor_result["goals"][0]["status"], "waiting_visitor")
        self.assertEqual(visitor_result["goals"][0]["reason_code"], "OBSERVATION_STALE")

    def test_missing_source_or_provenance_keeps_waiting(self):
        no_id = self.plan(targets=[target(source_id=None)])
        self.assertEqual(no_id["goals"][0]["reason_code"], "SOURCE_MISSING")
        no_pose = self.plan(targets=[target(pose=None)])
        self.assertEqual(no_pose["goals"][0]["reason_code"], "SOURCE_MISSING")
        no_digest = self.plan(targets=[target(digest=None)])
        self.assertEqual(no_digest["goals"][0]["reason_code"], "TARGET_PROVENANCE_MISSING")

    def test_visual_attributes_need_verification(self):
        request = understanding(visual_attributes=["长得像老虎"])
        result = self.plan(request=request, targets=[target(attributes_verified=False)])
        goal = result["goals"][0]
        self.assertEqual(goal["status"], "needs_clarification")
        self.assertEqual(goal["reason_code"], "ATTRIBUTES_UNVERIFIED")

    def test_spatial_constraint_requires_explicit_verification(self):
        request = understanding(spatial_constraint={"relation": "left", "raw_text": "左边"})
        missing = self.plan(request=request, targets=[target(spatial_ok=None)])
        self.assertEqual(missing["goals"][0]["status"], "needs_clarification")
        self.assertEqual(missing["goals"][0]["reason_code"], "SPATIAL_UNVERIFIED")

        denied = self.plan(request=request, targets=[target(spatial_ok=False)])
        self.assertEqual(denied["goals"][0]["reason_code"], "SPATIAL_UNVERIFIED")

        wrong_side = self.plan(request=request, targets=[target(
            spatial_ok=True, spatial_constraint={"relation": "right"})])
        self.assertEqual(wrong_side["goals"][0]["reason_code"], "SPATIAL_MISMATCH")

        verified = self.plan(request=request, targets=[target(
            spatial_ok=True, spatial_constraint={"relation": "left"})])
        self.assertEqual(verified["goals"][0]["status"], "task_ready")

    def test_observation_coordinates_must_be_world_root_meters(self):
        wrong_target_frame = target()
        wrong_target_frame.update({"frame": "camera"})
        frame_result = self.plan(targets=[wrong_target_frame])
        self.assertEqual(frame_result["goals"][0]["status"], "failed")
        self.assertEqual(frame_result["goals"][0]["reason_code"],
                         "OBSERVATION_FRAME_MISMATCH")

        wrong_target_units = target()
        wrong_target_units.update({"units": "px"})
        units_result = self.plan(targets=[wrong_target_units])
        self.assertEqual(units_result["goals"][0]["reason_code"],
                         "OBSERVATION_UNITS_MISMATCH")

        wrong_visitor = visitor((0.0, 0.0))
        wrong_visitor.update({"frame": "camera"})
        visitor_result = self.plan(sighting=wrong_visitor)
        self.assertEqual(visitor_result["goals"][0]["status"], "failed")
        self.assertEqual(visitor_result["goals"][0]["reason_code"],
                         "OBSERVATION_FRAME_MISMATCH")

    def test_future_observations_are_rejected(self):
        far_future = "2099-01-01T00:00:00+08:00"
        target_result = self.plan(targets=[target(observed_at=far_future)])
        self.assertEqual(target_result["goals"][0]["status"], "waiting_target")
        self.assertEqual(target_result["goals"][0]["reason_code"],
                         "OBSERVATION_FROM_FUTURE")

        visitor_result = self.plan(sighting=visitor((0.0, 0.0), observed_at=far_future))
        self.assertEqual(visitor_result["goals"][0]["status"], "waiting_visitor")
        self.assertEqual(visitor_result["goals"][0]["reason_code"],
                         "OBSERVATION_FROM_FUTURE")

        near_future = "2026-12-12T10:00:03+08:00"
        tolerated = self.plan(targets=[target(observed_at=near_future)],
                              sighting=visitor((0.0, 0.0), observed_at=near_future))
        self.assertEqual(tolerated["status"], "task_ready")
        strict = self.plan(targets=[target(observed_at=near_future)],
                           sighting=visitor((0.0, 0.0), observed_at=near_future),
                           max_future_skew_s=1.0)
        self.assertEqual(strict["goals"][0]["reason_code"], "OBSERVATION_FROM_FUTURE")

    def test_goal_ids_include_order_version_and_task_position(self):
        planner = TaskPlanner(default_config())
        v0 = planner.plan(understanding(order_version=0), [target()], visitor((0.2, 0.0)),
                          active_visitor_id="v1", now=NOW)
        old_id = v0["goals"][0]["goal_id"]
        self.assertEqual(v0["goals"][0]["drop"]["drop_id"], "D1")
        self.assertTrue(planner.confirm(old_id)["ok"])
        self.assertTrue(planner.is_reserved("D1"))

        v1 = planner.plan(understanding(order_version=1), [target()], visitor((3.9, 0.0)),
                          active_visitor_id="v1", now=NOW)
        new_id = v1["goals"][0]["goal_id"]
        self.assertNotEqual(old_id, new_id)
        self.assertEqual(v1["goals"][0]["drop"]["drop_id"], "D3")
        self.assertFalse(planner.is_reserved("D1"))
        self.assertFalse(planner.confirm(old_id)["ok"])

        duplicate = understanding()
        duplicate["tasks"].append(dict(duplicate["tasks"][0]))
        result = plan_delivery(duplicate, [target("T1"), target("T2")], visitor(),
                               default_config(), active_visitor_id="v1", now=NOW)
        self.assertEqual(len({goal["goal_id"] for goal in result["goals"]}), 2)

    def test_confirm_uses_internal_plan_not_mutable_return(self):
        planner = TaskPlanner(default_config())
        result = planner.plan(understanding(), [target()], visitor((0.2, 0.0)),
                              active_visitor_id="v1", now=NOW)
        goal = result["goals"][0]
        goal_id = goal["goal_id"]
        goal["drop"]["drop_id"] = "D3"
        goal["selection"]["chosen_drop_id"] = "D3"
        confirmed = planner.confirm(goal_id)
        self.assertEqual(confirmed, {"ok": True, "goal_id": goal_id, "drop_id": "D1"})
        frozen = planner.plan(understanding(), [target()], visitor((3.9, 0.0)),
                              active_visitor_id="v1", now=NOW)
        self.assertEqual(frozen["goals"][0]["drop"]["drop_id"], "D1")

    def test_non_ready_understanding_is_rejected(self):
        cancelled = understanding()
        cancelled["state"] = "cancelled"
        result = self.plan(request=cancelled)
        self.assertEqual(result["status"], "not_ready")
        self.assertEqual(result["goals"], [])
        self.assertEqual(result["reason_code"], "UNDERSTANDING_NOT_READY")

        legacy = understanding()
        legacy.pop("state")
        self.assertEqual(self.plan(request=legacy)["status"], "task_ready")

        planner = TaskPlanner(default_config())
        first = planner.plan(understanding(), [target()], visitor((0.2, 0.0)),
                             active_visitor_id="v1", now=NOW)
        old_id = first["goals"][0]["goal_id"]
        self.assertTrue(planner.confirm(old_id)["ok"])
        rejected = planner.plan(cancelled, [target()], visitor((0.2, 0.0)),
                                active_visitor_id="v1", now=NOW)
        self.assertEqual(rejected["reason_code"], "UNDERSTANDING_NOT_READY")
        self.assertTrue(planner.is_reserved("D1"))
        self.assertTrue(planner.confirm(old_id)["ok"])

    def test_cancelled_real_agent_snapshot_is_rejected(self):
        snapshot = UnderstandingAgent().start_turn("拿一瓶水", session_id="s1", turn_id="t1")
        self.assertEqual(snapshot["state"], "ready")
        snapshot["state"] = "cancelled"
        result = self.plan(request=snapshot)
        self.assertEqual(result["status"], "not_ready")
        self.assertEqual(result["reason_code"], "UNDERSTANDING_NOT_READY")

    def test_two_units_need_two_distinct_targets(self):
        request = understanding(quantity=2)
        single = self.plan(request=request, sighting=visitor((1.8, 0.0)))
        self.assertEqual(single["status"], "not_ready")
        self.assertEqual(single["goals"][0]["status"], "task_ready")
        self.assertEqual(single["goals"][1]["status"], "waiting_target")
        self.assertEqual(single["goals"][1]["reason_code"], "TARGET_MISSING")

        double = self.plan(request=request,
                           targets=[target("T1"), target("T2")],
                           sighting=visitor((1.8, 0.0)))
        self.assertEqual(double["status"], "task_ready")
        self.assertEqual([goal["target"]["target_id"] for goal in double["goals"]],
                         ["T1", "T2"])
        self.assertEqual(double["goals"][0]["drop"]["drop_id"], "D2")
        self.assertEqual(double["goals"][1]["drop"]["drop_id"], "D1")

    def test_frame_mismatch_for_pointing_reference(self):
        request = understanding(reference_kind="pointing",
                                frame={"frame_id": "f2", "image_sha256": "sha-f2"})
        result = self.plan(request=request)
        goal = result["goals"][0]
        self.assertEqual(goal["status"], "needs_clarification")
        self.assertEqual(goal["reason_code"], "FRAME_MISMATCH")

        matching = self.plan(request=understanding(reference_kind="pointing", frame=FRAME))
        self.assertEqual(matching["goals"][0]["status"], "task_ready")

    def test_pointing_requires_frame_hash(self):
        missing_hash = understanding(reference_kind="pointing",
                                     frame={"frame_id": "f1"})
        result = self.plan(request=missing_hash)
        self.assertEqual(result["goals"][0]["status"], "needs_clarification")
        self.assertEqual(result["goals"][0]["reason_code"], "FRAME_MISMATCH")

        wrong_hash = understanding(reference_kind="pointing",
                                   frame={"frame_id": "f1", "image_sha256": "sha-other"})
        result = self.plan(request=wrong_hash)
        self.assertEqual(result["goals"][0]["reason_code"], "FRAME_MISMATCH")

    def test_prompt_has_three_segments_and_no_world_coordinates(self):
        result = self.plan(sighting=visitor((1.8, 0.0)))
        goal = result["goals"][0]
        instruction_zh = goal["instruction_zh"]
        instruction_en = goal["instruction_en"]
        for text in ("目标：领取一瓶雪碧", "图中标为 T1", "源位置：左侧供料区域 S2",
                     "终止点：", "交付区 D2", "完成条件："):
            self.assertIn(text, instruction_zh)
        for text in ("Pick up one Sprite bottle marked T1", "delivery region D2",
                     "selected as the nearest available delivery point", "The task ends"):
            self.assertIn(text, instruction_en)
        for text in (instruction_zh, instruction_en):
            self.assertNotIn("world_root", text)
            self.assertNotIn("1.8", text)
            self.assertNotIn("2.0", text)
        built = build_instructions(goal)
        self.assertEqual(built["instruction_zh"], instruction_zh)
        self.assertEqual(built["instruction_en"], instruction_en)

    def test_frozen_prompt_does_not_claim_current_nearest(self):
        planner = TaskPlanner(default_config())
        first = planner.plan(understanding(), [target()], visitor((0.2, 0.0)),
                             active_visitor_id="v1", now=NOW)
        self.assertTrue(planner.confirm(first["goals"][0]["goal_id"])["ok"])
        frozen = planner.plan(understanding(), [target()], visitor((3.9, 0.0)),
                              active_visitor_id="v1", now=NOW)["goals"][0]
        self.assertEqual(frozen["drop"]["drop_id"], "D1")
        self.assertTrue(frozen["selection"]["frozen"])
        self.assertIn("确认任务时选定并已预约", frozen["instruction_zh"])
        self.assertNotIn("当前客户最近", frozen["instruction_zh"])
        self.assertIn("selected and reserved when the task was confirmed",
                      frozen["instruction_en"])
        self.assertNotIn("nearest available delivery point", frozen["instruction_en"])

    def test_example_config_is_disabled_and_uncalibrated(self):
        path = Path(__file__).resolve().parents[2] / "visual_language_agent" / "delivery_stations.example.json"
        config = load_stations_config(str(path))
        self.assertIsNone(config["calibration_revision"])
        self.assertTrue(all(station["enabled"] is False for station in config["stations"]))
        result = self.plan(config)
        self.assertEqual(result["goals"][0]["status"], "failed")
        self.assertEqual(result["goals"][0]["reason_code"], "CALIBRATION_REVISION_MISSING")

    def test_preview_never_authorizes_execution(self):
        goal = self.plan()["goals"][0]
        self.assertEqual(goal["status"], "task_ready")
        self.assertFalse(goal["execution_authorized"])
        self.assertFalse(goal["physbrain_called"])
        self.assertTrue(goal["preview_only"])

    def test_visitor_missing_or_mismatched(self):
        missing = plan_delivery(understanding(), [target()], None, default_config(),
                                active_visitor_id="v1", now=NOW)
        self.assertEqual(missing["goals"][0]["status"], "waiting_visitor")
        self.assertEqual(missing["goals"][0]["reason_code"], "VISITOR_MISSING")

        no_position = self.plan(sighting=visitor(None))
        self.assertEqual(no_position["goals"][0]["reason_code"], "VISITOR_MISSING")

        mismatched = self.plan(sighting=visitor((0.0, 0.0), visitor_id="v2"))
        self.assertEqual(mismatched["goals"][0]["status"], "needs_clarification")
        self.assertEqual(mismatched["goals"][0]["reason_code"], "VISITOR_MISMATCH")

    def test_multiple_items_produce_separate_goals(self):
        request = {"session_id": "s1", "turn_id": "t1", "order_version": 0,
                   "frame": None, "tasks": [
                       {"item_id": "sprite", "display_name": "雪碧", "english_name": "sprite",
                        "quantity": 1, "operation": "set_quantity", "skill": "deliver",
                        "reference_kind": "item"},
                       {"item_id": "water", "display_name": "水", "english_name": "water",
                        "quantity": 1, "operation": "set_quantity", "skill": "deliver",
                        "reference_kind": "item"}]}
        result = self.plan(request=request,
                           targets=[target("T1"), target("T2", item_id="water", source_id="S1")])
        self.assertEqual(result["status"], "task_ready")
        self.assertEqual(len(result["goals"]), 2)
        self.assertEqual(result["goals"][0]["target"]["target_id"], "T1")
        self.assertEqual(result["goals"][1]["target"]["target_id"], "T2")
        self.assertNotEqual(result["goals"][0]["goal_id"], result["goals"][1]["goal_id"])

    def test_confirmed_reservation_blocks_new_goal(self):
        planner = TaskPlanner(default_config())
        first = planner.plan(understanding(turn_id="t1"), [target()], visitor((1.8, 0.0)),
                             active_visitor_id="v1", now=NOW)
        self.assertEqual(first["goals"][0]["drop"]["drop_id"], "D2")
        self.assertEqual(planner.confirm(first["goals"][0]["goal_id"])["ok"], True)
        second = planner.plan(understanding(turn_id="t2"), [target("T2")], visitor((1.8, 0.0)),
                              active_visitor_id="v1", now=NOW)
        self.assertEqual(second["goals"][0]["drop"]["drop_id"], "D1")

    def test_remove_item_entries_are_not_deliveries(self):
        request = understanding()
        request["tasks"][0].update(operation="remove_item", quantity=0)
        result = self.plan(request=request)
        self.assertEqual(result["goals"], [])
        self.assertEqual(result["status"], "not_ready")

    def test_invalid_station_config_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_stations_config({"frame": "world_root", "units": "m",
                                      "calibration_revision": REV,
                                      "stations": [station("D1", 1, None, enabled=True)]})
        with self.assertRaises(ValueError):
            validate_stations_config({"frame": "camera", "units": "m",
                                      "calibration_revision": REV,
                                      "stations": make_stations()})
        with self.assertRaises(ValueError):
            validate_stations_config({"frame": "world_root", "units": "px",
                                      "calibration_revision": REV,
                                      "stations": make_stations()})
        with self.assertRaises(ValueError):
            validate_stations_config({"frame": "world_root", "units": "m",
                                      "calibration_revision": REV,
                                      "stations": make_stations()[:2]})


if __name__ == "__main__":
    unittest.main()
