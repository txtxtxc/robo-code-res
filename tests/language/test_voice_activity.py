"""Deterministic VAD segmentation tests: no live microphone access."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from zhike.language.voice_activity import SpeechSegmenter, listen_for_speech
from zhike.language.auto_recording_app import restore_device, UiEvents


class SegmentationTest(unittest.TestCase):
    def test_silence_alone_never_creates_file_candidate(self):
        segmenter = SpeechSegmenter()
        for _ in range(3000):
            self.assertIsNone(segmenter.feed(b"silence", False))
        self.assertFalse(segmenter.active)
        self.assertLessEqual(len(segmenter.pending), 20)
        self.assertIsNone(segmenter.flush("user_stop"))

    def test_ends_only_after_more_than_two_seconds_and_keeps_preroll(self):
        segmenter = SpeechSegmenter()
        for _ in range(30):
            segmenter.feed(b"background", False)
        for _ in range(3):
            segmenter.feed(b"voice", True)
        self.assertTrue(segmenter.active)
        for _ in range(66):  # 1.98 seconds
            self.assertIsNone(segmenter.feed(b"silence", False))
        result = segmenter.feed(b"silence", False)  # 2.01 seconds
        self.assertEqual(result["stop_reason"], "silence_timeout")
        self.assertEqual(result["first_voice_index"], 30)
        self.assertEqual(result["last_voice_index"], 32)
        self.assertLess(result["frames"][0][0], 30)
        self.assertFalse(segmenter.active)

    def test_exact_threshold_does_not_end(self):
        segmenter = SpeechSegmenter(silence_ms=4980)
        for _ in range(3):
            segmenter.feed(None, True)
        for _ in range(166):
            self.assertIsNone(segmenter.feed(None, False))
        self.assertIsNotNone(segmenter.feed(None, False))

    def test_resuming_speech_resets_timer_and_next_utterance_is_independent(self):
        segmenter = SpeechSegmenter()
        for _ in range(3):
            segmenter.feed(None, True)
        for _ in range(50):
            self.assertIsNone(segmenter.feed(None, False))
        for _ in range(3):
            segmenter.feed(None, True)
        for _ in range(66):
            self.assertIsNone(segmenter.feed(None, False))
        first = segmenter.feed(None, False)
        for _ in range(3):
            segmenter.feed(None, True)
        second = segmenter.flush("user_stop")
        self.assertGreater(second["first_voice_index"], first["last_voice_index"])
        self.assertEqual(second["stop_reason"], "user_stop")

    def test_isolated_click_does_not_start(self):
        segmenter = SpeechSegmenter()
        for _ in range(10):
            segmenter.feed(None, True)
            for _ in range(10):
                segmenter.feed(None, False)
        self.assertFalse(segmenter.active)

    def test_continuous_voice_hits_duration_limit(self):
        segmenter = SpeechSegmenter()
        results = [segmenter.feed(None, True) for _ in range(2000)]
        completed = [result for result in results if result]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["stop_reason"], "duration_limit")
        self.assertEqual(len(completed[0]["frames"]), 2000)


class DeviceSelectionTest(unittest.TestCase):
    def test_telemetry_coalesced_without_losing_completion(self):
        import queue
        events = UiEvents()
        for value in range(10000):
            events.put(("status", value))
        events.put(("saved", "recording"))
        events.put(("error", "device disconnected"))
        self.assertEqual(events.get_nowait(), ("saved", "recording"))
        self.assertEqual(events.get_nowait(), ("error", "device disconnected"))
        self.assertEqual(events.get_nowait(), ("status", 9999))
        with self.assertRaises(queue.Empty):
            events.get_nowait()

    def test_restore_uses_name_and_hostapi_not_old_index(self):
        devices = [{"name": "Mic", "hostapi": "WASAPI", "index": 19, "is_default": False},
                   {"name": "Other", "hostapi": "MME", "index": 1, "is_default": True}]
        self.assertEqual(restore_device(devices, {"device_name": "Mic", "hostapi": "WASAPI", "index": 1}), 0)
        self.assertEqual(restore_device(devices, {"device_name": "Gone", "hostapi": "MME"}), -1)
        self.assertEqual(restore_device(devices, {}), 1)


class CapturePipelineTest(unittest.TestCase):
    def test_real_vad_silence_and_mock_capture_closes_and_saves(self):
        try:
            import numpy as np
            import scipy.signal
            import webrtcvad
        except ImportError:
            self.skipTest("optional audio dependencies unavailable")
        self.assertFalse(webrtcvad.Vad(2).is_speech(b"\x00\x00" * 480, 16000))
        stop = threading.Event()
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        calls = [0]
        def read(size):
            calls[0] += 1
            if calls[0] == 180:
                stop.set()
            amplitude = .05 if calls[0] <= 3 else 0
            return np.full((size, 1), amplitude, dtype=np.float32), False
        stream.read.side_effect = read
        sd = Mock()
        sd.query_devices.return_value = {"name": "test", "hostapi": 0, "max_input_channels": 1, "default_samplerate": 44100}
        sd.query_hostapis.return_value = {"name": "mock"}
        sd.InputStream.return_value = stream
        sd.PortAudioError = RuntimeError
        detector = Mock()
        detector.is_speech.side_effect = [True] * 3 + [False] * 177
        events = []
        with tempfile.TemporaryDirectory() as folder, patch("webrtcvad.Vad", return_value=detector), patch(
            "zhike.language.voice_activity._dependencies", return_value=(np, sd, scipy.signal.resample_poly)
        ):
            listen_for_speech(device=0, stop_event=stop, output_dir=Path(folder),
                              emit=lambda kind, value: events.append((kind, value)))
            saved = [value for kind, value in events if kind == "saved"]
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["stop_reason"], "silence_timeout")
            self.assertEqual(saved[0]["source_sample_rate"], 44100)
            self.assertEqual(saved[0]["capture_ended_at_ms"] - saved[0]["last_voice_ended_at_ms"], 2010)
            self.assertTrue(Path(saved[0]["audio_path"]).is_file())
            for call in detector.is_speech.call_args_list:
                self.assertEqual(len(call.args[0]), 960)
        stream.__exit__.assert_called_once()


if __name__ == "__main__":
    unittest.main()
