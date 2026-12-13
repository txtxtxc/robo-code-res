"""Turn races and incomplete captures; no model, mic, camera or robot calls."""
import threading
import unittest
from unittest.mock import Mock, patch

from voice_console import voice_server as server
from voice_console.audio_capture import SoundDeviceCapture, open_capture


class Agent:
    calls = []
    def start_turn(self, text, **context):
        self.calls.append(text)
        return dict(context, state="ready", tasks=[], execution_authorized=False)


class VoiceHandoffTests(unittest.TestCase):
    def setUp(self):
        Agent.calls = []
        def prepare(engine):
            engine._agent_cls = Agent
            engine._transcriber_cls = object
            engine._formatter = lambda value: value.get("state", "")
        with patch.object(server, "CAMERA_ENABLED", False), \
             patch.object(server.VoiceEngine, "_prepare_engine", prepare), \
             patch.object(server.VoiceEngine, "_prewarm_async"):
            self.engine = server.VoiceEngine()
        self.addCleanup(self.engine.shutdown)

    def take(self, reason="silence_timeout", overflow=0):
        turn, revision = self.engine._next_turn()
        self.engine._pending += 1
        return {"_input_revision": revision, "audio_path": "missing/test/audio.wav",
                "source": "microphone", "preview": reason != "silence_timeout",
                "metadata": {"session_id": "session-a", "turn_id": turn,
                             "stop_reason": reason, "overflow_count": overflow,
                             "completed_by_silence": reason == "silence_timeout"}}

    def test_late_asr_cannot_replace_new_manual_turn(self):
        entered, release = threading.Event(), threading.Event()
        def transcribe(*args):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test synchronization timeout")
            return {"text": "旧指令"}
        self.engine.transcriber = Mock(transcribe=transcribe)
        take = self.take()
        worker = threading.Thread(target=self.engine._process_take, args=(take,))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.engine.inject("新指令")
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.engine.latest["transcript"]["text"], "新指令")
        self.assertEqual(Agent.calls, ["新指令"])

    def test_truncated_and_overflow_captures_never_become_ready(self):
        self.engine.transcriber = Mock()
        self.engine.transcriber.transcribe.return_value = {"text": "我要一个"}
        for reason, overflow in (("duration_limit", 0), ("user_stop", 0),
                                 ("capture_error", 0), ("silence_timeout", 1)):
            with self.subTest(reason=reason, overflow=overflow):
                self.engine._process_take(self.take(reason, overflow))
                result = self.engine.latest["understanding"]
                self.assertEqual(result["state"], "clarifying")
                self.assertEqual(result["tasks"], [])
                self.assertFalse(result["execution_authorized"])
        self.assertEqual(Agent.calls, [])

    def test_complete_capture_is_interpreted(self):
        self.engine.transcriber = Mock()
        self.engine.transcriber.transcribe.return_value = {"text": "我要红杯"}
        self.engine._process_take(self.take())
        self.assertEqual(self.engine.latest["understanding"]["state"], "ready")
        self.assertEqual(Agent.calls, ["我要红杯"])

    def test_stale_queued_take_does_not_even_call_asr(self):
        take = self.take()
        self.engine.inject("新指令")
        self.engine.transcriber = Mock()
        self.engine._process_take(take)
        self.engine.transcriber.transcribe.assert_not_called()

    def test_vision_requires_explicit_request_and_frame_without_capturing(self):
        self.engine._vision_agent = Mock()
        self.engine._vision_pending = {"request_id": "req-a", "session_id": "s-a",
            "turn_id": "t-a", "order_version": 0, "_input_revision": self.engine._input_revision}
        self.engine.camera = Mock()
        payloads = [
            {"result": {}, "frame_id": "frame-a"},
            {"result": {}, "request_id": "req-a"},
            {"result": {}, "request_id": "req-old", "frame_id": "frame-a"},
            {"result": {}, "request_id": "req-a", "frame_id": "frame-a", "session_id": "old"},
        ]
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(server.VoiceError):
                self.engine.provide_vision(payload)
        self.engine.camera.capture.assert_not_called()
        self.engine._vision_agent.provide_vision.assert_not_called()
        self.engine._vision_pending = None

    def test_stop_interrupts_capture_read(self):
        proc = Mock()
        proc.poll.return_value = None
        self.engine._capture_proc = proc
        self.engine.status = "listening"
        self.engine.stop()
        proc.terminate.assert_called_once()
        self.assertTrue(self.engine._stop_event.is_set())


class AudioCaptureTests(unittest.TestCase):
    def test_sounddevice_format_overflow_and_stop(self):
        stream = Mock()
        stream.read.return_value = (b"\x00\x00" * 480, False)
        factory = Mock(return_value=stream)
        capture = SoundDeviceCapture(device="3", sample_rate=16000, frame_samples=480,
                                     stream_factory=factory)
        self.assertEqual(capture.read(960), b"\x00\x00" * 480)
        stream.read.assert_called_with(480)
        self.assertEqual(factory.call_args.kwargs["device"], 3)
        stream.read.return_value = (b"", True)
        with self.assertRaisesRegex(RuntimeError, "AUDIO_OVERFLOW"):
            capture.read(960)
        capture.terminate()
        capture.terminate()
        stream.abort.assert_called_once()
        stream.close.assert_called_once()

    def test_windows_auto_uses_sounddevice_not_arecord(self):
        with patch("voice_console.audio_capture.sys.platform", "win32"), \
             patch.dict("os.environ", {"ATLAS_AUDIO_BACKEND": "auto"}), \
             patch("voice_console.audio_capture.SoundDeviceCapture") as capture, \
             patch("voice_console.audio_capture.subprocess.Popen") as popen:
            open_capture(device="default", sample_rate=16000, frame_samples=480)
            capture.assert_called_once()
            popen.assert_not_called()
