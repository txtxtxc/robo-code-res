"""屏显状态机单测（纯标准库）。

    python3 -m unittest discover -s tests/orchestration -t tests/orchestration
"""

import json
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, ".")

from zhike.orchestration.server import FaceServer  # noqa: E402
from zhike.orchestration.state import (  # noqa: E402
    DEFAULT_ACCENT,
    DEFAULT_BRIGHTNESS,
    EXPRESSIONS,
    IMAGE_TYPES,
    MAX_EXPRESSION_LEN,
    MAX_HEADLINE_LEN,
    MAX_IMAGE_BYTES,
    FaceState,
    OrderLine,
)


def binding(machine):
    snap = machine.snapshot()
    return {k: snap[k] for k in ("session_id", "order_version", "confirmation_id")}


def acknowledge(machine):
    snap = machine.snapshot()
    machine.apply({"type": "presented", **{k: snap[k] for k in
                   ("session_id", "order_version", "confirmation_id")}})


def clock(start=1000, step=10):
    t = [start]

    def now():
        t[0] += step
        return t[0]
    return now


class TestStateMachine(unittest.TestCase):
    def setUp(self):
        self.st = FaceState(now_ms=clock())

    def _flow(self, *types):
        for t in types:
            if t == "confirmed":
                acknowledge(self.st)
            event = {"type": t}
            if t == "confirmed":
                event.update(binding(self.st))
            if t == "done":
                event.update(safe_for_pickup=True, placement_verified=True)
            self.st.apply(event)

    # ------------------------------------------------------------ 初始

    def test_starts_idle_and_calm(self):
        self.assertEqual("idle", self.st.state)
        self.assertEqual("-_-", self.st.expression())

    def test_idle_has_no_stray_text(self):
        snap = self.st.snapshot()
        self.assertEqual("", snap["headline"])
        self.assertEqual([], snap["items"])

    # -------------------------------------------------------- 表情约定

    def test_expression_map_matches_agreed_faces(self):
        self.assertEqual(
            {"idle": "-_-", "guest": "(*^ω^*)", "confirm": "(*^ω^*)",
             "executing": "(≧∇≦)", "error": "O_o"}, EXPRESSIONS)
        self.assertEqual(EXPRESSIONS, {s: EXPRESSIONS[s] for s in EXPRESSIONS})

    def test_each_state_projects_its_face(self):
        probes = [("idle", "-_-"), ("guest", "(*^ω^*)"), ("error", "O_o"),
                  ("executing", "(≧∇≦)")]
        for state, face in probes:
            self.st.replace({"state": state})
            self.assertEqual(face, self.st.expression(), state)

    def test_full_happy_path(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 2}]})
        self.assertEqual("confirm", self.st.state)
        self._flow("confirmed")
        self.assertEqual("executing", self.st.state)
        self._flow("done")
        self.assertEqual("idle", self.st.state)

    def test_error_then_refine_then_execute(self):
        """漏拿 -> 用户补全 -> 再确认再执行。"""
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 2}]})
        self._flow("confirmed", "miss")
        self.assertEqual("error", self.st.state)
        self.assertEqual("O_o", self.st.expression())
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "souvenir", "quantity": 1}]})
        self.assertEqual("confirm", self.st.state)
        self._flow("confirmed")
        self.assertEqual("executing", self.st.state)

    # -------------------------------------------------------- 清单内容

    def test_recite_lists_every_item_with_quantity(self):
        self.st.apply({"type": "order_updated", "items": [
            {"item_id": "water", "quantity": 2, "source_id": "S2"},
            {"item_id": "souvenir", "quantity": 1, "source_id": "S1"}]})
        head = self.st.snapshot()["headline"]
        self.assertIn("瓶装水×2", head)
        self.assertIn("纪念品×1", head)
        self.assertIn("对吗", head)

    def test_item_fields_exposed_for_ui(self):
        self.st.apply({"type": "order_updated", "items": [
            {"item_id": "water", "quantity": 3, "source_id": "S2", "stock": "low"}]})
        line = self.st.snapshot()["items"][0]
        self.assertEqual("瓶装水", line["label"])
        self.assertEqual(3, line["quantity"])
        self.assertEqual("S2", line["source_id"])
        self.assertEqual("◐", line["stock_symbol"])
        self.assertEqual("偏少", line["stock_word"])

    def test_empty_stock_flagged_in_note(self):
        self.st.apply({"type": "order_updated", "items": [
            {"item_id": "water", "quantity": 1, "stock": "empty"}]})
        self.assertIn("已空", self.st.snapshot()["note"])
        self.assertIn("瓶装水", self.st.snapshot()["note"])

    def test_unknown_stock_uses_placeholder_symbol(self):
        line = OrderLine("water", stock="bogus").to_dict()
        self.assertEqual("unknown", line["stock"])
        self.assertEqual("·", line["stock_symbol"])

    # --------------------------------------------------- 清单项解析

    def test_order_line_shorthand(self):
        line = OrderLine.from_any("water=2@S2")
        self.assertEqual("water", line.item_id)
        self.assertEqual(2, line.quantity)
        self.assertEqual("S2", line.source_id)

    def test_order_line_bare_name_defaults(self):
        line = OrderLine.from_any("paper")
        self.assertEqual(1, line.quantity)
        self.assertIsNone(line.source_id)
        self.assertEqual("宣传资料", line.label)

    def test_order_line_rejects_junk(self):
        with self.assertRaises(ValueError):
            OrderLine.from_any(12345)

    def test_bad_quantity_falls_back_to_one(self):
        self.assertEqual(1, OrderLine.from_any("water=abc").quantity)

    def test_unknown_item_keeps_raw_id_as_label(self):
        self.assertEqual("umbrella", OrderLine("umbrella").label)

    # ------------------------------------------------------ 防御行为

    def test_confirm_without_pending_order_is_refused(self):
        """§11：无确认窗口时点头，不确认订单。"""
        self._flow("visitor_detected")
        res = self.st.apply({"type": "confirmed", **binding(self.st)})
        self.assertFalse(res["ok"])
        self.assertEqual("guest", self.st.state)
        self.assertIn("没有待确认", res["reason"])

    def test_stale_order_version_does_not_overwrite(self):
        """§6.6：旧版本结果不得覆盖新需求。"""
        self.st.apply({"type": "visitor_detected"})
        self.st.apply({"type": "order_updated", "order_version": 5,
                       "items": [{"item_id": "water", "quantity": 1}]})
        res = self.st.apply({"type": "order_updated", "order_version": 3,
                             "items": [{"item_id": "souvenir", "quantity": 9}]})
        self.assertFalse(res["ok"])
        self.assertIn("过期", res["reason"])
        self.assertEqual("water", self.st.snapshot()["items"][0]["item_id"])
        self.assertEqual(5, self.st.snapshot()["order_version"])

    def test_empty_items_falls_back_to_prompt(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated", "items": []})
        self.assertEqual("guest", self.st.state)
        self.assertEqual([], self.st.snapshot()["items"])

    def test_unknown_event_type_rejected(self):
        res = self.st.apply({"type": "teleport"})
        self.assertFalse(res["ok"])
        self.assertEqual("idle", self.st.state)

    def test_non_dict_event_rejected(self):
        self.assertFalse(self.st.apply(["order_updated"])["ok"])

    def test_no_session_no_event(self):
        self.assertFalse(self.st.apply({"type": "confirmed", **binding(self.st)})["ok"])

    def test_mismatch_shows_reason(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})
        self.st.apply({"type": "mismatch", "reason": "把纪念品认成了宣传资料"})
        snap = self.st.snapshot()
        self.assertEqual("error", snap["state"])
        self.assertEqual("把纪念品认成了宣传资料", snap["reason"])

    def test_miss_names_the_item(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated", "items": [{"item_id": "water", "quantity": 1}]})
        self._flow("confirmed")
        self.st.apply({"type": "miss", "item_id": "water"})
        snap = self.st.snapshot()
        # 用户约定：漏拿 / 错拿先承认自己可能没听清，具体漏了哪件写在副标上
        self.assertEqual("可能我没有听清楚，能再说一遍吗", snap["headline"])
        self.assertIn("瓶装水", snap["note"])
        self.assertEqual("O_o", snap["expression"])
        self.assertEqual("miss", snap["scene"])

    def test_done_clears_the_order(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})
        self._flow("confirmed", "done")
        snap = self.st.snapshot()
        self.assertEqual([], snap["items"])
        self.assertEqual(1, snap["order_version"])
        self.assertIsNone(snap["confirmation_id"])

    def test_reset_returns_to_calm(self):
        self._flow("visitor_detected", "reset")
        self.assertEqual("-_-", self.st.expression())
        self.assertEqual("", self.st.snapshot()["headline"])

    def test_turn_id_recorded(self):
        self.st.apply({"type": "visitor_detected", "turn_id": "t_07"})
        self.assertEqual("t_07", self.st.snapshot()["turn_id"])

    def test_pointing_flag_defaults_false(self):
        """§9：未真正指向时，快照必须能标出来。"""
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})
        self.assertFalse(self.st.snapshot()["pointing_executed"])
        self.st.apply({"type": "order_updated", "pointing_executed": True,
                       "items": [{"item_id": "water", "quantity": 1}]})
        self.assertTrue(self.st.snapshot()["pointing_executed"])

    def test_confirmation_id_follows_version(self):
        self._flow("visitor_detected")
        self.st.apply({"type": "order_updated", "order_version": 4,
                       "items": [{"item_id": "water", "quantity": 1}]})
        self.assertEqual("c_v4", self.st.snapshot()["confirmation_id"])

    # ----------------------------------------------------- 快照形态

    def test_snapshot_is_json_safe(self):
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})
        text = json.dumps(self.st.snapshot(), ensure_ascii=False)
        self.assertIn("瓶装水", text)

    def test_snapshot_carries_protocol_ids(self):
        snap = self.st.snapshot()
        for key in ("schema_version", "session_id", "turn_id",
                    "order_version", "confirmation_id", "ts_ms"):
            self.assertIn(key, snap)

    def test_timestamp_uses_injected_clock(self):
        st = FaceState(now_ms=lambda: 4242)
        self.assertEqual(4242, st.snapshot()["ts_ms"])

    def test_subscriber_gets_updates(self):
        q, unsub = self.st.subscribe()
        first = q.get_nowait()
        self.assertEqual("idle", first["state"])
        self.st.apply({"type": "visitor_detected"})
        self.assertEqual("guest", q.get_nowait()["state"])
        unsub()
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})
        self.assertTrue(q.empty())

    # ------------------------------------------------------- 覆盖写入

    def test_replace_sets_display_directly(self):
        ok, err = self.st.replace({"state": "error", "headline": "外部自有状态",
                                   "items": [{"item_id": "paper", "quantity": 4}]})
        self.assertTrue(ok)
        self.assertIsNone(err)
        snap = self.st.snapshot()
        self.assertEqual("O_o", snap["expression"])
        self.assertEqual(4, snap["items"][0]["quantity"])

    def test_replace_rejects_unknown_state(self):
        ok, err = self.st.replace({"state": "party"})
        self.assertFalse(ok)
        self.assertIn("未知状态", err)
        self.assertEqual("idle", self.st.state)

    def test_replace_rejects_non_dict(self):
        self.assertFalse(self.st.replace("nope")[0])


