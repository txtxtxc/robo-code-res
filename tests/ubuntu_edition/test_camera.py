import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from ubuntu_edition.camera import (
    CameraError,
    FileFrameSource,
    McpFrameSource,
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


def mcp_result(metadata, images):
    blocks = [SimpleNamespace(type="text", text=json.dumps(metadata))]
    blocks += [SimpleNamespace(type="image", data=base64.b64encode(raw).decode("ascii"),
                               mime_type="image/jpeg") for raw in images]
    return SimpleNamespace(content=blocks, is_error=False)


def mcp_metadata(data, **overrides):
    entry = {"camera": "head", "age_s": 0.12, "latency_ms": 2.4,
             "width": 4, "height": 3, "source_width": 4, "source_height": 3,
             "bytes": len(data), "mime": "image/jpeg", "quality": 85}
    entry.update(overrides)
    return {"ok": True, "camera": "head", "images": [entry], "count": 1}


class McpFrameSourceTests(unittest.TestCase):
    def test_success_returns_bound_frame(self):
        data = jpeg_bytes(4, 3)
        seen = []

        def caller(name, arguments, timeout_s):
            seen.append((name, arguments, timeout_s))
            return mcp_result(mcp_metadata(data), [data])

        captured = McpFrameSource(caller=caller).capture()
        self.assertEqual(seen[0][0], "get_camera_image")
        self.assertEqual(seen[0][1]["camera"], "head")
        self.assertEqual(captured.source, "mcp")
        self.assertEqual(captured.image_bytes, data)
        self.assertEqual(captured.frame["image_sha256"], hashlib.sha256(data).hexdigest())
        self.assertTrue(captured.frame["frame_id"].startswith("mcp-head@"))
        self.assertEqual((captured.frame["width"], captured.frame["height"]), (4, 3))
        self.assertIn("age_s=0.120", captured.detail)

    def test_stale_frame_rejected(self):
        data = jpeg_bytes()
        result = mcp_result(mcp_metadata(data, age_s=6.0), [data])
        with self.assertRaisesRegex(CameraError, "CAMERA_STALE_FRAME"):
            McpFrameSource(caller=lambda *args: result, max_age_s=5.0).capture()

    def test_tool_rejection_surfaces_reason(self):
        metadata = {"ok": False, "reason": "camera service unavailable"}
        result = SimpleNamespace(content=[
            SimpleNamespace(type="text", text=json.dumps(metadata))], is_error=False)
        with self.assertRaisesRegex(CameraError, "camera service unavailable"):
            McpFrameSource(caller=lambda *args: result).capture()

    def test_size_mismatch_rejected(self):
        data = jpeg_bytes(4, 3)
        result = mcp_result(mcp_metadata(data, width=8, height=6), [data])
        with self.assertRaisesRegex(CameraError, "FRAME_SIZE_MISMATCH"):
            McpFrameSource(caller=lambda *args: result).capture()

    def test_bytes_mismatch_rejected(self):
        data = jpeg_bytes()
        result = mcp_result(mcp_metadata(data, bytes=len(data) + 1), [data])
        with self.assertRaisesRegex(CameraError, "CAMERA_MCP_BYTES_MISMATCH"):
            McpFrameSource(caller=lambda *args: result).capture()

    def test_meta_and_image_count_must_match(self):
        data = jpeg_bytes()
        result = mcp_result(mcp_metadata(data), [data, data])
        with self.assertRaisesRegex(CameraError, "CAMERA_MCP_COUNT_MISMATCH"):
            McpFrameSource(caller=lambda *args: result).capture()

    def test_make_camera_source_mcp_backend(self):
        source = make_camera_source(CameraConfig(backend="mcp", max_width=640))
        self.assertIsInstance(source, McpFrameSource)
        self.assertEqual(source.max_width, 640)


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
