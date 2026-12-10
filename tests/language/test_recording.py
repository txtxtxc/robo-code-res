"""Synthetic signal tests; these never activate a microphone."""
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

try:
    import numpy as np
    import scipy.signal
    import sounddevice
    AUDIO_DEPS = True
except (ImportError, OSError):
    AUDIO_DEPS = False

from zhike.language.recording import record_microphone, save_take, write_pcm16


@unittest.skipUnless(AUDIO_DEPS, "optional recording dependencies not installed")
class AudioFileTest(unittest.TestCase):
    def test_capture_stop_channel_selection_and_stream_cleanup(self):
        stop = threading.Event()
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        stream.read.return_value = (np.column_stack([np.zeros(2400), np.ones(2400) * 0.25]), True)
        sd = Mock()
        sd.query_devices.return_value = {"max_input_channels": 2, "default_samplerate": 48000,
                                        "name": "synthetic device", "hostapi": 0}
        sd.query_hostapis.return_value = {"name": "test"}
        sd.InputStream.return_value = stream
        sd.PortAudioError = RuntimeError
        with tempfile.TemporaryDirectory() as directory, patch(
            "zhike.language.recording._dependencies", return_value=(np, sd, scipy.signal.resample_poly)
        ):
            result = record_microphone(device=0, channel=2, duration_s=10, output_dir=Path(directory),
                session_id="s_test", turn_id="t_test", stop_event=stop,
                progress=lambda elapsed, peak: stop.set(), clock_ms=Mock(side_effect=[1000, 1050]))
            self.assertEqual(stream.read.call_count, 1)
            stream.__exit__.assert_called_once()
            self.assertAlmostEqual(result["duration_s"], 0.05)
            self.assertAlmostEqual(result["peak"], 0.25)
            self.assertEqual(result["stop_reason"], "user_stop")
            self.assertEqual(result["overflow_count"], 1)
            self.assertEqual(result["turn_id"], "t_test")
            self.assertEqual(result["capture_ended_at_ms"], 1050)

    def test_resampling_preserves_duration_pitch_and_metadata(self):
        rate = 48000
        t = np.arange(rate) / rate
        signal = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        with tempfile.TemporaryDirectory() as directory:
            result = save_take(signal, rate, Path(directory), {
                "source": "synthetic_test", "session_id": "s1", "turn_id": "t1",
                "capture_started_at_ms": 1000, "capture_ended_at_ms": 2000,
            })
            with wave.open(result["audio_path"], "rb") as audio:
                self.assertEqual((audio.getframerate(), audio.getnchannels(), audio.getsampwidth()), (16000, 1, 2))
                self.assertEqual(audio.getnframes(), 16000)
                values = np.frombuffer(audio.readframes(16000), dtype="<i2")
            # A mislabeled 48 kHz file would fail duration and frequency checks.
            frequency = np.argmax(np.abs(np.fft.rfft(values)))
            self.assertAlmostEqual(frequency, 440, delta=1)
            with wave.open(result["original_path"], "rb") as audio:
                self.assertEqual(audio.getframerate(), 48000)
                self.assertEqual(audio.getnframes(), 48000)
            metadata = json.loads(Path(result["metadata_path"]).read_text(encoding="utf-8"))
            self.assertEqual(metadata["session_id"], "s1")
            self.assertFalse(metadata["asr_performed"])
            self.assertEqual(metadata["capture_started_at_ms"], 1000)

    def test_44100_duration_and_repeated_take_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            first = save_take(np.zeros(44100), 44100, Path(directory), {})
            second = save_take(np.zeros(44100), 44100, Path(directory), {})
            self.assertNotEqual(first["audio_path"], second["audio_path"])
            with wave.open(first["audio_path"], "rb") as audio:
                self.assertEqual(audio.getnframes(), 16000)
            self.assertTrue(first["warnings"])

    def test_pcm_clips_without_sign_wrap(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.wav"
            write_pcm16(path, np.array([-2, -1, 0, 1, 2]), 16000)
            with wave.open(str(path), "rb") as audio:
                actual = np.frombuffer(audio.readframes(5), dtype="<i2")
            self.assertEqual(actual.tolist(), [-32768, -32768, 0, 32767, 32767])

    def test_rejects_empty_nonfinite_and_wrong_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            for signal in [[], [float("nan")], [float("inf")], [[1, 2]]]:
                with self.subTest(signal=signal), self.assertRaises(ValueError):
                    save_take(signal, 16000, Path(directory), {})

    def test_clipping_and_overflow_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            result = save_take(np.ones(16000), 16000, Path(directory), {"overflow_count": 1})
            self.assertEqual(result["clipping_fraction"], 1)
            self.assertEqual(len(result["warnings"]), 2)


class CaptureValidationTest(unittest.TestCase):
    def test_invalid_duration_rejected_before_device_access(self):
        for duration in [-1, 0, float("nan"), float("inf"), 31]:
            with self.subTest(duration=duration), self.assertRaises(ValueError):
                record_microphone(duration_s=duration)

    def test_invalid_channel_rejected_before_device_access(self):
        for channel in [0, -1, True, 1.5]:
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                record_microphone(channel=channel)


if __name__ == "__main__":
    unittest.main()
