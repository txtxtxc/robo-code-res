"""离线执行链回归：受理/旧进度不能冒充到位，不确定时禁止下一次物理派发。"""

from __future__ import annotations

import copy
import os
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import helpers
from zhike.execution import coordinated_motion as cm
from zhike.execution.drivers.mcp import McpDriver
from test_mcp_driver import FakeGateway


def ok(data):
    return {"ok": True, "data": data}


def joint(task="a", arm="left"):
    return {"kind": "joint", "name": task, "arms": [arm], "task_ids": [task],
            "named": {f"{arm}_elbow_pitch": 0.3}, "speed_scale": 0.1}


class EvidenceTransport:
    def __init__(self):
        self.calls = []
        self.status = {"armed": True, "stopped": False, "planning": {},
                       "plan": {"progress": 1.0}, "last_plan_error": None,
                       "downstream": {"available": True, "state": "RUNNING",
                                      "authorized": True}}
        self.joints = {"names": ["left_elbow_pitch", "right_elbow_pitch"],
                       "positions": [0.3, 0.3], "age_s": 0.01}
        self.ee = {"arms": {"left": {"position": [0.32, 0.1, 0.22],
                                     "orientation": [0, 0, 0, 1]}}, "age_s": 0.01}
        self.gripper = {"phase": "idle", "held": False}
        self.motion_error = None

    def call(self, name, arguments, timeout_s=None, stage=None):
        self.calls.append(name)
        if name == "get_status":
            return ok({"status": copy.deepcopy(self.status)})
        if name == "get_joint_state":
            return ok(copy.deepcopy(self.joints))
        if name == "get_ee_state":
            return ok(copy.deepcopy(self.ee))
        if name == "get_gripper_state":
            return ok({"command": {"left": dict(self.gripper)}})
        return self.motion_error or ok({"accepted": True})


