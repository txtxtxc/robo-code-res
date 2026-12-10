# -*- coding: utf-8 -*-
"""LanguageService 集成测试：固定接口、模型回退、展示状态、协议一致性。"""

import json
import os
import unittest

from zhike.language import LanguageService
from zhike.language.parser import validate_intent
from zhike.language.providers import ProviderFormatError, ProviderUnavailable

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_EX = os.path.join(_PROJECT_ROOT, "zhike", "language", "examples")


def base_config(**extra):
    config = {
        "provider": "offline",
        "speech_mode": "text",
        "catalog_path": os.path.join(_EX, "catalog.json"),
        "guide_path": os.path.join(_EX, "activity_guide.json"),
        "speech": {"audio_cases_path": os.path.join(_EX, "audio_cases.jsonl"), "audio_dir": os.path.join(_EX, "audio")},
    }
    config.update(extra)
    return config


def context(now_ms=1000):
    return {"session_id": "s_t", "turn_id": "t_1", "order_version": 0, "now_ms": now_ms, "pending_confirmation": None}


class FakeBrokenProvider:
    name = "fake"

    def status(self):
        return {"available": True, "reason": None}

    def complete(self, prompt, system="", timeout_s=None):
        raise ProviderFormatError("MODEL_BAD_JSON: 测试注入的非法格式")


class FakeGoodProvider:
    name = "fake"

    def __init__(self, payload):
        self.payload = payload

    def status(self):
        return {"available": True, "reason": None}

    def complete(self, prompt, system="", timeout_s=None):
        return self.payload


class ServiceBasics(unittest.TestCase):
    def setUp(self):
        self.service = LanguageService(base_config())

    def tearDown(self):
        self.service.close()

    def test_interpret_returns_valid_intent(self):
        intent = self.service.interpret("两瓶水", context())
        validate_intent(intent)
        self.assertEqual(intent["changes"][0]["quantity"], 2)

    def test_all_fixture_intents_pass_validation(self):
        with open(os.path.join(_EX, "utterances.jsonl"), encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                case = json.loads(line)
                ctx = context()
                ctx["pending_confirmation"] = case.get("pending")
                if case.get("now_ms"):
                    ctx["now_ms"] = case["now_ms"]
                intent = self.service.interpret(case["text"], ctx)
                validate_intent(intent)

    def test_last_item_memory(self):
        self.service.interpret("两瓶水", context())
        intent = self.service.interpret("改成一瓶", context())
        self.assertEqual(intent["changes"], [{
            "operation": "set_quantity",
            "reference": {
                "kind": "item", "item_id": "water", "rank": None,
                "perspective": "visitor", "raw_text": "改成一瓶",
            },
            "quantity": 1,
        }])

    def test_answer_question_citation_authentic(self):
        answer = self.service.answer_question("活动几点开始", context())
        self.assertTrue(answer["supported"])
        with open(os.path.join(_EX, "activity_guide.json"), encoding="utf-8") as handle:
            raw = json.load(handle)
        texts = {s["text"] for src in raw["sources"] for s in src["sections"]}
        for citation in answer["citations"]:
            self.assertIn(citation["quote"], texts)

    def test_present_poll_text_mode_completion_time(self):
        reply = {"schema_version": "1.0", "session_id": "s_t", "kind": "progress",
                 "text": "好的，两瓶水", "confirmation_id": None, "order_version": 0}
        pid = self.service.present(reply, 5000)
        early = self.service.poll_presentation(pid, 5100)
        self.assertEqual(early["state"], "playing")
        self.assertEqual(early["mode"], "text")
        done = self.service.poll_presentation(pid, 6000)
        self.assertEqual(done["state"], "completed")
        self.assertEqual(done["finished_at_ms"], 5000 + self.service._speech.text_display_ms)

    def test_poll_unknown_id(self):
        with self.assertRaises(KeyError):
            self.service.poll_presentation("pres_missing", 1000)

    def test_provider_defaults_offline(self):
        status = self.service.provider_status()
        self.assertTrue(status["available"])
        self.assertEqual(status["intent_backend"], "offline_rules")

    def test_invalid_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            self.service.interpret("", context())
        with self.assertRaises(ValueError):
            self.service.answer_question("  ", context())
        with self.assertRaises(ValueError):
            self.service.interpret("两瓶水", {"now_ms": 1})


class ModelFallback(unittest.TestCase):
    def _service_with(self, provider):
        service = LanguageService(base_config())
        service._provider = provider
        service._use_model = True
        return service

    def test_invalid_model_output_keeps_offline_result(self):
        service = self._service_with(FakeBrokenProvider())
        try:
            intent = service.interpret("面包来两个", context())
            self.assertTrue(intent["needs_clarification"])
            self.assertEqual(intent["changes"], [])
            self.assertIn("MODEL_BAD_JSON", service.last_model_error)
        finally:
            service.close()

    def test_valid_model_output_used_and_validated(self):
        payload = json.dumps({
            "changes": [{
                "operation": "set_quantity",
                "reference": {"kind": "item", "item_id": "souvenir", "rank": None,
                              "perspective": "visitor", "raw_text": "面包来两个"},
                "quantity": 2,
            }],
            "needs_clarification": False,
            "clarification_text": None,
        }, ensure_ascii=False)
        service = self._service_with(FakeGoodProvider(payload))
        try:
            intent = service.interpret("面包来两个", context())
            self.assertFalse(intent["needs_clarification"])
            self.assertEqual(intent["changes"][0]["reference"]["item_id"], "souvenir")
            validate_intent(intent)
        finally:
            service.close()

    def test_model_cannot_invent_bad_reference(self):
        payload = json.dumps({
            "changes": [{
                "operation": "set_quantity",
                "reference": {"kind": "item", "item_id": "mystery", "rank": None,
                              "perspective": "visitor", "raw_text": "x"},
                "quantity": 2,
            }],
            "needs_clarification": False,
        }, ensure_ascii=False)
        service = self._service_with(FakeGoodProvider(payload))
        try:
            intent = service.interpret("面包来两个", context())
            # 非法引用被拒绝，保留离线澄清结果。
            self.assertTrue(intent["needs_clarification"])
            self.assertEqual(intent["changes"], [])
        finally:
            service.close()

    def test_provider_unavailable_marks_error_not_crash(self):
        class Unavailable(FakeBrokenProvider):
            def complete(self, prompt, system="", timeout_s=None):
                raise ProviderUnavailable("PROVIDER_CREDENTIAL_MISSING: env 未设置")

        service = self._service_with(Unavailable())
        try:
            intent = service.interpret("面包来两个", context())
            self.assertTrue(intent["needs_clarification"])
            self.assertIn("PROVIDER_CREDENTIAL_MISSING", service.last_model_error)
        finally:
            service.close()


if __name__ == "__main__":
    unittest.main()
