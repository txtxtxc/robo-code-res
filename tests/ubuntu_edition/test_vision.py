import json
from pathlib import Path
import tempfile
import unittest

from ubuntu_edition.camera import CapturedFrame, build_frame
from ubuntu_edition.vision import FileVisionProvider, VisionError


def jpeg_bytes(width=4, height=3):
    payload = (b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
               + b"\x03" + b"\x00" * 9)
    segment = b"\xff\xc0" + (len(payload) + 2).to_bytes(2, "big") + payload
    return b"\xff\xd8" + segment + b"\xff\xd9"


def captured():
    data = jpeg_bytes(4, 3)
    return CapturedFrame(image_bytes=data, frame=build_frame(data, "head", frame_id="capture-1"))


def pending():
    return {"request_id": "r1", "session_id": "s1", "turn_id": "t1", "order_version": 0}


class FileVisionProviderTests(unittest.TestCase):
    def _write(self, root, payload):
        path = Path(root) / "vision.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_same_frame_result_is_wrapped(self):
        frame = captured()
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp, {
                "frame": dict(frame.frame),
                "result": {"status": "unique", "target_name": "雪碧", "target_id": 2,
                           "tip_reliable": True, "tip_px": [2, 1]},
            })
            observation = FileVisionProvider(path).observe(frame, pending())
            self.assertEqual(observation["frame_id"], frame.frame["frame_id"])
            self.assertEqual(observation["image_sha256"], frame.frame["image_sha256"])
            self.assertEqual(observation["result"]["target_name"], "雪碧")
            self.assertEqual(observation["session_id"], "s1")

    def test_missing_frame_echo_rejected(self):
        frame = captured()
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp, {"status": "unique", "target_name": "雪碧"})
            with self.assertRaises(VisionError):
                FileVisionProvider(path).observe(frame, pending())

    def test_frame_echo_without_ids_rejected(self):
        frame = captured()
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp, {"frame": {"camera_id": "head"},
                                      "result": {"status": "unique", "target_name": "雪碧"}})
            with self.assertRaises(VisionError) as caught:
                FileVisionProvider(path).observe(frame, pending())
            self.assertIn("VISION_FRAME_MISSING", str(caught.exception))

    def test_wrong_frame_rejected(self):
        frame = captured()
        wrong = dict(frame.frame)
        wrong["frame_id"] = "other-frame"
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp, {"frame": wrong, "result": {"status": "unknown"}})
            with self.assertRaises(VisionError) as caught:
                FileVisionProvider(path).observe(frame, pending())
            self.assertIn("VISION_FRAME_MISMATCH", str(caught.exception))

    def test_invalid_status_rejected(self):
        frame = captured()
        with tempfile.TemporaryDirectory() as temp:
            path = self._write(temp, {"frame": dict(frame.frame), "result": {"status": "ok"}})
            with self.assertRaises(VisionError):
                FileVisionProvider(path).observe(frame, pending())

    def test_missing_file_rejected(self):
        frame = captured()
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(VisionError):
                FileVisionProvider(Path(temp) / "missing.json").observe(frame, pending())


if __name__ == "__main__":
    unittest.main()