class CompletionEvidenceTest(unittest.TestCase):
    def state(self, transport, stage=None):
        return cm._motion_state(transport, stage or joint(), helpers.ManualClock(), 10000, None)

    def test_fault_and_missing_authority_cannot_complete(self):
        for override in ({"state": "FAULT"}, {"authorized": False},
                         {"authorized": None}, {"available": False},
                         {"state": "STANDBY"}, {"active_source": ""}):
            with self.subTest(override=override):
                transport = EvidenceTransport()
                transport.status["downstream"].update(override)
                self.assertEqual(self.state(transport)["state"], "unknown")
                self.assertNotIn("get_joint_state", transport.calls)

    def test_disarmed_cannot_complete_with_old_progress_one(self):
        transport = EvidenceTransport()
        transport.status["armed"] = False
        self.assertEqual(self.state(transport)["state"], "unknown")

    def test_old_progress_is_not_arrival_evidence(self):
        transport = EvidenceTransport()
        transport.joints["positions"][0] = 0.0
        self.assertEqual(self.state(transport)["state"], "running")

    def test_real_joint_path_can_complete_with_plan_null(self):
        transport = EvidenceTransport()
        transport.status["plan"] = None
        self.assertEqual(self.state(transport)["state"], "completed")

    def test_official_joint_mapping_is_supported(self):
        transport = EvidenceTransport()
        transport.joints = {"age_s": 0.03, "joints": {
            "left_elbow_pitch": {"position": 0.3, "velocity": None}}}
        self.assertEqual(self.state(transport)["state"], "completed")

    def test_nonfinite_target_never_dispatches(self):
        for kind, extra in (("joint", {"named": {"left_elbow_pitch": float("nan")}}),
                            ("pose_global", {"pose": {"x": float("inf"), "y": 0, "z": 0}})):
            transport = EvidenceTransport()
            stage = dict(joint(), kind=kind, **extra)
            with self.assertRaises(cm.InvalidCommand):
                cm.execute_stage(transport, helpers.ManualClock(), stage)
            self.assertFalse(any(name.startswith("move_") for name in transport.calls))

    def test_software_tolerance_can_be_configured(self):
        transport = EvidenceTransport()
        transport.joints["positions"][0] = 0.29
        stage = dict(joint(), _completion_limits={"joint_completion_tolerance_rad": 0.005})
        self.assertEqual(self.state(transport, stage)["state"], "running")

    def test_stale_missing_nonfinite_and_wrong_joint_feedback_are_unknown(self):
        cases = [{"age_s": 0.201}, {"age_s": None}, {"age_s": float("nan")},
                 {"age_s": -0.01}, {"age_s": True}, {"names": ["unrelated", "other"]},
                 {"names": ["left_elbow_pitch", "left_elbow_pitch"]},
                 {"positions": [float("nan"), 0.3]}, {"positions": []}]
        for override in cases:
            with self.subTest(override=override):
                transport = EvidenceTransport()
                transport.joints.update(override)
                self.assertEqual(self.state(transport)["state"], "unknown")

    def test_pose_requires_fresh_position_and_orientation(self):
        stage = {"kind": "pose_global", "arms": ["left"], "pose": {
            "x": 0.32, "y": 0.1, "z": 0.22, "orientation": [0, 0, 0, 1]}}
        transport = EvidenceTransport()
        transport.status["plan"] = None
        self.assertEqual(self.state(transport, stage)["state"], "completed")
        transport.ee["arms"]["left"]["orientation"] = [1, 0, 0, 0]
        self.assertEqual(self.state(transport, stage)["state"], "running")
        transport.ee["arms"]["left"]["orientation"] = [float("nan"), 0, 0, 1]
        self.assertEqual(self.state(transport, stage)["state"], "unknown")
        transport.ee["age_s"] = None
        self.assertEqual(self.state(transport, stage)["state"], "unknown")

    def test_pose_linear_preflight_requires_fresh_feedback(self):
        transport = EvidenceTransport()
        del transport.ee["age_s"]
        self.assertIsNone(cm.get_current_ee(transport, "left"))

    def test_unknown_stage_never_submits_independent_second_arm(self):
        transport = EvidenceTransport()
        transport.status["downstream"]["state"] = "FAULT"
        result = cm.StageRunner(transport, helpers.ManualClock()).run(
            [joint(), joint("b", "right")], ["a", "b"])
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(transport.calls.count("move_joints_linear"), 1)
        self.assertEqual(result["task_results"]["b"]["error_code"], "MOTION_CHANNEL_BLOCKED")

    def test_motion_rpc_timeout_freezes_following_stage(self):
        transport = EvidenceTransport()
        transport.motion_error = {"ok": False, "data": None,
                                  "error": {"kind": "timeout", "message": "reply lost"}}
        result = cm.StageRunner(transport, helpers.ManualClock()).run(
            [joint(), joint("b", "right")], ["a", "b"])
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(transport.calls, ["move_joints_linear"])

    def test_server_stopped_cancels_other_arm_without_new_target(self):
        transport = EvidenceTransport()
        transport.status["stopped"] = True
        result = cm.StageRunner(transport, helpers.ManualClock()).run(
            [joint(), joint("b", "right")], ["a", "b"])
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(transport.calls.count("move_joints_linear"), 1)

    def test_gripper_without_expect_does_not_treat_idle_or_empty_as_success(self):
        transport = EvidenceTransport()
        stage = {"kind": "gripper_close", "arms": ["left"]}
        self.assertEqual(cm._gripper_state(transport, stage, None, 0, None)["state"], "running")
        transport.gripper["phase"] = "done"
        empty = cm._gripper_state(transport, stage, None, 0, None)
        self.assertEqual(empty["error_code"], "GRASP_EMPTY")
        transport.gripper.update(phase="contact", held=True)
        self.assertEqual(cm._gripper_state(transport, stage, None, 0, None)["state"], "completed")

    def test_open_missing_held_evidence_is_not_completed(self):
        transport = EvidenceTransport()
        transport.gripper = {"phase": "done"}
        result = cm._gripper_state(transport, {"kind": "gripper_open", "arms": ["left"]},
                                   None, 0, None)
        self.assertEqual(result["state"], "running")

    def test_cached_arm_does_not_survive_external_disarm_or_disconnect(self):
        gateway = FakeGateway()
        driver = McpDriver({"mode": "real"}, helpers.ManualClock(), gateway=gateway)
        self.addCleanup(driver.close)
        self.assertTrue(driver.armed)
        gateway.armed = False
        self.assertFalse(driver.armed)
        gateway.call_tool = lambda *args, **kwargs: {"ok": False, "data": None}
        self.assertIsNone(driver.armed)