class TestExpressionDecoupling(unittest.TestCase):
    """表情是独立轴：agent 接管后，状态流转不得再改动它。"""

    def setUp(self):
        self.st = FaceState(now_ms=clock())

    def _to_confirm(self):
        self.st.apply({"type": "visitor_detected"})
        self.st.apply({"type": "order_updated",
                       "items": [{"item_id": "water", "quantity": 1}]})

    # ------------------------------------------------------------ 默认行为

    def test_defaults_to_policy_mode(self):
        self.assertEqual("policy", self.st.expression_mode)
        self.assertEqual("-_-", self.st.expression())

    def test_policy_mode_still_follows_state(self):
        self._to_confirm()
        self.assertEqual("(*^ω^*)", self.st.expression())
        acknowledge(self.st)
        self.st.apply({"type": "confirmed", **binding(self.st)})
        self.assertEqual("(≧∇≦)", self.st.expression())

    # ------------------------------------------------------------ 接管

    def test_set_expression_takes_over(self):
        res = self.st.apply({"type": "set_expression", "expression": "(＾ω＾)"})
        self.assertTrue(res["ok"])
        self.assertEqual("manual", self.st.expression_mode)
        self.assertEqual("(＾ω＾)", self.st.expression())

    def test_transitions_do_not_touch_manual_expression(self):
        self.st.apply({"type": "set_expression", "expression": "(￣▽￣)"})
        self._to_confirm()
        self.assertEqual("confirm", self.st.state)
        self.assertEqual("(￣▽￣)", self.st.expression())
        acknowledge(self.st)
        self.st.apply({"type": "confirmed", **binding(self.st)})
        self.assertEqual("executing", self.st.state)
        self.assertEqual("(￣▽￣)", self.st.expression())
        self.st.apply({"type": "miss", "item_id": "water"})
        self.assertEqual("error", self.st.state)
        self.assertEqual("(￣▽￣)", self.st.expression())

    def test_auto_expression_hands_back_control(self):
        self.st.apply({"type": "set_expression", "expression": "(￣▽￣)"})
        self._to_confirm()
        self.st.apply({"type": "auto_expression"})
        self.assertEqual("policy", self.st.expression_mode)
        self.assertEqual("(*^ω^*)", self.st.expression())

    def test_reset_releases_manual_face(self):
        self.st.apply({"type": "set_expression", "expression": "(￣▽￣)"})
        self.st.apply({"type": "reset"})
        self.assertEqual("policy", self.st.expression_mode)
        self.assertEqual("-_-", self.st.expression())

    def test_done_keeps_agent_owned_face(self):
        """交付完成不等于收回 agent 的表情归属。"""
        self.st.apply({"type": "set_expression", "expression": "(＾ω＾)"})
        self.st.apply({"type": "done"})
        self.assertEqual("idle", self.st.state)
        self.assertEqual("manual", self.st.expression_mode)
        self.assertEqual("(＾ω＾)", self.st.expression())

    # ------------------------------------------------------------ 校验

    def test_empty_expression_rejected(self):
        for bad in ("", "   ", None, 0):
            res = self.st.apply({"type": "set_expression", "expression": bad})
            self.assertFalse(res["ok"], repr(bad))
        self.assertEqual("policy", self.st.expression_mode)

    def test_long_expression_truncated(self):
        self.st.apply({"type": "set_expression", "expression": "(" + "口" * 40 + ")"})
        self.assertEqual(MAX_EXPRESSION_LEN, len(self.st.expression()))

    def test_expression_survives_json(self):
        self.st.apply({"type": "set_expression", "expression": "(＾ω＾)"})
        snap = json.loads(json.dumps(self.st.snapshot(), ensure_ascii=False))
        self.assertEqual("(＾ω＾)", snap["expression"])
        self.assertEqual("manual", snap["expression_mode"])

    def test_snapshot_exposes_both_axes(self):
        self.st.apply({"type": "set_expression", "expression": "(＾ω＾)"})
        snap = self.st.snapshot()
        self.assertIn("expression_mode", snap)
        # agent 能看到「若交还给 policy 会显示什么」
        self.assertEqual("-_-", snap["expression_auto"])
        self.assertNotEqual(snap["expression"], snap["expression_auto"])

    # ------------------------------------------------------------ 自定义 policy

    def test_custom_policy_overrides_default_table(self):
        st = FaceState(policy=lambda s: {"idle": "·_·"}.get(s))
        self.assertEqual("·_·", st.expression())
        st.apply({"type": "visitor_detected"})
        # policy 没覆盖的状态回落到默认表
        self.assertEqual("(*^ω^*)", st.expression())

    def test_policy_can_be_replaced_by_caller(self):
        st = FaceState(policy=lambda s: "X_X")
        st.apply({"type": "visitor_detected"})
        st.apply({"type": "confirmed"})
        self.assertEqual("X_X", st.expression())

    def test_bad_policy_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            FaceState(policy="not-callable")

    def test_bad_mode_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            FaceState(expression_mode="random")

    def test_initial_expression_honoured_in_manual_mode(self):
        st = FaceState(expression="(＾ω＾)", expression_mode="manual")
        self.assertEqual("(＾ω＾)", st.expression())

    # ------------------------------------------------------------ 覆盖写入

    def test_replace_with_expression_implies_manual(self):
        ok, _ = self.st.replace({"state": "executing", "expression": "(＾ω＾)"})
        self.assertTrue(ok)
        self.assertEqual("manual", self.st.expression_mode)
        self.st.apply({"type": "done"})
        self.assertEqual("(＾ω＾)", self.st.expression())

    def test_replace_can_keep_policy_while_seeding_face(self):
        ok, _ = self.st.replace({"state": "guest", "expression": "(＾ω＾)",
                                 "expression_mode": "policy"})
        self.assertTrue(ok)
        self.assertEqual("policy", self.st.expression_mode)
        # 交还推导权后，表情仍由 policy 决定
        self.assertEqual("(*^ω^*)", self.st.expression())

    def test_replace_rejects_bad_mode(self):
        ok, err = self.st.replace({"state": "idle", "expression_mode": "vibe"})
        self.assertFalse(ok)
        self.assertIn("expression_mode", err)


