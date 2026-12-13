"""执行反馈 → 前台屏事件的桥：映射规则 + 不新增事件名 + 与 la mock 跑通闭环。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from zhike import protocol  # noqa: E402
from zhike.infrastructure.robot_link import (  # noqa: E402
    RobotLink, ScreenSink, reason_from)
from zhike.orchestration.mock_run import build_command, load_config  # noqa: E402
from zhike.orchestration.state import FaceState  # noqa: E402


class Recorder:
    """代替 HTTP：把事件直接喂同一个 FaceState，等价于 /api/event 收到同样字典。"""

    def __init__(self, machine=None):
        self.machine = machine or FaceState(require_presentation=False)
        self.events = []

    def __call__(self, event):
        self.events.append(dict(event))
        return self.machine.apply(event)


def fb(state, **kwargs):
    out = {"state": state}
    out.update(kwargs)
    return out


def confirm(machine):
    snapshot = machine.snapshot()
    machine.apply({"type": "confirmed", "session_id": snapshot["session_id"],
                   "order_version": snapshot["order_version"],
                   "confirmation_id": snapshot["confirmation_id"]})


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.rec = Recorder()
        self.link = RobotLink(adapter=None, sink=self.rec, clock=lambda: 1000)

    def test_control_completion_waits_for_delivery_verification(self):
        self.link.register("cmd1", "water")
        self.assertEqual(self.link.on_feedback("cmd1", {"state": "completed"}), [])
        self.assertEqual(self.link.pending(), ["water"])
        self.assertEqual(self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=False)), [])
        events = self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True))
        self.assertEqual(events[0]["type"], "done")
        self.assertEqual(self.link.pending(), [])

    def test_in_flight_states_do_not_touch_the_screen(self):
        self.link.register("cmd1", "water")
        for state in ("accepted", "running"):
            self.assertEqual(self.link.on_feedback("cmd1", fb(state, progress=0.4)), [])
        self.assertEqual(self.rec.events, [])
        # 进度只进遥测
        self.assertEqual([entry["state"] for entry in self.link.telemetry],
                         ["accepted", "running"])

    def test_single_item_completion_pushes_done(self):
        self.link.register("cmd1", "water")
        events = self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True))
        self.assertEqual(events, [{"type": "done", "placement_verified": True, "safe_for_pickup": True}])

    def test_partial_batch_does_not_announce_done(self):
        """两条任务同一件物品，各算一次绑定——齐了才 done。"""
        self.link.register("cmd1", None)
        self.link.register("task_a", "water")
        self.link.register("task_b", "water")
        self.assertEqual(self.link.on_feedback(
            "cmd1", fb("completed", task_results=[{"task_id": "task_a", "state": "completed", "placement_verified": True, "safe_for_pickup": True}])),
            [])
        self.assertEqual(self.link.pending(), ["water"])
        events = self.link.on_feedback(
            "cmd1", fb("completed", task_results=[{"task_id": "task_b", "state": "completed", "placement_verified": True, "safe_for_pickup": True}]))
        self.assertEqual(events, [{"type": "done", "placement_verified": True, "safe_for_pickup": True}])
        self.assertEqual(self.link.pending(), [])

    def test_failure_pushes_miss_with_verbatim_reason(self):
        self.link.register("cmd1", "water")
        events = self.link.on_feedback("cmd1", fb("failed", error_code="GRASP_EMPTY",
                                                  detail="夹爪未触达：空抓"))
        self.assertEqual(events, [{"type": "miss", "item_id": "water",
                                   "reason": "夹爪未触达：空抓"}])

    def test_operator_stop_is_a_miss_not_a_lie(self):
        """cancelled = 东西确实没送到，屏上保留清单，别写成 done。"""
        self.link.register("cmd1", "souvenir")
        events = self.link.on_feedback("cmd1", fb("cancelled", detail="收到停止请求"))
        self.assertEqual(events[0]["type"], "miss")
        self.assertEqual(events[0]["item_id"], "souvenir")

    def test_repeated_terminal_is_not_replayed(self):
        self.link.register("cmd1", "water")
        self.assertEqual(len(self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True))), 1)
        self.assertEqual(self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True)), [])
        self.assertEqual(self.rec.events, [{"type": "done", "placement_verified": True, "safe_for_pickup": True}])

    def test_unbound_command_is_silent(self):
        self.link.register("cmd1", None)
        self.assertEqual(self.link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True)), [])
        self.assertEqual(self.link.on_feedback("cmd1", fb("failed", detail="x")), [])
        # 未绑定物品的失败仍然进遥测，只是不上屏
        self.assertEqual([e["state"] for e in self.link.telemetry], ["completed", "failed"])

    def test_reason_falls_back_through_fields(self):
        self.assertEqual(reason_from({"error_code": "NOT_ARMED"}), "NOT_ARMED")
        self.assertEqual(reason_from({}), "执行未成功（反馈里没有原因字段）")

    def test_non_dict_feedback_is_a_programming_error(self):
        with self.assertRaises(TypeError):
            self.link.on_feedback("cmd1", None)


class ScreenStateMachineTest(unittest.TestCase):
    """桥发出去的事件名必须就是他们已有的那六个，且屏幕状态真的会走。"""

    def test_executing_to_done(self):
        machine = FaceState(require_presentation=False)
        rec = Recorder(machine)
        link = RobotLink(adapter=None, sink=rec, clock=lambda: 2000)
        machine.apply({"type": "visitor_detected"})
        machine.apply({"type": "order_updated", "order_version": 1,
                       "items": [{"item_id": "water", "quantity": 1, "stock": "ok"}]})
        confirm(machine)
        self.assertEqual(machine.state, "executing")
        link.register("cmd1", "water")
        link.on_feedback("cmd1", fb("completed", placement_verified=True, safe_for_pickup=True))
        self.assertEqual(machine.state, "idle")

    def test_miss_keeps_order_and_shows_verbatim_reason(self):
        machine = FaceState(require_presentation=False)
        rec = Recorder(machine)
        link = RobotLink(adapter=None, sink=rec, clock=lambda: 2000)
        machine.apply({"type": "order_updated", "order_version": 3,
                       "items": [{"item_id": "water", "quantity": 2, "stock": "ok"}]})
        confirm(machine)
        link.register("cmd1", "water")
        link.on_feedback("cmd1", fb("failed", detail="规划失败：目标不可达"))
        snap = machine.snapshot()
        self.assertEqual(snap["state"], "error")
        self.assertEqual(snap["reason"], "规划失败：目标不可达")
        self.assertEqual([line["item_id"] for line in snap["items"]], ["water"])

    def test_events_are_limited_to_existing_names(self):
        from zhike.orchestration.state import EVENT_TYPES

        pushed = []
        link = RobotLink(adapter=None, sink=pushed.append, clock=lambda: 1)
        link.register("a", "water")
        link.register("b", "water")
        link.on_feedback("a", fb("failed", detail="x"))
        link.on_feedback("b", fb("completed", placement_verified=True, safe_for_pickup=True))
        self.assertEqual(pushed, [{"type": "miss", "reason": "x", "item_id": "water"}])
        # 失败过的那条永远算没齐：不能因为同物品另有一条成功就宣布 done
        self.assertEqual(link.pending(), ["water"])
        self.assertTrue(all(event["type"] in EVENT_TYPES for event in pushed))


class HealthAndAuthorityTest(unittest.TestCase):
    def test_health_is_telemetry_only(self):
        class Adapter:
            def health(self, now_ms):
                return protocol.health_snapshot(
                    {"state": "running", "alerts": [{"code": "JOINT_STALE"}]},
                    ts_ms=now_ms, mode="mock")

        rec = Recorder(FaceState(require_presentation=False))
        confirm(rec.machine)   # 先进入 executing
        before = rec.machine.state
        link = RobotLink(Adapter(), sink=rec, clock=lambda: 3000)
        snapshot = link.health()
        self.assertTrue(snapshot["advisory_only"])
        self.assertEqual(snapshot["alerts"][0]["code"], "JOINT_STALE")
        self.assertEqual(rec.machine.state, before, "健康告警不许改屏幕状态")
        self.assertEqual(rec.events, [])
        self.assertEqual(link.telemetry[-1]["kind"], "health")

    def test_arm_requires_explicit_confirm(self):
        seen = []

        class Adapter:
            def arm(self, confirm):
                seen.append(confirm)
                return {"ok": False, "error_code": "NOT_ARMED",
                        "detail": "需要操作员显式确认"}

        link = RobotLink(Adapter(), sink=None)
        self.assertEqual(link.arm()["error_code"], "NOT_ARMED")
        self.assertEqual(link.arm(True)["error_code"], "NOT_ARMED")
        self.assertEqual(link.arm("yes")["ok"], False)
        self.assertEqual(seen, [False, True, False], "默认必须是 False，桥不替人做决定")


class MockAdapterLoopTest(unittest.TestCase):
    """真 la 的 mock 适配器：提交 → 轮询 → 桥自己发 done，全程不连机器人。"""

    def test_end_to_end_offline(self):
        from zhike.execution import RobotAdapter
        from zhike.execution.clock import ManualClock

        clock = ManualClock()
        config = load_config()
        config["clock"] = clock
        adapter = RobotAdapter(config)
        machine = FaceState(require_presentation=False)
        rec = Recorder(machine)
        link = RobotLink(adapter, sink=rec, clock=lambda: clock.now_ms())
        try:
            machine.apply({"type": "order_updated", "order_version": 1, "items": [
                {"item_id": "cup", "quantity": 2, "stock": "ok"}]})
            confirm(machine)
            command = build_command()
            checked = protocol.validate_message(command)
            self.assertTrue(checked["ok"], checked["errors"])
            command_id = command["command_id"]
            # 两个任务都是 cup：桥按 task 粒度数齐
            link.register(command_id, None, command=True)
            for task in command["tasks"]:
                link.register(task["task_id"], "cup")
            accepted = adapter.submit(command, clock.now_ms())
            self.assertEqual(accepted.get("state"), "accepted")
            # mock 的虚拟时长约 65 s（实测 1305 次 × 50 ms 才终态）
            for _ in range(2600):
                clock.advance(50)
                link.poll()
                if not link.pending():
                    break
            self.assertEqual(link.pending(), ["cup"])
            self.assertEqual(rec.events, [])
            self.assertEqual(machine.state, "executing")
            # Simulated placement verification is a separate explicit input.
            for task in command["tasks"]:
                link.on_feedback(task["task_id"], fb("completed", placement_verified=True, safe_for_pickup=True))
            self.assertEqual(link.pending(), [])
            self.assertEqual([e["type"] for e in rec.events], ["done"])
            self.assertEqual(machine.state, "idle")
        finally:
            adapter.close()


class ScreenSinkTest(unittest.TestCase):
    def test_poster_receives_path_and_payload(self):
        calls = []

        def poster(url, event):
            calls.append((url, event))
            return {"ok": True, "state": "idle"}

        sink = ScreenSink(url="http://127.0.0.1:8770/", poster=poster)
        self.assertEqual(sink({"type": "done"}), {"ok": True, "state": "idle"})
        self.assertEqual(calls[0][0], "http://127.0.0.1:8770/api/event")
        self.assertEqual(calls[0][1], {"type": "done"})
        self.assertEqual(sink.pushed[0]["event"], {"type": "done"})

    def test_unreachable_screen_is_recorded_not_raised(self):
        sink = ScreenSink(url="http://127.0.0.1:1", timeout=0.4)
        self.assertIsNone(sink({"type": "miss", "reason": "x"}))
        self.assertIn("miss:", sink.errors[0])
        self.assertEqual(sink.pushed, [])


if __name__ == "__main__":
    unittest.main()
