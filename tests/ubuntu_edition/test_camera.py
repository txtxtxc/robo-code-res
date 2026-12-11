import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from ubuntu_edition.camera import (
    CameraError,
    FileFrameSource,
    build_frame,
    jpeg_size,
    make_camera_source,
)
from ubuntu_edition.config import CameraConfig


def jpeg_bytes(width=4, height=3):
    payload = (b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
               + b"\x03" + b"\x00" * 9)
    segment = b"\xff\xc0" + (len(payload) + 2).to_bytes(2, "big") + payload
    return b"\xff\xd8" + segment + b"\xff\xd9"


class JpegTests(unittest.TestCase):
    def test_jpeg_size_reads_sof(self):
        self.assertEqual(jpeg_size(jpeg_bytes(4, 3)), (4, 3))

    def test_not_jpeg_rejected(self):
        with self.assertRaises(CameraError):
            jpeg_size(b"not a jpeg")


class BuildFrameTests(unittest.TestCase):
    def test_frame_contains_hash_and_unique_id(self):
        data = jpeg_bytes(4, 3)
        frame = build_frame(data, "head", frame_id="capture-1")
        self.assertEqual(frame["camera_id"], "head")
        self.assertEqual((frame["width"], frame["height"]), (4, 3))
        self.assertEqual(frame["image_sha256"], hashlib.sha256(data).hexdigest())
        self.assertTrue(frame["frame_id"].startswith("capture-1@"))
        self.assertLessEqual(len(frame["frame_id"]), 128)

    def test_size_mismatch_rejected(self):
        with self.assertRaises(CameraError):
            build_frame(jpeg_bytes(4, 3), "head", width=8, height=6)

    def test_long_frame_id_is_bounded(self):
        frame = build_frame(jpeg_bytes(), "head", frame_id="x" * 300)
        self.assertLessEqual(len(frame["frame_id"]), 128)


class FileFrameSourceTests(unittest.TestCase):
    def test_manifest_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = jpeg_bytes(4, 3)
            (root / "frame.jpg").write_bytes(data)
            (root / "latest.json").write_text(json.dumps({
                "camera": "head", "file": "frame.jpg", "frame_id": "capture-9",
                "width": 4, "height": 3, "image_sha256": hashlib.sha256(data).hexdigest(),
            }), encoding="utf-8")
            captured = FileFrameSource(root, "head").capture()
            self.assertEqual(captured.source, "file")
            self.assertEqual(captured.frame["width"], 4)
            self.assertTrue(captured.frame["frame_id"].startswith("capture-9@"))
            self.assertEqual(captured.image_bytes, data)

    def test_manifest_hash_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "frame.jpg").write_bytes(jpeg_bytes())
            (root / "latest.json").write_text(json.dumps({
                "camera": "head", "file": "frame.jpg", "image_sha256": "0" * 64,
            }), encoding="utf-8")
            with self.assertRaises(CameraError):
                FileFrameSource(root, "head").capture()

    def test_camera_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "frame.jpg").write_bytes(jpeg_bytes())
            (root / "latest.json").write_text(json.dumps({
                "camera": "wrist_left", "file": "frame.jpg",
            }), encoding="utf-8")
            with self.assertRaises(CameraError):
                FileFrameSource(root, "head").capture()

    def test_latest_file_without_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "a.jpg").write_bytes(jpeg_bytes(4, 3))
            (root / "b.jpg").write_bytes(jpeg_bytes(5, 2))
            captured = FileFrameSource(root, "head").capture()
            self.assertEqual((captured.frame["width"], captured.frame["height"]), (5, 2))
            self.assertTrue(captured.frame["frame_id"].startswith("b@"))

    def test_missing_directory_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(CameraError):
                FileFrameSource(Path(temp) / "missing", "head").capture()

    def test_none_backend_has_no_source(self):
        self.assertIsNone(make_camera_source(CameraConfig(backend="none")))


if __name__ == "__main__":
    unittest.main()
