"""Local ASR boundaries without downloading a model or capturing a microphone."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave
import sys
import types

from zhike.language.asr import FunAsrTranscriber, _model_worker, transcribe_take, validate_audio
from zhike.language.speech_providers import AsrError, create_transcriber


def audio_file(directory, *, rate=16000, seconds=1):
    path = Path(directory) / "audio.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return path


class AsrBoundaryTest(unittest.TestCase):
    def test_release_frees_process_and_keeps_adapter_reusable(self):
        provider = FunAsrTranscriber()
        process = Mock()
        provider._process = process
        provider._connection = Mock()
        provider.release()
        process.terminate.assert_called_once()
        self.assertIsNone(provider._process)
        self.assertFalse(provider._closed)
        self.assertFalse(provider._cancel.is_set())

    def test_official_runtime_result_and_trimmed_inference_preserve_recording(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder, seconds=6)
            original = path.read_bytes()
            runtime = Mock()
            runtime.return_value = [{"preds": ("不要两瓶改成一瓶", ["不", "要"])}]
            factory = Mock(return_value=runtime)
            connection = Mock()
            connection.recv.side_effect = [{"path": str(path), "metadata": {
                "capture_started_at_ms": 1000, "last_voice_ended_at_ms": 2000}}, None]
            with patch.dict(sys.modules, {"funasr_onnx": types.SimpleNamespace(Paraformer=factory)}):
                _model_worker(connection, folder, 4)
            factory.assert_called_once_with(folder, batch_size=1, device_id=-1, quantize=True, intra_op_num_threads=4)
            self.assertEqual(len(runtime.call_args.args[0]), 20800)  # 1s speech + 300ms
            self.assertEqual(connection.send.call_args.args[0]["text"], "不要两瓶改成一瓶")
            self.assertEqual(path.read_bytes(), original)

    def test_cancel_interrupts_wait_without_returning_text(self):
        provider = FunAsrTranscriber()
        provider._connection = Mock()
        provider.cancel()
        with self.assertRaisesRegex(AsrError, "ASR_CANCELLED"):
            provider._receive(60, "ASR_TIMEOUT")

    def test_factory_local_backend_is_lazy_and_does_not_download(self):
        provider = create_transcriber({"asr": "funasr"})
        self.assertIsInstance(provider, FunAsrTranscriber)
        self.assertIsNone(provider._process)
        provider.close()

    def test_audio_format_and_duration_checked_before_model(self):
        with tempfile.TemporaryDirectory() as folder:
            for rate, seconds in [(44100, 1), (16000, 0), (16000, 66)]:
                path = audio_file(folder, rate=rate, seconds=seconds)
                with self.subTest(rate=rate, seconds=seconds), self.assertRaises(AsrError):
                    validate_audio(path)

    def test_missing_local_model_explicit_no_download(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            provider = FunAsrTranscriber({"model_path": str(Path(folder)/"not-there")})
            with self.assertRaisesRegex(AsrError, "ASR_MODEL_NOT_PREPARED"):
                provider.transcribe(str(path))

    def test_timeout_disposes_model_and_no_fake_text_returned(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            provider = FunAsrTranscriber({"timeout_s": .01})
            process = Mock()
            connection = Mock()
            process.is_alive.return_value = True
            connection.poll.return_value = False
            provider._process, provider._connection = process, connection
            with self.assertRaisesRegex(AsrError, "ASR_TIMEOUT"):
                provider.transcribe(str(path))
            process.terminate.assert_called_once()
            connection.close.assert_called_once()
            self.assertIsNone(provider._process)

    def test_empty_transcription_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            provider = FunAsrTranscriber()
            provider._process = Mock()
            provider._connection = Mock()
            provider._connection.recv.return_value = {"text": ""}
            with self.assertRaisesRegex(AsrError, "ASR_EMPTY_TRANSCRIPT"):
                provider.transcribe(str(path))

    def test_save_preserves_original_words_and_capture_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            metadata = {"session_id": "s1", "turn_id": "t1", "stop_reason": "silence_timeout",
                        "overflow_count": 0, "capture_started_at_ms": 1000, "capture_ended_at_ms": 2000}
            metadata_path = Path(folder) / "metadata.json"
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            original = metadata_path.read_bytes()
            provider = Mock()
            provider.transcribe.return_value = {"text": "不要两瓶水改成一瓶", "mode": "real", "provider": "funasr",
                                                "session_id": "s1", "turn_id": "t1"}
            result = transcribe_take(provider, path, automatic=True)
            self.assertEqual(result["text"], "不要两瓶水改成一瓶")
            self.assertEqual(result["capture_started_at_ms"], 1000)
            self.assertFalse(result["agent_submitted"])
            self.assertEqual(metadata_path.read_bytes(), original)
            self.assertEqual(json.loads((Path(folder)/"transcript.json").read_text(encoding="utf-8")), result)

    def test_incomplete_or_overflow_not_automatically_submitted(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            for reason, overflow in [("user_stop", 0), ("duration_limit", 0), ("capture_error", 1), ("silence_timeout", 1)]:
                (Path(folder)/"metadata.json").write_text(json.dumps({"stop_reason": reason, "overflow_count": overflow}), encoding="utf-8")
                provider = Mock()
                with self.subTest(reason=reason, overflow=overflow), self.assertRaisesRegex(AsrError, "ASR_INCOMPLETE_TURN"):
                    transcribe_take(provider, path, automatic=True)
                provider.transcribe.assert_not_called()

    def test_error_does_not_create_transcript(self):
        with tempfile.TemporaryDirectory() as folder:
            path = audio_file(folder)
            provider = Mock()
            provider.transcribe.side_effect = AsrError("ASR_TIMEOUT")
            with self.assertRaises(AsrError):
                transcribe_take(provider, path)
            self.assertFalse((Path(folder)/"transcript.json").exists())


if __name__ == "__main__":
    unittest.main()
