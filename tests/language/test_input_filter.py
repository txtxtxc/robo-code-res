import math
import unittest

from zhike.language.input_filter import AdaptiveNoiseGate, InputSuppressionGate
from zhike.language.voice_activity import SpeechSegmenter


class NoiseTest(unittest.TestCase):
    def test_background_and_positive_do_not_contaminate_floor(self):
        gate = AdaptiveNoiseGate()
        for _ in range(100):
            self.assertFalse(gate.accept(False, -45, False))
        self.assertFalse(gate.accept(True, -42, False))
        self.assertTrue(gate.accept(True, -35, False))
        self.assertTrue(gate.accept(True, -41, True))
        self.assertEqual(gate.snapshot()["noise_floor_dbfs"], -45)

    def test_invalid_values_and_quiet_background(self):
        gate = AdaptiveNoiseGate()
        for level in [float("nan"), float("inf"), "invalid"]:
            self.assertFalse(gate.accept(True, level, False))
        for _ in range(10):
            gate.accept(False, -120, False)
        self.assertEqual(gate.snapshot()["threshold_dbfs"], -65)
        self.assertTrue(gate.accept(True, -60, False))

    def test_loud_background_threshold_capped(self):
        gate = AdaptiveNoiseGate()
        for _ in range(10):
            gate.accept(False, -25, False)
        self.assertEqual(gate.snapshot()["threshold_dbfs"], -30)

    def test_isolated_positive_does_not_extend_existing_turn(self):
        segmenter = SpeechSegmenter()
        for _ in range(3):
            segmenter.feed(None, True)
        last = segmenter.last_voice
        for _ in range(65):
            self.assertIsNone(segmenter.feed(None, False))
        self.assertIsNone(segmenter.feed(None, True))
        self.assertEqual(segmenter.last_voice, last)
        self.assertEqual(segmenter.feed(None, False)["stop_reason"], "silence_timeout")


class PlaybackTest(unittest.TestCase):
    def test_capture_discards_playback_audio_and_preserves_interrupted_turn(self):
        import tempfile
        import threading
        import wave
        from pathlib import Path
        from unittest.mock import Mock, patch
        import numpy as np
        import scipy.signal
        from zhike.language.voice_activity import listen_for_speech
        stop = threading.Event()
        count = [0]
        def read(size):
            count[0] += 1
            if count[0] == 100:
                stop.set()
            level = .9 if 4 <= count[0] <= 13 else .05 if count[0] <= 3 or 14 <= count[0] <= 16 else 0
            return np.full((size, 1), level, dtype=np.float32), False
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.read.side_effect = read
        sd = Mock()
        sd.query_devices.return_value = {"name": "test", "hostapi": 0, "max_input_channels": 1, "default_samplerate": 16000}
        sd.query_hostapis.return_value = {"name": "mock"}
        sd.InputStream.return_value = stream
        sd.PortAudioError = RuntimeError
        detector = Mock()
        detector.is_speech.side_effect = lambda *args: count[0] <= 3 or 14 <= count[0] <= 16
        gate = Mock()
        gate.is_suppressed.side_effect = lambda: 4 <= count[0] <= 13
        saved = []
        with tempfile.TemporaryDirectory() as folder, patch("webrtcvad.Vad", return_value=detector), patch(
            "zhike.language.voice_activity._dependencies", return_value=(np, sd, scipy.signal.resample_poly)
        ):
            listen_for_speech(device=0, stop_event=stop, input_gate=gate, output_dir=Path(folder),
                              emit=lambda kind, value: saved.append(value) if kind == "saved" else None)
            self.assertEqual([s["stop_reason"] for s in saved], ["output_interrupted", "silence_timeout"])
            self.assertFalse(saved[0]["completed_by_silence"])
            for take in saved:
                with wave.open(take["audio_path"], "rb") as audio:
                    samples = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
                self.assertLess(np.max(np.abs(samples)), 4000)  # excludes playback amplitude .9
        stream.__exit__.assert_called_once()

    def test_overlap_unknown_end_and_cooldown(self):
        now = [0.0]
        gate = InputSuppressionGate(clock=lambda: now[0])
        self.assertFalse(gate.is_suppressed())
        gate.begin("a")
        gate.begin("a")
        gate.begin("b")
        gate.end("unknown")
        gate.end("a")
        self.assertTrue(gate.is_suppressed())
        gate.end("b")
        now[0] = .299
        self.assertTrue(gate.is_suppressed())
        now[0] = .3
        self.assertFalse(gate.is_suppressed())
        gate.end("unknown")
        self.assertFalse(gate.is_suppressed())

    def test_new_playback_during_cooldown(self):
        now = [0.0]
        gate = InputSuppressionGate(clock=lambda: now[0])
        gate.begin("a")
        gate.end("a")
        now[0] = .1
        gate.begin("b")
        now[0] = 10
        self.assertTrue(gate.is_suppressed())
        gate.end("b")
        now[0] = 10.3
        self.assertFalse(gate.is_suppressed())


if __name__ == "__main__":
    unittest.main()
