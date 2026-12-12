"""Meaningful routing/provenance/lifecycle checks; no network or devices."""
import hashlib
import unittest
from copy import deepcopy

from visual_language_agent import UnderstandingAgent, bind_frame, observation_from_ml

IMAGE = b'one immutable synthetic test frame'
FRAME = {"frame_id": "f_01", "image_sha256": hashlib.sha256(IMAGE).hexdigest(),
         "camera_id": "head", "width": 1280, "height": 720}


class AgentTest(unittest.TestCase):
    def test_multicolour_request_clarifies_without_authorizing_partial_task(self):
        result = UnderstandingAgent().start_turn(
            "我要一个红色水杯和一个绿色水杯", session_id="s", turn_id="t")
        self.assertEqual(result["state"], "clarifying")
        self.assertEqual(len(result["changes"]), 2)
        self.assertEqual(result["tasks"], [])
        self.assertFalse(result["execution_authorized"])

    def test_finish_preserves_semantic_conditions_without_granting_permission(self):
        # Exercise the completion boundary directly; public vision routing must
        # continue rejecting unverified conditions rather than invoking this.
        agent, pending = self.start()
        attrs = {"color": ["红色"]}
        spatial = {"relation": "left", "perspective": "unspecified"}
        agent._data["changes"][0]["reference"].update(
            visual_attributes=attrs, spatial_constraint=spatial)
        agent._finish("sprite")
        result = agent.snapshot()
        self.assertEqual(result["tasks"][0]["visual_attributes"], attrs)
        self.assertEqual(result["tasks"][0]["spatial_constraint"], spatial)
        attrs["color"].append("绿色")
        self.assertEqual(result["tasks"][0]["visual_attributes"], {"color": ["红色"]})
        self.assertFalse(result["execution_authorized"])

    def start(self, agent=None, text="我要这个", **kwargs):
        agent = agent or UnderstandingAgent()
        result = agent.start_turn(text, session_id="s1", turn_id="t1", frame=FRAME, **kwargs)
        return agent, result

    def observation(self, result, **raw):
        return observation_from_ml({"status": "unique", "target_name": "雪碧", "target_id": 2,
                                    "tip_reliable": True, "tip_px": [686, 361], **raw}, FRAME, result)

    def test_explicit_request_does_not_touch_any_frame_or_vision(self):
        a = UnderstandingAgent()
        result = a.start_turn("拿一瓶水", session_id="s", turn_id="t", frame={"broken": True}, vision={})
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["route"], "language_only")
        self.assertIsNone(result["frame"])
        self.assertIsNone(result["physbrain_preview"])
        self.assertEqual((result["tasks"][0]["item_id"], result["tasks"][0]["quantity"]), ("water", 1))
        self.assertFalse(result["execution_authorized"])

    def test_visual_uses_exact_bound_frame_and_preserves_quantity(self):
        a, pending = self.start(text="这个来两瓶")
        self.assertEqual(pending["state"], "waiting_vision")
        ready = a.provide_vision(self.observation(pending), frame=FRAME, image_bytes=IMAGE)
        self.assertEqual(ready["state"], "ready")
        self.assertEqual((ready["tasks"][0]["item_id"], ready["tasks"][0]["quantity"]), ("sprite", 2))
        self.assertEqual(ready["frame"]["content_verification"], "sha256_verified")
        self.assertEqual(ready["physbrain_preview"]["frame"], ready["frame"])
        self.assertEqual(ready["vision_evidence"]["target_id"], 2)  # remains a menu card id
        self.assertFalse(ready["physbrain_called"])

    def test_stale_turn_and_order_version_are_ignored(self):
        for key, value in [("turn_id", "old"), ("request_id", "old"), ("session_id", "old"),
                           ("order_version", 1), ("order_version", False)]:
            with self.subTest(key=key, value=value):
                a, pending = self.start()
                observation = self.observation(pending)
                observation[key] = value
                result = a.provide_vision(observation)
                self.assertEqual(result["state"], "waiting_vision")
                self.assertIn("ignored_observation", result)

    def test_new_turn_supersedes_pending_turn(self):
        a, pending = self.start()
        ready = a.start_turn("拿一瓶水", session_id="s1", turn_id="t2")
        result = a.provide_vision(self.observation(pending))
        self.assertEqual(result["request_id"], ready["request_id"])
        self.assertEqual(result["tasks"][0]["item_id"], "water")

    def test_wrong_image_id_or_digest_is_rejected(self):
        for key, value in [("frame_id", "f_02"), ("image_sha256", "a" * 64)]:
            a, pending = self.start()
            observation = self.observation(pending)
            observation[key] = value
            result = a.provide_vision(observation)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(result["tasks"], [])
            self.assertIn("MISMATCH", result["error"])

    def test_rebinding_dimensions_is_not_allowed(self):
        a, pending = self.start()
        changed = {**FRAME, "width": 640}
        result = a.provide_vision(self.observation(pending), frame=changed)
        self.assertEqual(result["error"], "FRAME_REBIND_FORBIDDEN")

    def test_unbound_request_can_use_the_frame_from_ml_once(self):
        a = UnderstandingAgent()
        pending = a.start_turn("我要这个", session_id="s", turn_id="t")
        ready = a.provide_vision(self.observation(pending), frame=FRAME)
        self.assertEqual(ready["state"], "ready")
        self.assertEqual(ready["frame"]["content_verification"], "metadata_only")

    def test_missing_or_unreliable_evidence_needs_clarification(self):
        for status, reliable in [("unknown", True), ("ambiguous", True), ("unique", False), ("unique", None)]:
            a, pending = self.start()
            result = a.provide_vision(self.observation(pending, status=status, tip_reliable=reliable))
            self.assertEqual(result["state"], "clarifying")
            self.assertEqual(result["tasks"], [])

    def test_visual_failure_is_not_no_hand(self):
        a, pending = self.start()
        result = a.provide_vision(self.observation(pending, status="error", reason="missing model"))
        self.assertEqual(result["state"], "failed")

    def test_point_from_a_different_sized_image_is_rejected(self):
        a, pending = self.start()
        result = a.provide_vision(self.observation(pending, tip_px=[1280, 10]))
        self.assertEqual(result["state"], "failed")

    def test_timeout_uses_injected_clock_without_sleep(self):
        now = [100.0]
        a, pending = self.start(UnderstandingAgent(clock=lambda: now[0], vision_timeout_s=2))
        now[0] = 102.0
        result = a.provide_vision(self.observation(pending))
        self.assertEqual(result["state"], "clarifying")
        self.assertEqual(result["error"], "VISION_TIMEOUT")

    def test_cancel_and_late_results_do_not_reactivate_request(self):
        a, pending = self.start()
        a.cancel()
        result = a.provide_vision(self.observation(pending))
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(result["tasks"], [])

    def test_snapshot_and_raw_result_mutation_cannot_change_internal_state(self):
        a, pending = self.start()
        observation = self.observation(pending)
        result = a.provide_vision(observation)
        result["tasks"][0]["quantity"] = 100
        observation["result"]["target_name"] = "芬达"
        self.assertEqual(a.snapshot()["tasks"][0]["quantity"], 1)
        self.assertEqual(a.snapshot()["vision_evidence"]["target_name"], "雪碧")

    def test_original_asr_final_text_is_preserved(self):
        a = UnderstandingAgent()
        capture = {"asr_status": "final", "text": "拿一瓶水", "session_id": "s", "turn_id": "t"}
        self.assertEqual(a.start_capture(capture)["raw_text"], capture["text"])
        with self.assertRaisesRegex(ValueError, "ASR_NOT_FINAL"):
            a.start_capture({**capture, "asr_status": "pending"})

    def test_frame_content_hash_and_declared_flags(self):
        self.assertEqual(bind_frame({**FRAME, "content_verified": True})["content_verification"], "metadata_only")
        with self.assertRaisesRegex(ValueError, "CONTENT_MISMATCH"):
            bind_frame(FRAME, b'wrong image')

    def test_invalid_input_is_explicit(self):
        for text in ("", None, "水" * 2001):
            with self.assertRaises(ValueError):
                UnderstandingAgent().start_turn(text, session_id="s", turn_id="t")
        with self.assertRaises(ValueError):
            UnderstandingAgent(vision_timeout_s=float('nan'))

    def test_named_demonstrative_requires_vision_and_checks_category(self):
        a, pending = self.start(text="拿这瓶水")
        self.assertEqual(pending["state"], "waiting_vision")
        result = a.provide_vision(self.observation(pending))
        self.assertEqual(result["state"], "clarifying")

    def test_removal_is_a_semantic_proposal_with_no_quantity_guess(self):
        result = UnderstandingAgent().start_turn("水不要了", session_id="s", turn_id="t")
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["tasks"][0]["operation"], "remove_item")
        self.assertIsNone(result["tasks"][0]["quantity"])

    def test_multiple_mentions_do_not_share_one_visual_result(self):
        for text in ("我要这个和那个", "这个来两瓶那个来一瓶"):
            result = UnderstandingAgent().start_turn(text, session_id="s", turn_id="t")
            self.assertEqual(result["state"], "clarifying")
            self.assertEqual(result["tasks"], [])

    def test_relative_location_is_not_resolved_by_brand_only(self):
        a, pending = self.start(text="拿左边的一瓶雪碧")
        self.assertEqual(pending["state"], "waiting_vision")
        self.assertEqual(pending["changes"][0]["quantity"], 1)
        self.assertEqual(pending["changes"][0]["reference"]["spatial_constraint"]["raw_text"], "左边")
        result = a.provide_vision(self.observation(pending))
        self.assertEqual(result["state"], "clarifying")
        self.assertEqual(result["tasks"], [])


if __name__ == '__main__':
    unittest.main()
