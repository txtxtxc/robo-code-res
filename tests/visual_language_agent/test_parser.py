"""Deterministic parser tests for visual_language_agent.

Run from the repository root:
    python -m unittest discover -s tests/visual_language_agent -v
or:
    python -m unittest tests.visual_language_agent.test_parser -v

These tests cover only local rule understanding. Real limits that are NOT
tested here because they are unsupported on purpose: camera/frame handling,
pointing/rank resolution, model or network inference, and robot execution.
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from visual_language_agent.parser import find_item_id, item_info, parse_utterance


def item_changes(result):
    return [
        (change["operation"], change["reference"].get("item_id"), change["quantity"])
        for change in result["changes"]
        if change["reference"]["kind"] == "item"
    ]


class OutputShapeTests(unittest.TestCase):
    def test_result_has_only_contract_keys(self):
        result = parse_utterance("拿一瓶水")
        self.assertEqual(
            set(result), {"raw_text", "kind", "changes", "reason"}
        )

    def test_raw_text_is_preserved_verbatim(self):
        text = "  请给我拿一瓶水  "
        result = parse_utterance(text)
        self.assertEqual(result["raw_text"], text)
        self.assertEqual(result["kind"], "task")

    def test_empty_text_clarifies(self):
        for text in ("", "   ", "\u3000"):
            with self.subTest(text=text):
                result = parse_utterance(text)
                self.assertEqual(result["kind"], "clarify")
                self.assertEqual(result["changes"], [])
                self.assertTrue(result["reason"])

    def test_non_string_text_is_rejected(self):
        with self.assertRaises(TypeError):
            parse_utterance(123)


class ExplicitItemTests(unittest.TestCase):
    def test_water_task(self):
        result = parse_utterance("拿一瓶水")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(result["reason"], "")
        self.assertEqual(
            result["changes"],
            [
                {
                    "operation": "set_quantity",
                    "quantity": 1,
                    "reference": {
                        "kind": "item",
                        "item_id": "water",
                        "raw_text": "拿一瓶水",
                    },
                }
            ],
        )

    def test_legacy_and_new_catalog_items(self):
        cases = {
            "两瓶可乐": ("coke", 2),
            "一瓶可口可乐": ("coke", 1),
            "一瓶雪碧": ("sprite", 1),
            "芬达两罐": ("fanta", 2),
            "资料一份": ("paper", 1),
            "纪念品两个": ("souvenir", 2),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = parse_utterance(text)
                self.assertEqual(result["kind"], "task")
                self.assertEqual(item_changes(result), [("set_quantity",) + expected])

    def test_add_quantity(self):
        result = parse_utterance("再来两瓶水")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(item_changes(result), [("add_quantity", "water", 2)])

    def test_remove_item(self):
        result = parse_utterance("水不要了")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(item_changes(result), [("remove_item", "water", None)])

    def test_quantity_correction_keeps_final_quantity(self):
        result = parse_utterance("不要两瓶水，改成一瓶水")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(item_changes(result), [("set_quantity", "water", 1)])

    def test_two_items_preserved(self):
        result = parse_utterance("水两瓶，可乐一瓶")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(
            item_changes(result),
            [("set_quantity", "water", 2), ("set_quantity", "coke", 1)],
        )

    def test_unit_does_not_imply_item(self):
        result = parse_utterance("再来两瓶")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["changes"], [])

    def test_ambiguous_soda_unit_is_not_guessed(self):
        result = parse_utterance("来两罐")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["changes"], [])


class ReferenceTests(unittest.TestCase):
    def test_pointing_is_not_resolved(self):
        result = parse_utterance("我要这个")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(len(result["changes"]), 1)
        change = result["changes"][0]
        self.assertEqual(change["operation"], "set_quantity")
        self.assertEqual(change["quantity"], 1)
        self.assertEqual(change["reference"]["kind"], "pointing")
        self.assertNotIn("item_id", change["reference"])

    def test_pointing_with_quantity(self):
        result = parse_utterance("这个来两瓶")
        self.assertEqual(result["kind"], "task")
        change = result["changes"][0]
        self.assertEqual(change["reference"]["kind"], "pointing")
        self.assertEqual(change["quantity"], 2)

    def test_rank_is_not_resolved(self):
        result = parse_utterance("从我左边第二个")
        self.assertEqual(result["kind"], "task")
        change = result["changes"][0]
        self.assertEqual(change["reference"]["kind"], "rank")
        self.assertEqual(change["reference"]["rank"], 2)
        self.assertNotIn("item_id", change["reference"])


class CancelAndConfirmationTests(unittest.TestCase):
    def test_cancel_phrases(self):
        for text in ("取消本次领取", "取消"):
            with self.subTest(text=text):
                result = parse_utterance(text)
                self.assertEqual(result["kind"], "cancel")
                self.assertEqual(result["changes"], [])
                self.assertTrue(result["reason"])

    def test_stop_is_not_an_item_task(self):
        result = parse_utterance("停一下")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["changes"], [])
        self.assertIn("停止", result["reason"])

    def test_confirmation_is_not_authorization(self):
        for text in ("好的", "确认"):
            with self.subTest(text=text):
                result = parse_utterance(text)
                self.assertEqual(result["kind"], "clarify")
                self.assertEqual(result["changes"], [])


class ClarificationTests(unittest.TestCase):
    def test_two_coloured_cups_are_preserved_without_water_inference(self):
        result = parse_utterance("我要一个红色水杯和一个绿色水杯")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(len(result["changes"]), 2)
        for change, color in zip(result["changes"], ("红色", "绿色")):
            self.assertEqual(change["quantity"], 1)
            reference = change["reference"]
            self.assertEqual(reference["kind"], "unresolved")
            self.assertNotIn("item_id", reference)
            self.assertNotIn("item_id_hint", reference)
            self.assertIn("水杯", reference["raw_text"])
            self.assertEqual(reference["visual_attributes"], {"color": [color]})

    def test_same_catalog_item_with_distinct_colours_is_not_merged(self):
        result = parse_utterance("两瓶红色的水和一瓶绿色的水")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual([c["quantity"] for c in result["changes"]], [2, 1])
        self.assertEqual([c["reference"]["visual_attributes"]["color"]
                          for c in result["changes"]], [["红色"], ["绿色"]])

    def test_separate_pointing_references_remain_separate(self):
        result = parse_utterance("我要这个和那个")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(len(result["changes"]), 2)

    def test_one_described_item_does_not_colour_the_other_request(self):
        result = parse_utterance("一瓶红色的水和一份资料")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(len(result["changes"]), 2)
        self.assertEqual(result["changes"][0]["reference"]["visual_attributes"],
                         {"color": ["红色"]})
        self.assertNotIn("visual_attributes", result["changes"][1]["reference"])

    def test_single_cup_is_not_bottled_water(self):
        result = parse_utterance("一个红色水杯")
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["changes"][0]["reference"]["kind"], "unresolved")

    def assert_clarifies(self, text, keyword=None):
        result = parse_utterance(text)
        self.assertEqual(result["kind"], "clarify", msg=text)
        self.assertEqual(result["changes"], [], msg=text)
        self.assertTrue(result["reason"], msg=text)
        if keyword is not None:
            self.assertIn(keyword, result["reason"], msg=text)
        return result

    def test_unsupported_actions(self):
        for text in ("开门", "播放音乐", "帮我查一下天气", "把这个扔了", "把这个摔碎"):
            with self.subTest(text=text):
                self.assert_clarifies(text)

    def test_explicit_destination(self):
        self.assert_clarifies("把水放到窗台上", "放置位置")

    def test_color(self):
        for text in ("那个红色的", "红色的可乐"):
            result = parse_utterance(text)
            self.assertEqual(result["kind"], "task")
            reference = result["changes"][0]["reference"]
            self.assertEqual(reference["kind"], "pointing")
            self.assertEqual(reference["visual_attributes"]["color"], ["红色"])

    def test_unknown_brand_is_not_guessed(self):
        self.assert_clarifies("百事可乐两瓶", "百事")

    def test_valid_change_survives_unknown_item(self):
        result = parse_utterance("水两瓶，百事可乐两瓶")
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("百事", result["reason"])
        self.assertEqual(item_changes(result), [("set_quantity", "water", 2)])

    def test_partial_unknown_item_keeps_known_change(self):
        result = parse_utterance("水两瓶，面包一份")
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("面包", result["reason"])
        self.assertEqual(item_changes(result), [("set_quantity", "water", 2)])

    def test_fuzzy_quantity(self):
        for text in ("几瓶水", "来一点水", "半瓶水"):
            with self.subTest(text=text):
                self.assert_clarifies(text, "数量")

    def test_zero_quantity(self):
        for text in ("0瓶水", "零瓶水"):
            with self.subTest(text=text):
                self.assert_clarifies(text, "大于 0")

    def test_negative_quantity(self):
        for text in ("-1瓶水", "负一瓶水"):
            with self.subTest(text=text):
                self.assert_clarifies(text, "大于 0")

    def test_quantity_above_bound(self):
        for text in ("二十一瓶水", "25瓶水", "一百瓶水"):
            with self.subTest(text=text):
                self.assert_clarifies(text, "最多")

    def test_quantity_at_bound_is_allowed(self):
        result = parse_utterance("20瓶水")
        self.assertEqual(result["kind"], "task")
        self.assertEqual(item_changes(result), [("set_quantity", "water", 20)])

    def test_question_is_not_a_task(self):
        result = self.assert_clarifies("活动几点开始")
        self.assertIn("询问", result["reason"])

    def test_gibberish_clarifies(self):
        self.assert_clarifies("今天天气怎么样")


class CatalogLookupTests(unittest.TestCase):
    def test_item_info(self):
        self.assertEqual(
            item_info("water"),
            {"item_id": "water", "display_name": "水", "english_name": "water"},
        )
        self.assertEqual(
            item_info("coke"),
            {
                "item_id": "coke",
                "display_name": "可口可乐",
                "english_name": "coke",
            },
        )
        self.assertEqual(item_info("sprite")["english_name"], "sprite")
        self.assertEqual(item_info("fanta")["english_name"], "fanta")

    def test_item_info_rejects_unknown_id(self):
        with self.assertRaises(KeyError):
            item_info("cola")
        with self.assertRaises(KeyError):
            item_info("百事可乐")

    def test_find_item_id_matches_catalog_only(self):
        cases = {
            "water": "water",
            "水": "water",
            "矿泉水": "water",
            "paper": "paper",
            "资料": "paper",
            "纪念品": "souvenir",
            "可口可乐": "coke",
            "可乐": "coke",
            "coke": "coke",
            "COKE": "coke",
            "雪碧": "sprite",
            "芬达": "fanta",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.assertEqual(find_item_id(name), expected)

    def test_find_item_id_does_not_guess(self):
        for name in ("百事可乐", "百事", "cola", "红色的可乐", "", "   ", "两罐"):
            with self.subTest(name=name):
                self.assertIsNone(find_item_id(name))


if __name__ == "__main__":
    unittest.main()
