"""Regression checks at the understanding/display boundary; no devices or network."""
import unittest

from visual_language_agent import UnderstandingAgent, observation_from_ml
from zhike.orchestration.links import AutoLink, norm_vision, order_items, parse_voice, voice_events
from zhike.orchestration.state import FaceState


class OrderBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.time = 1000
        self.state = FaceState(session_id="s1", now_ms=lambda: self.time)
        self.link = AutoLink(self.state, now_ms=lambda: self.time)

    def binding(self):
        snap = self.state.snapshot()
        return {k: snap[k] for k in ("session_id", "order_version", "confirmation_id")}

    def show(self):
        return self.state.apply({"type": "presented", **self.binding()})

    def order(self):
        self.state.apply({"type": "order_updated", "items": [
            {"item_id": "water", "quantity": 2}, {"item_id": "souvenir", "quantity": 1}]})

    def quantities(self):
        return {r["item_id"]: r["quantity"] for r in self.state.snapshot()["items"]}

    def test_addition_from_real_understanding_preserves_other_rows_and_reconfirms(self):
        self.order()
        self.show()
        previous = self.binding()
        understood = UnderstandingAgent().start_turn("对，再加一瓶水", session_id="s1",
                         turn_id="t2", order_version=self.state.order_version)
        self.assertEqual("ready", understood["state"])
        self.assertEqual("add_quantity", understood["tasks"][0]["operation"])
        result = self.link.feed_voice(understood)
        self.assertEqual(["order_updated"], [r["type"] for r in result["events"]])
        self.assertEqual({"water": 3, "souvenir": 1}, self.quantities())
        self.assertFalse(self.state.confirm_open)
        self.assertNotEqual(previous, self.binding())
        self.assertFalse(self.state.apply({"type": "confirmed", **previous})["ok"])

    def test_premature_voice_confirmation_does_not_destroy_pending_display(self):
        self.order()
        self.link.feed_voice({"state": "ready", "raw_text": "对", "session_id": "s1"})
        self.assertEqual("confirm", self.state.state)
        self.assertFalse(self.state.confirm_open)
        self.assertTrue(self.show()["ok"])

    def test_unparsed_confirmation_with_edit_is_not_accepted(self):
        self.order(); self.show()
        result = self.link.feed_voice({"raw_text": "对，再加一瓶雪碧", "session_id": "s1"})
        self.assertNotIn("confirmed", [row["type"] for row in result["events"]])
        self.assertNotEqual("executing", self.state.state)

    def test_real_remove_does_not_become_one_or_delete_other_rows(self):
        self.order()
        understood = UnderstandingAgent().start_turn("不要水", session_id="s1", turn_id="t2",
                                                      order_version=self.state.order_version)
        self.assertEqual("remove_item", understood["tasks"][0]["operation"])
        self.link.feed_voice(understood)
        self.assertEqual({"souvenir": 1}, self.quantities())
        rows = order_items([{"item_id": "water", "operation": "remove_item", "quantity": None}])
        self.assertEqual(("remove_item", 0), (rows[0]["operation"], rows[0]["quantity"]))

    def test_remove_last_item_invalidates_confirmation(self):
        self.state.apply({"type": "order_updated", "items": [{"item_id": "water"}]})
        old = self.binding()
        self.link.feed_voice({"state": "ready", "session_id": "s1", "turn_id": "t2",
                              "tasks": [{"item_id": "water", "operation": "remove_item"}]})
        self.assertEqual({}, self.quantities())
        self.assertGreater(self.state.order_version, old["order_version"])
        self.assertIsNone(self.state.confirmation_id)
        self.assertFalse(self.state.confirm_open)

    def test_display_ack_is_required_and_bound_to_exact_order(self):
        self.order()
        self.assertFalse(self.state.apply({"type": "confirmed", **self.binding()})["ok"])
        self.assertFalse(self.state.apply({"type": "presented"})["ok"])
        for key, value in (("session_id", "other"), ("confirmation_id", "old"), ("order_version", 8)):
            self.assertFalse(self.state.apply({"type": "presented", **self.binding(), key: value})["ok"])
        self.assertTrue(self.show()["ok"])
        self.assertTrue(self.state.apply({"type": "confirmed", **self.binding()})["ok"])
        self.assertFalse(self.state.snapshot()["execution_authorized"])
        self.assertEqual("display_only", self.state.snapshot()["scope"])

    def test_confirmation_requires_all_three_binding_fields(self):
        self.order(); self.show()
        context = self.binding()
        for missing in (None, "session_id", "order_version", "confirmation_id"):
            with self.subTest(missing=missing):
                partial = {} if missing is None else {k: v for k, v in context.items() if k != missing}
                self.assertFalse(self.state.apply({"type": "confirmed", **partial})["ok"])
                self.assertTrue(self.state.confirm_open)
                self.assertEqual("confirm", self.state.state)
        self.assertTrue(self.state.apply({"type": "confirmed", **context})["ok"])

    def test_unbound_voice_confirmation_is_not_bound_by_translation(self):
        self.order(); self.show()
        result = self.link.feed_voice({"state": "ready", "raw_text": "对"})
        self.assertFalse(result["applied"][0]["ok"])
        self.assertEqual("confirm", self.state.state)
        self.assertTrue(self.state.confirm_open)

    def test_wrong_bindings_are_rejected_without_changing_turn(self):
        self.order(); self.show()
        for key, value in (("session_id", "other"), ("confirmation_id", "old"), ("order_version", 8)):
            self.assertFalse(self.state.apply({"type": "confirmed", **self.binding(), key: value,
                                               "turn_id": "wrong-turn"})["ok"])
            self.assertTrue(self.state.confirm_open)
            self.assertIsNone(self.state.turn_id)

    def test_confirmation_expires_and_ack_cannot_reopen_old_window(self):
        self.order(); self.show()
        self.time += 30000
        self.assertFalse(self.state.apply({"type": "confirmed", **self.binding()})["ok"])
        self.assertFalse(self.show()["ok"])
        self.assertFalse(self.state.confirm_open)

    def test_versions_advance_across_untagged_updates_and_display_reset(self):
        self.order(); first = self.binding()
        self.order(); second = self.binding()
        self.assertGreater(second["order_version"], first["order_version"])
        self.state.apply({"type": "reset"})
        self.order()
        self.assertGreater(self.state.order_version, second["order_version"])
        self.assertNotEqual(first["confirmation_id"], self.state.confirmation_id)

    def test_wrong_session_nested_wrapper_does_not_change_pending(self):
        payload = {"session_id": "other", "understanding": {"state": "waiting_vision",
                   "turn_id": "t1", "changes": [{"quantity": 2}]}}
        self.link.feed_voice(payload)
        self.assertEqual({}, self.link.pending)
        self.assertEqual("idle", self.state.state)

    def waiting(self, **kw):
        return self.link.feed_voice({"state": "waiting_vision", "session_id": "s1", "turn_id": "new",
                                    "changes": [{"quantity": 2}], **kw})

    def visual(self, **kw):
        return {"status": "unique", "target_name": "雪碧", "target_id": 2,
                "turn_id": "new", "frame_id": "f1", "tip_reliable": True, **kw}

    def test_old_turn_or_unreliable_or_unbound_image_cannot_build_order(self):
        for update in ({"turn_id": "old"}, {"tip_reliable": False}, {"tip_reliable": None},
                       {"frame_id": None}):
            with self.subTest(update=update):
                self.link.reset(); self.waiting()
                self.link.feed_vision(self.visual(**update))
                self.assertEqual({}, self.quantities())
                self.assertTrue(self.link.pending["awaiting"])

    def test_expected_frame_hash_mismatch_cannot_build_order(self):
        self.waiting(frame={"frame_id": "f1", "image_sha256": "a" * 64})
        self.link.feed_vision(self.visual(image_sha256="b" * 64))
        self.assertEqual({}, self.quantities())

    def test_ml_observation_shape_preserves_frame_and_brand(self):
        agent = UnderstandingAgent()
        frame = {"frame_id": "f1", "image_sha256": "a" * 64,
                 "camera_id": "head", "width": 1280, "height": 720}
        pending = agent.start_turn("这个来两瓶", session_id="s1", turn_id="new", frame=frame)
        self.link.feed_voice(pending)
        observation = observation_from_ml({"status": "unique", "target_name": "雪碧", "target_id": 2,
                         "tip_reliable": True, "tip_px": [600, 300]}, frame, pending)
        self.link.feed_vision(observation)
        self.assertEqual({"sprite": 2}, self.quantities())
        self.assertFalse(self.state.confirm_open)
        normalized = norm_vision(norm_vision(observation))
        self.assertEqual("f1", normalized["evidence"]["frame_id"])
        self.assertTrue(normalized["evidence"]["tip_reliable"])

    def test_old_or_expired_visual_does_not_supply_new_source(self):
        self.link.feed_vision(self.visual())
        self.time += 5001
        self.link.feed_voice({"state": "ready", "turn_id": "new", "session_id": "s1",
                              "tasks": [{"item_id": "sprite", "quantity": 1}]})
        self.assertIsNone(self.state.snapshot()["items"][0]["source_id"])

    def test_visual_wrong_session_is_rejected_even_without_waiting_voice(self):
        self.link.feed_vision(self.visual(session_id="other"))
        self.assertEqual("idle", self.state.state)
        self.assertIsNone(self.link.last_vision)

    def test_ready_order_cannot_reuse_different_frame_source(self):
        self.link.feed_vision(self.visual())
        self.link.feed_voice({"state": "ready", "session_id": "s1", "turn_id": "new",
                              "frame": {"frame_id": "other-frame"},
                              "tasks": [{"item_id": "sprite", "quantity": 1}]})
        self.assertIsNone(self.state.snapshot()["items"][0]["source_id"])

    def test_positive_delta_without_quantity_is_not_invented(self):
        self.order()
        before = self.quantities()
        result = self.link.feed_voice({"state": "ready", "session_id": "s1", "turn_id": "bad",
                              "tasks": [{"item_id": "water", "operation": "add_quantity"}]})
        self.assertFalse(result["applied"][0]["ok"])
        self.assertEqual(before, self.quantities())

    def test_bare_control_done_does_not_clear_or_claim_pickup(self):
        self.order(); self.show()
        self.state.apply({"type": "confirmed", **self.binding()})
        for evidence in ({}, {"safe_for_pickup": False, "placement_verified": True},
                         {"safe_for_pickup": True}):
            self.assertFalse(self.state.apply({"type": "done", **evidence})["ok"])
            self.assertEqual({"water": 2, "souvenir": 1}, self.quantities())
        self.assertTrue(self.state.apply({"type": "done", **self.binding(),
                           "safe_for_pickup": True, "placement_verified": True})["ok"])
        self.assertEqual({}, self.quantities())


if __name__ == "__main__":
    unittest.main()