class TestTextChannel(unittest.TestCase):
    """文字与表情同构：接管期间状态机只留草稿，交还时草稿落屏。"""

    def setUp(self):
        self.st = FaceState()

    def _to_confirm(self):
        self.st.apply({"type": "visitor_detected"})
        self.st.apply({"type": "order_updated", "order_version": 1,
                       "items": [{"item_id": "water", "quantity": 2}]})

    def test_set_text_takes_over(self):
        self.st.apply({"type": "set_text", "headline": "欢迎光临", "note": "有事您开口"})
        self.assertEqual("manual", self.st.text_mode)
        self.assertEqual("欢迎光临", self.st.snapshot()["headline"])

    def test_text_alias_matches_http_shape(self):
        self.st.apply({"type": "set_text", "text": "限时体验"})
        self.assertEqual("限时体验", self.st.snapshot()["headline"])

    def test_transitions_do_not_overwrite_manual_text(self):
        self.st.apply({"type": "set_text", "headline": "限时体验"})
        self._to_confirm()
        self.assertEqual("限时体验", self.st.snapshot()["headline"])

    def test_auto_text_restores_the_draft(self):
        self.st.apply({"type": "set_text", "headline": "限时体验"})
        self._to_confirm()
        self.st.apply({"type": "auto_text"})
        snap = self.st.snapshot()
        self.assertEqual("policy", snap["text_mode"])
        self.assertIn("瓶装水×2", snap["headline"])

    def test_draft_is_visible_even_while_taken_over(self):
        self.st.apply({"type": "set_text", "headline": "限时体验"})
        self._to_confirm()
        self.assertIn("瓶装水", self.st.snapshot()["headline_auto"])

    def test_empty_text_rejected(self):
        before = self.st.snapshot()["headline"]
        res = self.st.apply({"type": "set_text"})
        self.assertFalse(res["ok"])
        self.assertEqual("policy", self.st.text_mode)
        self.assertEqual(before, self.st.snapshot()["headline"])

    def test_long_text_clamped(self):
        self.st.apply({"type": "set_text", "headline": "字" * 200})
        self.assertEqual(MAX_HEADLINE_LEN, len(self.st.snapshot()["headline"]))

    def test_reset_releases_text(self):
        self.st.apply({"type": "set_text", "headline": "限时体验"})
        self.st.apply({"type": "reset"})
        snap = self.st.snapshot()
        self.assertEqual("policy", snap["text_mode"])
        self.assertEqual("", snap["headline"])

    def test_done_keeps_operator_text(self):
        self.st.apply({"type": "set_text", "headline": "感谢光临"})
        self.st.apply({"type": "done"})
        self.assertEqual("感谢光临", self.st.snapshot()["headline"])


