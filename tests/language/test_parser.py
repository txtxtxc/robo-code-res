# -*- coding: utf-8 -*-
"""parser 层语义测试：以 examples/utterances.jsonl 为真实语义夹具，
并补充协议校验、窗口逻辑与规则 8（未知物品不得猜测）等边界。"""

import json
import os
import unittest

from zhike.language.parser import (
    IntentValidationError,
    ItemCatalog,
    UtteranceParser,
    chinese_number,
    load_json_file,
    validate_intent,
)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXAMPLES = os.path.join(_PROJECT_ROOT, "zhike", "language", "examples")


def make_parser():
    catalog = ItemCatalog(load_json_file(os.path.join(EXAMPLES, "catalog.json"), "catalog"))
    return UtteranceParser(catalog, {"max_quantity_per_item": 5})


def context(now_ms=1000, pending=None, order_version=0):
    return {
        "session_id": "s_demo",
        "turn_id": "t_1",
        "order_version": order_version,
        "now_ms": now_ms,
        "pending_confirmation": pending,
    }


def as_changes(intent):
    return [
        {
            "operation": c["operation"],
            "kind": c["reference"]["kind"],
            "item_id": c["reference"]["item_id"],
            "rank": c["reference"]["rank"],
            "quantity": c["quantity"],
        }
        for c in intent["changes"]
    ]


