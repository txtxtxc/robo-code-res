import json
from pathlib import Path
import tempfile
import unittest

from ubuntu_edition.camera import CameraError, CapturedFrame, build_frame
from ubuntu_edition.config import CameraConfig, PhysBrainConfig, UbuntuConfig
from ubuntu_edition.pipeline import UbuntuRuntime


def jpeg_bytes(width=4, height=3):
    payload = (b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
               + b"\x03" + b"\x00" * 9)
    segment = b"\xff\xc0" + (len(payload) + 2).to_bytes(2, "big") + payload
    return b"\xff\xd8" + segment + b"\xff\xd9"


def captured():
    data = jpeg_bytes(4, 3)
    return CapturedFrame(image_bytes=data, frame=build_frame(data, "head", frame_id="capture-1"))


class FakeCamera:
    def __init__(self, frame=None, error=None):
        self.frame = frame
        self.error = error
        self.calls = 0

    def capture(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if self.frame is None:
            raise CameraError("CAMERA_EMPTY")
        return self.frame


class PipelineTests(unittest.TestCase):
    def _config(self, temp):
        return UbuntuConfig(camera=CameraConfig(backend="none"),
                            physbrain=PhysBrainConfig(dry_run=True),
                            frame_save_dir=str(Path(temp) / "frames"))

    def test_direct_text_does_not_capture(self):
        with tempfile.TemporaryDirectory() as temp:
            camera = FakeCamera(captured())
            runtime = UbuntuRuntime(self._config(temp), camera=camera)
            result = runtime.understand_text("拿一瓶水", session_id="s", turn_id="t")
            self.assertEqual(result["state"], "ready")
            self.assertEqual(camera.calls, 0)
            self.assertNotIn("ubuntu", result)

    def test_pointing_without_vision_saves_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            frame = captured()
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(frame))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t")
            self.assertEqual(result["state"], "waiting_vision")
            self.assertEqual(result["ubuntu"]["vision"], "pending")
            saved = Path(result["ubuntu"]["saved_frame"])
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes(), frame.image_bytes)
            self.assertEqual(result["ubuntu"]["camera"]["image_sha256"], frame.frame["image_sha256"])

    def test_pointing_with_vision_result_becomes_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            frame = captured()
            vision = Path(temp) / "vision.json"
            vision.write_text(json.dumps({
                "frame": dict(frame.frame),
                "result": {"status": "unique", "target_name": "雪碧", "target_id": 2,
                           "tip_reliable": True, "tip_px": [2, 2]},
            }, ensure_ascii=False), encoding="utf-8")
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(frame))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t",
                                             vision_result=vision)
            self.assertEqual(result["state"], "ready")
            self.assertEqual(result["tasks"][0]["item_id"], "sprite")
            self.assertEqual(result["tasks"][0]["quantity"], 2)
            self.assertEqual(result["ubuntu"]["vision"], "provided")
            self.assertEqual(result["frame"]["image_sha256"], frame.frame["image_sha256"])

    def test_wrong_vision_frame_is_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            frame = captured()
            wrong = dict(frame.frame)
            wrong["frame_id"] = "other"
            vision = Path(temp) / "vision.json"
            vision.write_text(json.dumps({"frame": wrong,
                                          "result": {"status": "unique", "target_name": "雪碧",
                                                     "tip_reliable": True, "tip_px": [2, 2]}}),
                              encoding="utf-8")
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(frame))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t",
                                             vision_result=vision)
            self.assertEqual(result["state"], "waiting_vision")
            self.assertEqual(result["ubuntu"]["vision"], "error")
            self.assertIn("VISION_FRAME_MISMATCH", result["ubuntu"]["vision_error"])

    def test_camera_error_does_not_invent_a_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(error=CameraError("boom")))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t")
            self.assertEqual(result["state"], "waiting_vision")
            self.assertEqual(result["ubuntu"]["camera"]["status"], "error")
            self.assertNotIn("saved_frame", result["ubuntu"])

    def test_camera_not_configured_is_explicit(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = UbuntuRuntime(self._config(temp))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t")
            self.assertEqual(result["state"], "waiting_vision")
            self.assertEqual(result["ubuntu"]["camera"]["status"], "not_configured")

    def test_no_save_frame_option(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(captured()))
            result = runtime.understand_text("这个来两瓶", session_id="s", turn_id="t",
                                             save_frame=False)
            self.assertIsNone(result["ubuntu"]["saved_frame"])

    def test_final_asr_capture_is_reused(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(captured()))
            result = runtime.understand_capture({
                "asr_status": "final", "text": "拿一瓶水", "raw_text": "拿一瓶水",
                "session_id": "s", "turn_id": "t",
            })
            self.assertEqual(result["state"], "ready")
            self.assertEqual(result["session_id"], "s")
            self.assertEqual(result["turn_id"], "t")

    def test_non_final_asr_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = UbuntuRuntime(self._config(temp), camera=FakeCamera(captured()))
            with self.assertRaises(ValueError):
                runtime.understand_capture({"asr_status": "partial", "session_id": "s",
                                            "turn_id": "t"})


if __name__ == "__main__":
    unittest.main()