class TestDisplayChannel(unittest.TestCase):
    """屏面通道不碰状态机：改亮度不会推进任何一屏内容。"""

    def setUp(self):
        self.st = FaceState()

    def test_defaults(self):
        snap = self.st.snapshot()
        self.assertEqual("face", snap["display_mode"])
        self.assertTrue(snap["power"])
        self.assertEqual(DEFAULT_BRIGHTNESS, snap["brightness"])
        self.assertEqual(DEFAULT_ACCENT, snap["accent"])

    def test_set_display_leaves_state_alone(self):
        self.st.apply({"type": "visitor_detected"})
        res = self.st.apply({"type": "set_display", "brightness": 40, "accent": "mint"})
        self.assertTrue(res["ok"])
        self.assertEqual("guest", self.st.state)
        snap = self.st.snapshot()
        self.assertEqual((40, "mint"), (snap["brightness"], snap["accent"]))

    def test_brightness_out_of_range_rejected(self):
        for value in (0, 5, 101, 999):
            self.assertFalse(self.st.apply({"type": "set_display", "brightness": value})["ok"],
                            value)
        self.assertEqual(DEFAULT_BRIGHTNESS, self.st.snapshot()["brightness"])

    def test_brightness_accepts_numeric_string(self):
        self.assertTrue(self.st.apply({"type": "set_display", "brightness": "55"})["ok"])
        self.assertEqual(55, self.st.snapshot()["brightness"])

    def test_unknown_accent_rejected(self):
        res = self.st.apply({"type": "set_display", "accent": "neon"})
        self.assertFalse(res["ok"])
        self.assertIn("accent", res["reason"])

    def test_power_off_and_back(self):
        self.st.apply({"type": "set_display", "power": False})
        self.assertFalse(self.st.snapshot()["power"])
        self.st.apply({"type": "set_display", "power": True})
        self.assertTrue(self.st.snapshot()["power"])

    def test_image_mode_needs_an_image(self):
        res = self.st.apply({"type": "set_display", "display_mode": "image"})
        self.assertFalse(res["ok"])
        self.assertEqual("face", self.st.snapshot()["display_mode"])

    def test_empty_set_display_rejected(self):
        self.assertFalse(self.st.apply({"type": "set_display"})["ok"])

    def test_state_change_releases_the_screen(self):
        self.st.set_image(b"\x89PNG", "image/png")
        self.st.apply({"type": "set_display", "display_mode": "image"})
        self.assertEqual("image", self.st.snapshot()["display_mode"])
        self.st.apply({"type": "visitor_detected"})
        self.assertEqual("face", self.st.snapshot()["display_mode"])

    def test_replace_carries_display_fields(self):
        ok, err = self.st.replace({"state": "idle", "brightness": 20, "accent": "ice"})
        self.assertTrue(ok, err)
        self.assertEqual((20, "ice"),
                         (self.st.snapshot()["brightness"], self.st.snapshot()["accent"]))

    def test_replace_rejects_bad_display_field(self):
        ok, err = self.st.replace({"state": "idle", "brightness": 200})
        self.assertFalse(ok)
        self.assertIn("brightness", err)
        self.assertEqual(DEFAULT_BRIGHTNESS, self.st.snapshot()["brightness"])


