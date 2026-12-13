"""Task queue semantics with injected clocks and fake motion only."""
import hashlib
import unittest
import threading
from copy import deepcopy
from zhike.orchestration.task_bridge import TaskCoordinator, TaskBridgeError


class FakeMotion:
    def __init__(self):
        self.sent = []
        self.stop_calls = []
        self.mode = "accepted"
    def submit(self, command):
        self.sent.append(deepcopy(command))
        if self.mode == "timeout":
            raise TimeoutError()
        return {"command_id": command["command_id"], "state": self.mode}
    def poll(self, command_id):
        return {"command_id": command_id, "state": "completed"}
    def stop(self, command_id):
        self.stop_calls.append(command_id)
        return {"command_id": command_id, "state": "stopped"}


class TaskBridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = 10000
        self.motion = FakeMotion()
        self.routes = {item: {"source_id": source, "drop_id": "D_PICKUP", "arm": arm,
                             "skill_profile": "verified_transfer"}
                       for item, source, arm in (("water", "S1", "left"), ("sprite", "S2", "right"))}
        self.c = TaskCoordinator(self.motion, self.routes, clock_ms=lambda: self.now)
        self.frame = {"frame_id": "f1", "image_sha256": hashlib.sha256(b"synthetic").hexdigest()}
        self.u = {"session_id": "s1", "turn_id": "t1", "input_revision": 1, "state": "ready", "tasks": [
                  {"item_id": "water", "operation": "set_quantity", "quantity": 2},
                  {"item_id": "sprite", "operation": "set_quantity", "quantity": 1}]}
        self.obs = [{"item_id": item, "source_id": route["source_id"], "target_id": item + "_pile",
                     "session_id": "s1", "turn_id": "t1", "reliable": True,
                     "captured_at_ms": self.now, **self.frame} for item, route in self.routes.items()]
    def prepare(self):
        return self.c.prepare(self.u, self.frame, self.obs)
    def start(self):
        plan = self.prepare()
        self.c.confirm(plan["confirmation"])
        self.c.dispatch(plan["confirmation"], operator_confirm=True)
        return plan

    def test_quantity_expands_distinct_serial_commands_and_profiles(self):
        plan = self.prepare()
        self.assertEqual(3, len(plan["commands"]))
        self.assertEqual(3, len({c["command_id"] for c in plan["commands"]}))
        steps = [c["tasks"][0] for c in plan["commands"]]
        self.assertEqual(["left", "left", "right"], [s["arm"] for s in steps])
        self.assertTrue(all(s["skill_profile"] == "verified_transfer" for s in steps))
        self.assertEqual([], self.motion.sent)
        self.c.confirm(plan["confirmation"])
        self.assertEqual([], self.motion.sent)
        with self.assertRaises(TaskBridgeError): self.c.dispatch(plan["confirmation"])
        self.c.dispatch(plan["confirmation"], operator_confirm=True)
        self.assertEqual(1, len(self.motion.sent))
        self.c.poll()  # complete first, no overlapping next command
        self.assertEqual(1, len(self.motion.sent))
        self.c.poll(); self.assertEqual(2, len(self.motion.sent))
        self.c.poll(); self.c.poll(); self.c.poll()
        self.assertEqual("completed", self.c.snapshot()["state"])
        self.assertFalse(self.c.snapshot()["safe_for_pickup"])
        self.assertFalse(self.c.snapshot()["placement_verified"])

    def test_complete_order_add_remove_and_reprepare_does_not_double_add(self):
        self.prepare()
        self.u.update(turn_id="t2", input_revision=2, tasks=[
            {"item_id": "water", "operation": "add_quantity", "quantity": 1},
            {"item_id": "sprite", "operation": "remove_item", "quantity": None}])
        for o in self.obs: o["turn_id"] = "t2"
        for _ in range(2):
            plan = self.prepare()
            self.assertEqual([{"item_id": "water", "quantity": 3, "display_name": "water"}], plan["order"])
            self.assertEqual(3, len(plan["commands"]))

    def test_each_confirmation_field_is_bound_and_missing_rejected(self):
        plan = self.prepare()
        for key in plan["confirmation"]:
            partial = deepcopy(plan["confirmation"]); partial.pop(key)
            with self.subTest(key=key), self.assertRaises(TaskBridgeError): self.c.confirm(partial)
        altered = deepcopy(plan["confirmation"]); altered["plan_digest"] = "bad"
        with self.assertRaises(TaskBridgeError): self.c.confirm(altered)

    def test_invalidated_context_and_new_plan_never_accept_old_confirmation(self):
        old = self.prepare()["confirmation"]
        self.c.invalidate()
        with self.assertRaises(TaskBridgeError): self.c.confirm(old)
        self.prepare()
        with self.assertRaises(TaskBridgeError): self.c.confirm(old)

    def test_ttl_expiry_and_observation_expiry_before_dispatch(self):
        old = self.prepare()["confirmation"]
        self.now += 30000
        with self.assertRaises(TaskBridgeError): self.c.confirm(old)
        self.now = 10000
        plan = self.prepare(); self.c.confirm(plan["confirmation"])
        self.now += 5001
        with self.assertRaises(TaskBridgeError): self.c.dispatch(plan["confirmation"], operator_confirm=True)
        self.assertEqual([], self.motion.sent)

    def test_source_is_required_even_for_explicit_voice_item(self):
        self.obs = []
        with self.assertRaises(TaskBridgeError): self.prepare()

    def test_same_frame_turn_hash_source_and_reliability_required(self):
        for key, value in (("frame_id", "other"), ("image_sha256", "b" * 64), ("turn_id", "old"),
                           ("session_id", "old"), ("source_id", "S9"), ("reliable", False),
                           ("captured_at_ms", 0), ("captured_at_ms", 10001)):
            original = deepcopy(self.obs)
            self.obs[0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(TaskBridgeError): self.prepare()
            self.obs = original
        self.obs.append(deepcopy(self.obs[0]))
        with self.assertRaises(TaskBridgeError): self.prepare()

    def test_unknown_submission_cannot_be_resent_or_replanned(self):
        self.motion.mode = "timeout"
        plan = self.start()
        self.assertEqual("unknown", self.c.snapshot()["state"])
        self.assertEqual(1, len(self.motion.sent))
        with self.assertRaises(TaskBridgeError): self.c.dispatch(plan["confirmation"], operator_confirm=True)
        self.c.invalidate("new_input")
        with self.assertRaises(TaskBridgeError): self.prepare()
        self.assertIsNotNone(self.c.snapshot()["active_command_id"])
        self.c.poll()
        self.assertEqual(1, len(self.motion.sent))
        self.assertEqual("invalidated", self.c.snapshot()["state"])

    def test_no_new_unit_after_input_change_or_queue_failure(self):
        self.start(); self.c.invalidate(); self.c.poll(); self.c.poll()
        self.assertEqual(1, len(self.motion.sent))
        self.assertFalse(self.c.snapshot()["safe_for_pickup"])

    def test_rejected_submission_stops_queue(self):
        self.motion.mode = "rejected"
        self.start(); self.c.poll()
        self.assertEqual("failed", self.c.snapshot()["state"])
        self.assertEqual(1, len(self.motion.sent))

    def test_stop_works_after_expiry_and_invalidates_pending_queue(self):
        self.start(); self.now += 60000
        self.c.stop(); self.c.poll()
        self.assertEqual("stopped", self.c.snapshot()["state"])
        self.assertEqual(1, len(self.motion.sent))
        self.assertEqual(1, len(self.motion.stop_calls))

    def test_stale_followup_observation_stops_queue(self):
        self.start(); self.c.poll(); self.now += 5001; self.c.poll()
        self.assertEqual("failed", self.c.snapshot()["state"])
        self.assertEqual(1, len(self.motion.sent))

    def test_completed_input_is_not_replayed_on_prepare(self):
        self.motion.mode = "completed"
        self.start(); self.c.poll(); self.c.poll()
        with self.assertRaises(TaskBridgeError): self.prepare()
        self.assertEqual(3, len(self.motion.sent))

    def test_new_cycle_does_not_redispatch_old_items_after_control_completion(self):
        self.motion.mode = "completed"
        self.start(); self.c.poll(); self.c.poll()
        self.u.update(turn_id="t2", input_revision=2, tasks=[
            {"item_id": "water", "operation": "add_quantity", "quantity": 1}])
        for obs in self.obs: obs["turn_id"] = "t2"
        plan = self.prepare()
        self.assertEqual(1, len(plan["commands"]))
        self.assertEqual("water", plan["commands"][0]["tasks"][0]["item_id"])
        self.assertEqual(1, plan["order"][0]["quantity"])

    def test_failed_reprepare_revokes_previously_confirmed_plan(self):
        plan = self.prepare(); self.c.confirm(plan["confirmation"])
        self.u["tasks"][0]["quantity"] = True
        with self.assertRaises(TaskBridgeError): self.prepare()
        with self.assertRaises(TaskBridgeError): self.c.dispatch(plan["confirmation"], operator_confirm=True)
        self.assertEqual([], self.motion.sent)

    def test_unbound_feedback_keeps_command_slot_unknown(self):
        self.motion.submit = lambda command: {"command_id": "wrong", "state": "completed"}
        self.start()
        self.assertEqual("unknown", self.c.snapshot()["state"])
        self.assertIsNotNone(self.c.snapshot()["active_command_id"])

    def test_empty_order_never_produces_a_motion_command(self):
        self.u["tasks"] = [{"item_id": "water", "operation": "remove_item"}]
        plan = self.prepare()
        self.assertEqual("empty", plan["state"])
        with self.assertRaises(TaskBridgeError): self.c.confirm(plan["confirmation"])
        self.assertEqual([], self.motion.sent)

    def test_snapshot_mutation_cannot_change_plan(self):
        plan = self.prepare()
        plan["commands"][0]["tasks"][0]["source_id"] = "S99"
        self.assertEqual("S1", self.c.snapshot()["commands"][0]["tasks"][0]["source_id"])

    def test_stop_does_not_wait_for_slow_submit_and_late_response_is_ignored(self):
        entered, release = threading.Event(), threading.Event()
        def slow_submit(command):
            self.motion.sent.append(deepcopy(command)); entered.set()
            release.wait(3)
            return {"command_id": command["command_id"], "state": "accepted"}
        self.motion.submit = slow_submit
        plan = self.prepare(); self.c.confirm(plan["confirmation"])
        worker = threading.Thread(target=lambda: self.c.dispatch(plan["confirmation"], operator_confirm=True))
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertIsNotNone(self.c.snapshot()["active_command_id"])
            self.assertEqual("stopped", self.c.stop()["state"])
        finally:
            release.set(); worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual("stopped", self.c.snapshot()["state"])
        self.assertIsNone(self.c.snapshot()["active_command_id"])
        self.assertEqual(1, len(self.motion.sent))

    def refreshed(self):
        self.now += 8000  # a real first grasp took longer than the 5s TTL
        self.c.poll()
        frame = {"frame_id": "fresh2", "image_sha256": hashlib.sha256(b"new scene").hexdigest(),
                 "_image": b"new scene"}
        observations = deepcopy(self.obs)
        for observation in observations:
            observation.update(frame_id=frame["frame_id"], image_sha256=frame["image_sha256"],
                               captured_at_ms=self.now)
        return frame, observations

    def test_slow_first_unit_can_continue_with_identity_preserving_refresh(self):
        original = self.start()
        frame, observations = self.refreshed()
        updated = self.c.refresh_observations(frame, observations)
        self.assertEqual(1, updated["next_index"])
        self.assertEqual(2, updated["remaining_tasks"])
        self.assertEqual(original["confirmation"], updated["confirmation"])
        self.assertEqual(original["commands"], updated["commands"])
        self.c.poll()
        self.assertEqual(2, len(self.motion.sent))
        self.assertEqual("running", self.c.snapshot()["state"])

    def test_refresh_cannot_substitute_target_source_frame_or_session(self):
        for key, value in (("target_id", "new-object"), ("source_id", "S9"), ("session_id", "other"),
                           ("turn_id", "other"), ("frame_id", "old"), ("image_sha256", "b" * 64),
                           ("reliable", False), ("captured_at_ms", 10000)):
            with self.subTest(key=key):
                self.setUp(); self.start()
                frame, observations = self.refreshed()
                observations[0][key] = value
                with self.assertRaises(TaskBridgeError): self.c.refresh_observations(frame, observations)
                self.c.poll()
                self.assertEqual("failed", self.c.snapshot()["state"])
                self.assertEqual(1, len(self.motion.sent))

    def test_refresh_missing_target_or_bad_image_blocks_old_evidence(self):
        self.start(); frame, observations = self.refreshed()
        with self.assertRaises(TaskBridgeError): self.c.refresh_observations(frame, [])
        self.c.poll(); self.assertEqual(1, len(self.motion.sent))
        self.setUp(); self.start(); frame, observations = self.refreshed()
        frame["_image"] = b"different bytes"
        with self.assertRaises(TaskBridgeError): self.c.refresh_observations(frame, observations)
        self.c.poll(); self.assertEqual(1, len(self.motion.sent))

    def test_refresh_never_changes_an_inflight_command(self):
        self.start()
        with self.assertRaises(TaskBridgeError): self.c.refresh_observations(self.frame, self.obs)
        self.assertEqual("running", self.c.snapshot()["state"])
        self.assertEqual(1, len(self.motion.sent))

    def test_poll_before_prepare_is_safe(self):
        self.assertEqual("idle", self.c.poll()["state"])
        self.assertEqual([], self.motion.sent)

if __name__ == "__main__": unittest.main()