class QueueSafetyTest(unittest.TestCase):
    def test_manual_recovery_preserves_unknown_and_never_arms_or_replays(self):
        adapter, clock, _ = helpers.make_adapter()
        self.addCleanup(adapter.close)
        command = helpers.batch_command("old", [helpers.task("a", "S1", "D_LEFT", "left")])
        adapter.journal.reserve_command("old", command, 0)
        adapter.journal.record_state("old", "unknown", "lost reply", "TIMEOUT", [], 2)
        adapter.executor._channel_blocked = True
        denied = adapter.confirm_dispatch_recovery(confirm=True, command_ids=["old"],
                                                    review_note="现场复核记录 ref-1")
        self.assertFalse(denied["ok"], "尚未 stop/disarm 不允许解除隔离")
        adapter.driver.stop(None, 0)
        granted = adapter.confirm_dispatch_recovery(confirm=True, command_ids=["old"],
                                                     review_note="现场复核记录 ref-1")
        self.assertTrue(granted["ok"], granted)
        self.assertEqual(adapter.journal.get("old")["state"], "unknown")
        self.assertFalse(adapter.driver.armed)
        self.assertEqual(adapter.driver.transport().submissions, [])
        self.assertIsNotNone(adapter.journal.get("old").get("dispatch_review"))

    def gated_adapter(self):
        adapter, clock, _ = helpers.make_adapter()
        self.addCleanup(adapter.close)
        reached, release = threading.Event(), threading.Event()
        transport = adapter.driver.transport()
        original = transport.call
        def gate(name, *args, **kwargs):
            if name == "get_status" and not reached.is_set():
                reached.set()
                if not release.wait(3):
                    raise AssertionError("test gate was never released")
            return original(name, *args, **kwargs)
        transport.call = gate
        first = helpers.batch_command("first", [helpers.task("a", "S1", "D_LEFT", "left")])
        second = helpers.batch_command("second", [helpers.task("b", "S2", "D_RIGHT", "right")])
        self.assertEqual(adapter.submit(first, 0)["state"], "accepted")
        self.assertTrue(reached.wait(2), "worker must reach the first stage readback")
        self.assertEqual(adapter.submit(second, 1)["state"], "accepted")
        self.addCleanup(release.set)
        return adapter, clock, transport, release

    def test_unknown_freezes_already_queued_and_new_commands(self):
        adapter, clock, transport, release = self.gated_adapter()
        original = transport.call
        def fault(name, *args, **kwargs):
            response = original(name, *args, **kwargs)
            if name == "get_status":
                response["data"]["status"]["downstream"]["state"] = "FAULT"
            return response
        transport.call = fault
        release.set()
        self.assertEqual(helpers.run_until_terminal(adapter, clock, "first")["state"], "unknown")
        self.assertEqual(helpers.run_until_terminal(adapter, clock, "second")["state"], "unknown")
        self.assertEqual(len(transport.submissions), 1)
        third = helpers.batch_command("third", [helpers.task("c", "S1", "D_LEFT", "left")])
        self.assertEqual(adapter.submit(third, clock.now_ms())["state"], "rejected")
        self.assertEqual(len(transport.submissions), 1)

    def test_close_cancels_queue_and_never_dispatches_remaining_stages(self):
        adapter, clock, transport, release = self.gated_adapter()
        closer = threading.Thread(target=adapter.close)
        closer.start()
        deadline = time.monotonic() + 2
        while not adapter.executor._closed and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertTrue(adapter.executor._closed)
        release.set()
        clock.advance(100)
        closer.join(3)
        self.assertFalse(closer.is_alive())
        self.assertEqual(len(transport.submissions), 1)
        self.assertEqual(adapter.poll("second")["state"], "cancelled")
        command = helpers.batch_command("after_close", [helpers.task("c", "S1", "D_LEFT", "left")])
        self.assertEqual(adapter.submit(command, 2)["error_code"], "EXECUTOR_CLOSED")


if __name__ == "__main__":
    unittest.main()
