"""Mock ASR provider + real understanding: boundary and evidence checks."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from visual_language_agent.presentation import format_understanding
from visual_language_agent.speech_pipeline import transcribe_and_understand, understand_transcription


class SpeechPipelineTest(unittest.TestCase):
    def metadata(self, **extra):
        return {"session_id": "s1", "turn_id": "t1", "stop_reason": "silence_timeout",
                "overflow_count": 0, "capture_started_at_ms": 1000, "capture_ended_at_ms": 4000, **extra}

    def transcript(self, text="拿一瓶水", **extra):
        return {"text": text, "asr_status": "final", "mode": "test_mock",
                "provider": "test_mock", "session_id": "s1", "turn_id": "t1", **extra}

    def make_take(self, folder, **extra):
        path = Path(folder) / "audio.wav"
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\0\0" * 16000)
        (path.parent / "metadata.json").write_text(json.dumps(self.metadata(**extra)), encoding="utf-8")
        return {"take_id": "take_1", "audio_path": str(path)}

    def test_real_agent_interprets_final_asr_with_original_context(self):
        transcript = self.transcript("不要两瓶水，改成一瓶水")
        original = deepcopy(transcript)
        report = understand_transcription(transcript, self.metadata())
        self.assertEqual(report["result"]["state"], "ready")
        self.assertEqual(report["result"]["tasks"][0]["quantity"], 1)
        self.assertEqual(report["result"]["turn_id"], "t1")
        self.assertEqual(report["result"]["raw_text"], original["text"])
        self.assertEqual(transcript, original)

    def test_nonfinal_or_mixed_context_not_accepted(self):
        with self.assertRaisesRegex(ValueError, "ASR_NOT_FINAL"):
            understand_transcription(self.transcript(asr_status="pending"), self.metadata())
        with self.assertRaisesRegex(ValueError, "CONTEXT_MISMATCH"):
            understand_transcription(self.transcript(turn_id="old"), self.metadata())

    def test_partial_or_overflow_does_not_reach_agent(self):
        for reason, overflow in [("user_stop", 0), ("duration_limit", 0), ("output_interrupted", 0),
                                 ("capture_error", 1), ("silence_timeout", 1)]:
            with self.subTest(reason=reason, overflow=overflow), patch(
                    'visual_language_agent.speech_pipeline.UnderstandingAgent') as factory:
                report = understand_transcription(self.transcript(), self.metadata(stop_reason=reason, overflow_count=overflow))
                self.assertEqual(report["status"], "skipped")
                factory.assert_not_called()

    def test_emits_transcript_then_agent_and_saves_separate_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            take = self.make_take(folder)
            provider = Mock()
            provider.transcribe.return_value = self.transcript()
            events = []
            result = transcribe_and_understand(provider, take, automatic=True,
                                              emit=lambda *event: events.append(event))
            self.assertEqual([e[0] for e in events], ["asr_done", "understanding_done"])
            self.assertEqual([e[1][0] for e in events], [take["take_id"]] * 2)
            self.assertEqual(result["text"], "拿一瓶水")
            saved_asr = json.loads((Path(folder) / "transcript.json").read_text(encoding="utf-8"))
            saved_agent = json.loads((Path(folder) / "understanding.json").read_text(encoding="utf-8"))
            self.assertFalse(saved_asr["agent_submitted"])
            self.assertEqual(saved_agent["result"]["tasks"][0]["item_id"], "water")
            self.assertEqual(saved_agent["asr_mode"], "test_mock")
            self.assertFalse(saved_agent["result"]["physbrain_called"])

    def test_asr_failure_does_not_create_agent_result(self):
        with tempfile.TemporaryDirectory() as folder:
            take = self.make_take(folder)
            provider = Mock()
            provider.transcribe.side_effect = RuntimeError("ASR unavailable")
            events = []
            with self.assertRaisesRegex(RuntimeError, "ASR unavailable"):
                transcribe_and_understand(provider, take, emit=lambda *event: events.append(event))
            self.assertEqual(events, [])
            self.assertFalse((Path(folder) / "understanding.json").exists())

    def test_understanding_error_preserves_transcription_success(self):
        with tempfile.TemporaryDirectory() as folder:
            take = self.make_take(folder)
            provider = Mock()
            provider.transcribe.return_value = self.transcript(turn_id="wrong")
            events = []
            transcribe_and_understand(provider, take, automatic=True, emit=lambda *event: events.append(event))
            self.assertEqual([e[0] for e in events], ["asr_done", "understanding_error"])
            self.assertTrue((Path(folder) / "transcript.json").exists())
            self.assertFalse((Path(folder) / "understanding.json").exists())

    def test_visual_request_waits_without_fixture_or_camera(self):
        report = understand_transcription(self.transcript("我要这个"), self.metadata())
        self.assertEqual(report["result"]["state"], "waiting_vision")
        self.assertEqual(report["result"]["tasks"], [])
        self.assertIn("尚未接入视觉", format_understanding(report["result"]))

    def test_cancel_and_remove_display(self):
        cancel = understand_transcription(self.transcript("取消"), self.metadata())
        self.assertIn("本轮已取消", format_understanding(cancel["result"]))
        remove = understand_transcription(self.transcript("水不要了"), self.metadata())
        message = format_understanding(remove["result"])
        self.assertIn("移除", message)
        self.assertNotIn("None", message)

    def test_each_take_is_an_independent_proposal(self):
        first = understand_transcription(self.transcript("拿两瓶水"), self.metadata())
        second = understand_transcription(self.transcript("拿一瓶雪碧", turn_id="t2"), self.metadata(turn_id="t2"))
        self.assertEqual(first["result"]["tasks"][0]["quantity"], 2)
        self.assertEqual(second["result"]["tasks"][0]["item_id"], "sprite")
        self.assertEqual(len(second["result"]["tasks"]), 1)

    def test_unpunctuated_asr_correction_keeps_raw_words(self):
        text = "不要两瓶水改成一瓶水"
        report = understand_transcription(self.transcript(text), self.metadata())
        self.assertEqual(report["result"]["state"], "ready")
        self.assertEqual(report["result"]["tasks"][0]["quantity"], 1)
        self.assertEqual(report["result"]["raw_text"], text)


if __name__ == '__main__':
    unittest.main()
