import base64
import hashlib
import json
from types import SimpleNamespace
import unittest

from voice_console.camera_bridge import CameraBridge, CameraError, jpeg_size


def fake_jpeg(width=96, height=54):
    payload = (b"\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
               + b"\x03" + b"\x01\x11\x00" + b"\x02\x11\x01" + b"\x03\x11\x01")
    sof = b"\xff\xc0" + (len(payload) + 2).to_bytes(2, "big") + payload
    return b"\xff\xd8" + sof + b"\xff\xd9"


def make_result(*, camera="head", width=96, height=54, age_s=0.1,
                raw=None, metadata=None, tool_error=False):
    raw = fake_jpeg(width, height) if raw is None else raw
    entry = {
        "camera": camera,
        "age_s": age_s,
        "bytes": len(raw),
        "width": width,
        "height": height,
        "latency_ms": 1.5,
        "source_width": width,
        "source_height": height,
        "quality": 85,
    }
    if metadata is not None:
        entry.update(metadata)
    payload = {"ok": True, "images": [entry]}
    return SimpleNamespace(
        is_error=tool_error,
        content=[
            SimpleNamespace(type="text", text=json.dumps(payload)),
            SimpleNamespace(type="image", mime_type="image/jpeg",
                            data=base64.b64encode(raw).decode("ascii")),
        ],
    )


class FakeCaller:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, name, arguments, timeout_s):
        self.calls.append((name, arguments, timeout_s))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class CameraBridgeTests(unittest.TestCase):
    def test_capture_builds_immutable_frame_and_caches_jpeg(self):
        raw = fake_jpeg(160, 90)
        caller = FakeCaller(make_result(width=160, height=90, raw=raw, age_s=0.25))
        bridge = CameraBridge(caller=caller, clock=lambda: 500_000)
        frames = bridge.capture("head", trigger="vision")

        self.assertEqual(len(frames), 1)
        frame = frames[0]
        self.assertTrue(frame["frame_id"].startswith(f"mcp-head@{hashlib.sha256(raw).hexdigest()[:12]}-"))
        self.assertEqual(frame["image_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual((frame["width"], frame["height"]), (160, 90))
        self.assertEqual(frame["bytes"], len(raw))
        self.assertEqual(frame["captured_at_ms"], 499_750)
        self.assertEqual(frame["received_at_ms"], 500_000)
        self.assertEqual(frame["trigger"], "vision")
        self.assertEqual(frame["content_verification"], "sha256_verified")
        self.assertEqual(caller.calls[0][1]["camera"], "head")

        cached = bridge.get(frame["frame_id"])
        self.assertEqual(cached["_image"], raw)
        self.assertEqual(bridge.latest("head")["frame_id"], frame["frame_id"])
        latest = bridge.snapshot()["latest"]["head"]
        self.assertNotIn("_image", latest)
        self.assertEqual(latest["url"], "/api/camera/frame?frame_id=" + frame["frame_id"])

    def test_aliases_and_capture_all_report_per_camera_errors(self):
        results = {
            "wrist_left": make_result(camera="wrist_left"),
            "wrist_right": CameraError("no publisher", "camera_mcp_unavailable", 503),
            "head": make_result(camera="head"),
        }

        def caller(name, arguments, timeout_s):
            camera = arguments["camera"]
            outcome = results[camera]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        bridge = CameraBridge(caller=caller, clock=lambda: 1_000)
        frames = bridge.capture("left")
        self.assertEqual(frames[0]["camera_id"], "wrist_left")
        payload = bridge.capture_all(("head", "wrist_right"))
        self.assertEqual([f["camera_id"] for f in payload["frames"]], ["head"])
        self.assertEqual(payload["errors"][0]["camera"], "wrist_right")

    def test_stale_frame_is_rejected_not_substituted(self):
        bridge = CameraBridge(caller=FakeCaller(make_result(age_s=9.0)),
                              max_age_s=5.0, clock=lambda: 1_000)
        with self.assertRaises(CameraError) as ctx:
            bridge.capture("head")
        self.assertEqual(ctx.exception.kind, "camera_stale")
        self.assertIsNone(bridge.latest("head"))

    def test_tool_error_is_reported_before_content_parsing(self):
        bridge = CameraBridge(caller=FakeCaller(make_result(tool_error=True)))
        with self.assertRaises(CameraError) as ctx:
            bridge.capture("head")
        self.assertEqual(ctx.exception.kind, "camera_mcp_unavailable")

    def test_size_and_bytes_mismatch_are_rejected(self):
        for metadata in ({"bytes": 1}, {"width": 640}, {"height": 480}):
            bridge = CameraBridge(caller=FakeCaller(make_result(metadata=metadata)))
            with self.assertRaises(CameraError) as ctx:
                bridge.capture("head")
            self.assertEqual(ctx.exception.kind, "camera_protocol")

    def test_camera_mismatch_and_count_mismatch_are_rejected(self):
        bridge = CameraBridge(caller=FakeCaller(make_result(camera="wrist_left")))
        with self.assertRaises(CameraError):
            bridge.capture("head")

        result = make_result()
        payload = json.loads(result.content[0].text)
        payload["images"].append(dict(payload["images"][0]))
        result.content[0].text = json.dumps(payload)
        bridge = CameraBridge(caller=FakeCaller(result))
        with self.assertRaises(CameraError) as ctx:
            bridge.capture("head")
        self.assertIn("COUNT_MISMATCH", str(ctx.exception))

    def test_invalid_jpeg_and_unknown_camera_are_rejected(self):
        bridge = CameraBridge(caller=FakeCaller(make_result(raw=b"not-jpeg")))
        with self.assertRaises(CameraError):
            bridge.capture("head")
        with self.assertRaises(CameraError):
            bridge.capture("ceiling")

    def test_frame_near_uses_capture_time_window(self):
        caller = FakeCaller(make_result(age_s=0.5))
        bridge = CameraBridge(caller=caller, clock=lambda: 10_000)
        frame = bridge.capture("head")[0]
        self.assertEqual(bridge.frame_near(9_500, "head", window_ms=1000)["frame_id"],
                         frame["frame_id"])
        self.assertIsNone(bridge.frame_near(5_000, "head", window_ms=1000))

    def test_jpeg_size_parses_sof(self):
        self.assertEqual(jpeg_size(fake_jpeg(320, 180)), (320, 180))

    def test_equal_image_bytes_do_not_rewrite_a_pinned_observation(self):
        now = [10_000]
        bridge = CameraBridge(caller=FakeCaller(make_result()), clock=lambda: now[0])
        first = bridge.capture()[0]
        bridge.pin(first["frame_id"], True)
        now[0] += 500
        second = bridge.capture()[0]
        self.assertNotEqual(first["frame_id"], second["frame_id"])
        self.assertEqual(first["image_sha256"], second["image_sha256"])
        self.assertEqual(bridge.get(first["frame_id"])["captured_at_ms"], first["captured_at_ms"])

    def test_delivery_delay_is_included_in_freshness_and_time_uncertainty(self):
        now = [10_000]
        def delayed(*args):
            now[0] += 3_000
            return make_result(age_s=0.25)
        bridge = CameraBridge(caller=delayed, clock=lambda: now[0])
        frame = bridge.capture()[0]
        self.assertEqual(frame["captured_at_ms"], 9_750)
        self.assertEqual(frame["capture_time_bounds_ms"], [9_750, 12_750])
        self.assertEqual(frame["age_s"], 3.25)
        bridge.max_age_s = 2.0
        with self.assertRaises(CameraError):
            bridge.capture()


if __name__ == "__main__":
    unittest.main()
