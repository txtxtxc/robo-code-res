# -*- coding: utf-8 -*-
"""语音链路测试：回放转写、空转写、迟到结果、录音后端、TTS 失败回退与播报完成时间。

本文件不使用真实 ASR/TTS 服务；HTTP 失败路径指向本机不可达端口。所有离线
转写结果均为 replay_simulated（模拟转写），不代表识别能力。
"""

import json
import os
import sys
import tempfile
import unittest

from zhike.language.speech import SpeechHub
from zhike.language.speech_providers import (
    AsrError,
    HttpAsrTranscriber,
    ReplayTranscriber,
    create_synthesizer,
    create_transcriber,
)

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_EX = os.path.join(_PROJECT_ROOT, "zhike", "language", "examples")
_AUDIO = os.path.join(_EX, "audio")


def cases_config():
    return {"audio_cases_path": os.path.join(_EX, "audio_cases.jsonl"), "audio_dir": _AUDIO}


class ReplayTranscriberTest(unittest.TestCase):
    def setUp(self):
        self.provider = ReplayTranscriber(os.path.join(_EX, "audio_cases.jsonl"), _AUDIO)

    def test_annotated_transcript(self):
        result = self.provider.transcribe(os.path.join(_AUDIO, "sample_water_two.wav"))
        self.assertEqual(result["text"], "我要两瓶水")
        self.assertEqual(result["mode"], "replay_simulated")

    def test_unknown_audio_rejected(self):
        with self.assertRaises(AsrError):
            self.provider.transcribe(os.path.join(_AUDIO, "nope.wav"))

    def test_two_vs_one_confusion_cases_exist(self):
        two = self.provider.transcribe(os.path.join(_AUDIO, "sample_water_two.wav"))["text"]
        one = self.provider.transcribe(os.path.join(_AUDIO, "sample_water_one.wav"))["text"]
        self.assertIn("两瓶", two)
        self.assertIn("一瓶", one)


class HubTranscriptionTest(unittest.TestCase):
    def setUp(self):
        self.hub = SpeechHub({"speech_mode": "text", "speech": cases_config()})

    def tearDown(self):
        self.hub.close()

    def _audio(self, name):
        return os.path.join(_AUDIO, name)

    def test_empty_transcript_raises(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.hub.transcribe(self._audio("sample_empty.wav"))
        self.assertIn("ASR_EMPTY_TRANSCRIPT", str(ctx.exception))

    def test_stale_turn_result_discarded(self):
        self.hub.begin_turn("s1", "t1", 1000)
        self.hub.begin_turn("s1", "t2", 2000)  # 新一轮已开始
        late = self.hub.transcribe_for_turn(self._audio("sample_water_two.wav"), "s1", "t1")
        self.assertFalse(late["accepted"])
        self.assertIn("STALE_TURN_DISCARDED", late["reason"])

    def test_active_turn_accepted(self):
        self.hub.begin_turn("s1", "t2", 2000)
        result = self.hub.transcribe_for_turn(self._audio("sample_remove.wav"), "s1", "t2")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["text"], "水不要了")

    def test_http_asr_unconfigured_raises(self):
        provider = HttpAsrTranscriber({"url": "http://127.0.0.1:9/asr", "api_key_env": "ZHIKE_TEST_MISSING_KEY"})
        status = provider.status()
        self.assertFalse(status["available"])
        with self.assertRaises(AsrError):
            provider.transcribe(self._audio("sample_water_two.wav"))

    def test_http_asr_network_failure(self):
        os.environ["ZHIKE_TEST_KEY"] = "dummy"
        try:
            provider = HttpAsrTranscriber(
                {"url": "http://127.0.0.1:9/asr", "api_key_env": "ZHIKE_TEST_KEY", "timeout_s": 2}
            )
            with self.assertRaises(AsrError) as ctx:
                provider.transcribe(self._audio("sample_water_two.wav"))
            self.assertIn("ASR_", str(ctx.exception))
        finally:
            del os.environ["ZHIKE_TEST_KEY"]

    def test_http_asr_bad_format_rejected(self):
        os.environ["ZHIKE_TEST_KEY2"] = "dummy"
        try:
            provider = HttpAsrTranscriber({"url": "http://127.0.0.1:9/asr", "api_key_env": "ZHIKE_TEST_KEY2"})
            with tempfile.NamedTemporaryFile(suffix=".mp3") as tmp:
                with self.assertRaises(AsrError) as ctx:
                    provider.transcribe(tmp.name)
            self.assertIn("ASR_BAD_FORMAT", str(ctx.exception))
        finally:
            del os.environ["ZHIKE_TEST_KEY2"]