class TestImageChannel(unittest.TestCase):
    def setUp(self):
        self.st = FaceState()

    def test_snapshot_holds_a_version_not_the_bytes(self):
        self.st.set_image(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "image/png")
        snap = self.st.snapshot()
        self.assertTrue(snap["has_image"])
        self.assertEqual(1, snap["image_version"])
        self.assertEqual("image/png", snap["image_mime"])
        self.assertNotIn("image", snap)
        self.assertEqual(32 + 8, len(self.st.get_image()[0]))

    def test_version_bumps_so_the_page_refetches(self):
        self.st.set_image(b"a", "image/png")
        first = self.st.snapshot()["image_version"]
        self.st.set_image(b"b", "image/png")
        self.assertEqual(first + 1, self.st.snapshot()["image_version"])

    def test_type_whitelist(self):
        for mime in IMAGE_TYPES:
            self.assertTrue(self.st.set_image(b"payload", mime)[0], mime)
        for mime in ("application/x-msdownload", "text/html", "", None):
            ok, err = self.st.set_image(b"payload", mime)
            self.assertFalse(ok, mime)
            self.assertIn("不支持", err)

    def test_oversize_rejected(self):
        ok, err = self.st.set_image(b"x" * (MAX_IMAGE_BYTES + 1), "image/png")
        self.assertFalse(ok)
        self.assertIn("MB", err)
        self.assertFalse(self.st.snapshot()["has_image"])

    def test_empty_bytes_rejected(self):
        self.assertFalse(self.st.set_image(b"", "image/png")[0])
        self.assertFalse(self.st.set_image("not bytes", "image/png")[0])

    def test_clear_falls_back_to_face_mode(self):
        self.st.set_image(b"a", "image/png")
        self.st.apply({"type": "set_display", "display_mode": "image"})
        ok, err = self.st.clear_image()
        self.assertTrue(ok, err)
        self.assertEqual("face", self.st.snapshot()["display_mode"])
        self.assertFalse(self.st.clear_image()[0])

    def test_mime_parameters_stripped(self):
        self.assertTrue(self.st.set_image(b"a", "image/jpeg;charset=binary")[0])
        self.assertEqual("image/jpeg", self.st.snapshot()["image_mime"])


class TestExpressionEventsOverHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FaceServer(port=0)
        cls.srv.start()
        cls.base = cls.srv.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.machine.replace({"state": "idle", "items": [], "expression_mode": "policy"})

    def _post(self, path, payload):
        req = urllib.request.Request(self.base + path,
                                     data=json.dumps(payload, ensure_ascii=False).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_expression_endpoint_takes_over(self):
        status, body = self._post("/api/expression", {"expression": "(＾ω＾)"})
        self.assertEqual(200, status)
        self.assertEqual("manual", body["state"]["expression_mode"])
        self.assertEqual("(＾ω＾)", body["state"]["expression"])

    def test_expression_endpoint_releases(self):
        self._post("/api/expression", {"expression": "(＾ω＾)"})
        self._post("/api/event", {"type": "visitor_detected"})
        status, body = self._post("/api/expression", {"auto": True})
        self.assertEqual(200, status)
        self.assertEqual("policy", body["state"]["expression_mode"])
        self.assertEqual("(*^ω^*)", body["state"]["expression"])

    def test_expression_endpoint_rejects_blank(self):
        status, body = self._post("/api/expression", {"expression": "  "})
        self.assertEqual(409, status)
        self.assertEqual("policy", body["state"]["expression_mode"])

    def test_agent_face_survives_state_changes_over_http(self):
        self._post("/api/expression", {"expression": "o(*^*)o"})
        self._post("/api/event", {"type": "visitor_detected"})
        _, body = self._post("/api/event", {
            "type": "order_updated", "items": [{"item_id": "water", "quantity": 1}]})
        self.assertEqual("confirm", body["state"]["state"])
        self.assertEqual("o(*^*)o", body["state"]["expression"])


if __name__ == "__main__":
    unittest.main()