class FixtureCases(unittest.TestCase):
    """全部样例逐条比对预期语义，而不是硬编码模块输出。"""

    @classmethod
    def setUpClass(cls):
        cls.parser = make_parser()
        cls.cases = []
        with open(os.path.join(EXAMPLES, "utterances.jsonl"), encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    cls.cases.append(json.loads(line))

    def test_all_fixtures(self):
        for case in self.cases:
            with self.subTest(case_id=case["id"], text=case["text"]):
                ctx = context(
                    now_ms=case.get("now_ms", 1000),
                    pending=case.get("pending"),
                )
                intent = self.parser.parse(case["text"], ctx, case.get("last_item_id"))
                expect = case.get("expect", {})
                if "changes" in expect:
                    self.assertEqual(as_changes(intent), expect["changes"])
                for key in ("confirmation", "confirmation_id", "cancel_order", "needs_clarification"):
                    if key in expect:
                        self.assertEqual(intent[key], expect[key], msg=f"{case['id']} {key}")
                if "question" in expect:
                    self.assertEqual(intent["question"] is not None, expect["question"])
                validate_intent(intent)

    def test_at_least_30_cases(self):
        self.assertGreaterEqual(len(self.cases), 30)


class SemanticRules(unittest.TestCase):
    def setUp(self):
        self.parser = make_parser()

    def test_set_and_add_and_remove(self):
        self.assertEqual(
            as_changes(self.parser.parse("两瓶水", context())),
            [{"operation": "set_quantity", "kind": "item", "item_id": "water", "rank": None, "quantity": 2}],
        )
        self.assertEqual(
            as_changes(self.parser.parse("再加两瓶水", context())),
            [{"operation": "add_quantity", "kind": "item", "item_id": "water", "rank": None, "quantity": 2}],
        )
        self.assertEqual(
            as_changes(self.parser.parse("水不要了", context())),
            [{"operation": "remove_item", "kind": "item", "item_id": "water", "rank": None, "quantity": None}],
        )

    def test_compound_keeps_each_operation_and_order(self):
        intent = self.parser.parse("纸一份，水两瓶，纪念品不要", context())
        self.assertEqual(
            [(c["operation"], c["reference"]["item_id"]) for c in intent["changes"]],
            [("set_quantity", "paper"), ("set_quantity", "water"), ("remove_item", "souvenir")],
        )

    def test_correction_sentence_final_meaning(self):
        changes = as_changes(self.parser.parse("水不要两瓶，要一瓶", context()))
        self.assertEqual(changes, [{"operation": "set_quantity", "kind": "item", "item_id": "water", "rank": None, "quantity": 1}])

    def test_pointing_reference_passthrough(self):
        changes = as_changes(self.parser.parse("这个来两份", context()))
        self.assertEqual(changes[0]["kind"], "pointing")
        self.assertIsNone(changes[0]["item_id"])

    def test_rank_from_visitor_left(self):
        changes = as_changes(self.parser.parse("从我左边第二个来一份", context()))
        self.assertEqual(changes[0]["kind"], "rank")
        self.assertEqual(changes[0]["rank"], 2)

    def test_robot_side_must_clarify(self):
        intent = self.parser.parse("你的左边那个来一份", context())
        self.assertTrue(intent["needs_clarification"])
        self.assertEqual(intent["changes"], [])

    def test_unknown_item_not_mapped(self):
        intent = self.parser.parse("面包来两个", context())
        self.assertTrue(intent["needs_clarification"])
        self.assertEqual(intent["changes"], [])

    def test_over_limit_and_zero_require_clarify(self):
        for text in ("十瓶水", "零瓶水"):
            with self.subTest(text=text):
                intent = self.parser.parse(text, context())
                self.assertTrue(intent["needs_clarification"])
                self.assertEqual(intent["changes"], [])

    def test_stop_request_is_not_order(self):
        intent = self.parser.parse("停一下", context())
        self.assertFalse(intent["cancel_order"])
        self.assertEqual(intent["changes"], [])
        self.assertIsNotNone(intent["clarification_text"])

    def test_cancel_business(self):
        intent = self.parser.parse("取消本次领取", context())
        self.assertTrue(intent["cancel_order"])

    def test_confirmation_requires_window(self):
        intent = self.parser.parse("OK", context())
        self.assertIsNone(intent["confirmation"])
        self.assertTrue(intent["needs_clarification"])

    def test_expired_window_not_accepted(self):
        pending = {"id": "c1", "purpose": "order", "order_version": 0, "opened_at_ms": 0, "expires_at_ms": 900}
        intent = self.parser.parse("对", context(now_ms=1000, pending=pending))
        self.assertIsNone(intent["confirmation"])

    def test_version_mismatch_not_accepted(self):
        pending = {"id": "c1", "purpose": "order", "order_version": 3, "opened_at_ms": 0, "expires_at_ms": 9000}
        intent = self.parser.parse("对", context(now_ms=1000, pending=pending, order_version=4))
        self.assertIsNone(intent["confirmation"])

    def test_change_and_confirmation_together(self):
        pending = {"id": "c1", "purpose": "order", "order_version": 0, "opened_at_ms": 0, "expires_at_ms": 9000}
        intent = self.parser.parse("好的，再加一瓶水", context(pending=pending))
        self.assertEqual(intent["confirmation"], "accept")
        self.assertEqual(intent["confirmation_id"], "c1")
        self.assertEqual(as_changes(intent), [{"operation": "add_quantity", "kind": "item", "item_id": "water", "rank": None, "quantity": 1}])

    def test_question_and_order_independent(self):
        intent = self.parser.parse("水两瓶，活动几点开始", context())
        self.assertEqual(intent["question"], "活动几点开始")
        self.assertEqual(as_changes(intent), [{"operation": "set_quantity", "kind": "item", "item_id": "water", "rank": None, "quantity": 2}])

    def test_chinese_numbers(self):
        self.assertEqual(chinese_number("十"), 10)
        self.assertEqual(chinese_number("十二"), 12)
        self.assertEqual(chinese_number("二十"), 20)
        self.assertIsNone(chinese_number("水"))

    def test_context_invalid_raises(self):
        with self.assertRaises(ValueError):
            self.parser.parse("两瓶水", {"session_id": "", "now_ms": 1})
        with self.assertRaises(ValueError):
            self.parser.parse("两瓶水", {"session_id": "s", "now_ms": "x"})
        with self.assertRaises(ValueError):
            self.parser.parse("   ", context())


class ProtocolValidation(unittest.TestCase):
    def _intent(self):
        return json.loads(json.dumps({
            "schema_version": "1.0", "session_id": "s", "turn_id": "t", "order_version": 0,
            "ts_ms": 1, "changes": [], "confirmation": None, "confirmation_id": None,
            "cancel_order": False, "question": None, "needs_clarification": False, "clarification_text": None,
        }))

    def test_bool_quantity_rejected(self):
        intent = self._intent()
        intent["changes"] = [{
            "operation": "set_quantity",
            "reference": {"kind": "item", "item_id": "water", "rank": None, "perspective": "visitor", "raw_text": "水"},
            "quantity": True,
        }]
        with self.assertRaises(IntentValidationError):
            validate_intent(intent)

    def test_remove_item_quantity_must_be_null(self):
        intent = self._intent()
        intent["changes"] = [{
            "operation": "remove_item",
            "reference": {"kind": "item", "item_id": "water", "rank": None, "perspective": "visitor", "raw_text": "水"},
            "quantity": 1,
        }]
        with self.assertRaises(IntentValidationError):
            validate_intent(intent)

    def test_confirmation_without_id_rejected(self):
        intent = self._intent()
        intent["confirmation"] = "accept"
        with self.assertRaises(IntentValidationError):
            validate_intent(intent)

    def test_rank_zero_rejected(self):
        intent = self._intent()
        intent["changes"] = [{
            "operation": "set_quantity",
            "reference": {"kind": "rank", "item_id": None, "rank": 0, "perspective": "visitor", "raw_text": "第零个"},
            "quantity": 1,
        }]
        with self.assertRaises(IntentValidationError):
            validate_intent(intent)


if __name__ == "__main__":
    unittest.main()