class RecordingTest(unittest.TestCase):
    def test_unconfigured_backend_raises(self):
        hub = SpeechHub({"speech_mode": "text", "speech": cases_config()})
        try:
            with self.assertRaises(RuntimeError) as ctx:
                hub.record_push_to_talk()
            self.assertIn("RECORD_BACKEND_NOT_CONFIGURED", str(ctx.exception))
        finally:
            hub.close()

    def test_command_backend_produces_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.join(tmp, "recording {literal braces}")
            os.mkdir(tmp)
            helper = os.path.join(tmp, "fake_recorder.py")
            with open(helper, "w", encoding="utf-8") as handle:
                handle.write(
                    "import sys, wave\n"
                    "out = sys.argv[1]\n"
                    "w = wave.open(out, 'wb')\n"
                    "w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)\n"
                    "w.writeframes(b'\\x00\\x00' * 16000)\n"
                    "w.close()\n"
                )
            template = f'"{sys.executable}" "{helper}" "{{output}}"'
            hub = SpeechHub(
                {
                    "speech_mode": "text",
                    "speech": cases_config(),
                    "runtime_dir": tmp,
                    "record": {"backend": "command", "command": template, "duration_s": 2, "format": "wav"},
                }
            )
            try:
                path = hub.record_push_to_talk()
                self.assertTrue(os.path.isfile(path))
                self.assertGreater(os.path.getsize(path), 0)
            finally:
                hub.close()


class _OkSynth:
    name = "fake_tts"
    mode = "tts"

    def synthesize(self, text, dest):
        with open(dest, "wb") as handle:
            handle.write(b"RIFFfakeaudio")
        return {"audio_path": dest, "bytes": 13, "provider": self.name}


class _FailSynth:
    name = "fake_tts"
    mode = "tts"

    def synthesize(self, text, dest):
        from zhike.language.speech_providers import TtsError

        raise TtsError("TTS_NETWORK: 注入故障")


class PresentationLifecycleTest(unittest.TestCase):
    def _tts_hub(self, tmp, synth):
        hub = SpeechHub(
            {
                "speech_mode": "tts",
                "text_display_ms": 50,
                "runtime_dir": tmp,
                "speech": dict(cases_config(), tts="http_tts", tts_options={"url": "http://127.0.0.1:9/tts", "api_key_env": "X", "timeout_s": 1}),
            }
        )
        hub._synthesizer = synth
        return hub

    def test_tts_success_completes_in_tts_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = self._tts_hub(tmp, _OkSynth())
            try:
                pid = hub.present({"text": "两瓶水已备好"}, 1000)
                import time as _t

                deadline = _t.monotonic() + 2
                while _t.monotonic() < deadline:
                    status = hub.poll_presentation(pid, 2000)
                    if status["state"] == "completed":
                        break
                    _t.sleep(0.02)
                self.assertEqual(status["state"], "completed")
                self.assertEqual(status["mode"], "tts")
                self.assertIsNone(status["error_code"])
                self.assertEqual(status["finished_at_ms"], 2000)
            finally:
                hub.close()

    def test_tts_failure_falls_back_to_text_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = self._tts_hub(tmp, _FailSynth())
            try:
                pid = hub.present({"text": "两瓶水已备好"}, 1000)
                import time as _t

                deadline = _t.monotonic() + 2
                while _t.monotonic() < deadline:
                    status = hub.poll_presentation(pid, 1500)
                    if status["state"] == "completed":
                        break
                    _t.sleep(0.02)
                self.assertEqual(status["state"], "completed")
                self.assertEqual(status["mode"], "text")
                self.assertEqual(status["error_code"], "TTS_NETWORK")
            finally:
                hub.close()

    def test_speech_mode_tts_requires_config(self):
        with self.assertRaises(ValueError):
            SpeechHub({"speech_mode": "tts", "speech": cases_config()})


class FactoryTest(unittest.TestCase):
    def test_unknown_types(self):
        with self.assertRaises(ValueError):
            create_transcriber({"asr": "weird"})
        with self.assertRaises(ValueError):
            create_synthesizer({"tts": "weird"})
        self.assertIsNone(create_synthesizer({"tts": "none"}))

    def test_replay_requires_cases(self):
        with self.assertRaises(AsrError):
            create_transcriber({"asr": "replay"})


if __name__ == "__main__":
    unittest.main()
