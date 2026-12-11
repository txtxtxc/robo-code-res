"""Spoken restarts and descriptors must not erase semantic conditions."""
import unittest

from visual_language_agent import UnderstandingAgent, observation_from_ml
from visual_language_agent.parser import parse_utterance
from visual_language_agent.presentation import format_understanding
from visual_language_agent.speech_normalizer import normalize_speech


class ColloquialTest(unittest.TestCase):
    def understand(self, text):
        return UnderstandingAgent().start_turn(text, session_id="colloquial", turn_id="t1")

    def test_user_restart_with_tiger_description(self):
        text = "我想要那个我想要一个纪念品那个跟长得像老虎的那个纪念品"
        result = self.understand(text)
        self.assertEqual(result["state"], "waiting_vision")
        self.assertEqual(result["raw_text"], text)
        self.assertEqual(len(result["changes"]), 1)
        change = result["changes"][0]
        self.assertEqual(change["quantity"], 1)
        self.assertEqual(change["reference"]["item_id_hint"], "souvenir")
        self.assertEqual(change["reference"]["visual_attributes"]["appearance"], ["长得像老虎"])
        self.assertIn("长得像老虎", format_understanding(result))

    def test_repeated_verb_and_preposition_do_not_block_position(self):
        for side in ("左边", "右边"):
            text = f"帮我在{side}拿拿一瓶{side}的可乐"
            result = self.understand(text)
            self.assertEqual(result["state"], "waiting_vision")
            change = result["changes"][0]
            self.assertEqual(change["reference"]["item_id_hint"], "coke")
            self.assertEqual(change["reference"]["spatial_constraint"]["raw_text"], side)
            self.assertEqual(change["quantity"], 1)
            self.assertEqual(result["raw_text"], text)

    def test_complaint_does_not_create_a_task(self):
        result = self.understand("这也太垃圾了性能能修可以显示示")
        self.assertEqual(result["state"], "ignored")
        self.assertEqual(result["tasks"], [])
        self.assertIn("未检测到任务", format_understanding(result))

    def test_filler_and_stutter_still_allow_explicit_request(self):
        result = self.understand("嗯我我想要拿拿一瓶水")
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["tasks"][0]["quantity"], 1)
        self.assertEqual(result["tasks"][0]["item_id"], "water")

    def test_appearance_variants(self):
        for phrase in ("长得像老虎", "看起来像小熊", "形状像兔子", "外形像恐龙", "像老虎"):
            result = self.understand("我要一个" + phrase + "的纪念品")
            self.assertEqual(result["state"], "waiting_vision", phrase)
            attrs = result["changes"][0]["reference"]["visual_attributes"]
            self.assertEqual(attrs["appearance"], [phrase])

    def test_color_is_not_guessed_from_brand(self):
        result = self.understand("我想要那个红色的可乐")
        self.assertEqual(result["state"], "waiting_vision")
        self.assertEqual(result["changes"][0]["reference"]["visual_attributes"]["color"], ["红色"])
        self.assertEqual(result["tasks"], [])

    def test_multiple_targets_are_not_merged_as_stutter(self):
        for text in ("我要这个和那个", "我要这个和这个", "那个两瓶还有那个一瓶", "这个来两瓶那个来一瓶"):
            self.assertEqual(self.understand(text)["state"], "clarifying", text)

    def test_control_words_and_quantities_survive_normalization(self):
        for text in ("不要两瓶水改成一瓶水", "取消", "一一瓶水", "两瓶水和三瓶可乐", "不在左边的可乐"):
            self.assertEqual(normalize_speech(text), text)
        result = self.understand("不要两瓶水改成一瓶水")
        self.assertEqual(result["tasks"][0]["quantity"], 1)

    def test_unknown_brand_unknown_action_still_clarify(self):
        for text in ("百事可乐两瓶", "把这个扔了", "把水放到窗台上", "水两瓶面包一份"):
            self.assertEqual(self.understand(text)["state"], "clarifying", text)

    def test_negative_visual_descriptions_are_not_reversed(self):
        for text in ("我想要一个不像老虎的纪念品", "不是红色的可乐", "不在左边的可乐"):
            result = self.understand(text)
            self.assertEqual(result["state"], "clarifying")
            self.assertEqual(result["tasks"], [])
            self.assertIn("否定", result["clarification"])

    def test_new_description_needs_more_than_brand_match(self):
        agent = UnderstandingAgent()
        frame = {"frame_id": "test", "image_sha256": "a"*64, "camera_id": "head", "width": 100, "height": 100}
        pending = agent.start_turn("我要一个长得像老虎的纪念品", session_id="s", turn_id="t", frame=frame)
        result = agent.provide_vision(observation_from_ml({"status": "unique", "target_name": "纪念品",
                                                         "tip_reliable": True}, frame, pending))
        self.assertEqual(result["state"], "clarifying")
        self.assertEqual(result["tasks"], [])


if __name__ == '__main__':
    unittest.main()
