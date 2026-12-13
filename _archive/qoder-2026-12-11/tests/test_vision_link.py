"""端到端：本地照片 → VisionLink → 语言 UnderstandingAgent（同一进程）。"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np
from PIL import Image

from zhike.vision import menu_locator as ml
from zhike.vision.link import VisionLink
from visual_language_agent import UnderstandingAgent, observation_from_ml

DATA = os.path.join(ROOT, "vision-test-data", "photos-session1")
BRANDS = ["可口可乐", "雪碧", "芬达"]


def _rgb(path):
    return np.asarray(Image.open(path).convert("RGB"))


class VisionLinkIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sess = ml.make_session(_rgb(os.path.join(DATA, "test0.jpg")), BRANDS)
        assert sess.get("ok"), sess
        cls.tmp = tempfile.TemporaryDirectory()
        cls.link = VisionLink(sess, frame_store_dir=cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.link.close()
        cls.tmp.cleanup()

    def _frame(self, name):
        return self.link.ingest(os.path.join(DATA, name))

    def _run_agent(self, text, frame, raw):
        agent = UnderstandingAgent()
        pending = agent.start_turn(text, session_id="s-it",
                                   turn_id="t-" + frame["frame_id"][:8], frame=frame)
        self.assertEqual(pending["state"], "waiting_vision", pending)
        obs = observation_from_ml(raw, frame, pending)
        return agent.provide_vision(obs, frame=frame,
                                    image_bytes=self.link.frame_bytes(frame))

    def test_unique_fanta_end_to_end(self):
        frame = self._frame("test15.jpg")
        raw = self.link.resolve(frame)
        self.assertEqual(raw["status"], "unique", raw)
        self.assertEqual(raw["target_name"], "芬达")
        self.assertIs(raw["tip_reliable"], True)
        out = self._run_agent("这个来两瓶", frame, raw)
        self.assertEqual(out["state"], "ready", out)
        task = out["tasks"][0]
        self.assertEqual((task["display_name"], task["quantity"]), ("芬达", 2))
        self.assertIs(out["execution_authorized"], False)

    def test_unknown_no_hand_clarifies(self):
        frame = self._frame("test0.jpg")   # 空白对照帧：有卡没手
        raw = self.link.resolve(frame)
        self.assertEqual(raw["status"], "unknown", raw)
        self.assertIs(raw["tip_reliable"], False)
        self.assertNotIn("tip_px", raw)
        out = self._run_agent("这个来一瓶", frame, raw)
        self.assertEqual(out["state"], "clarifying", out)

    def test_size_mismatch_is_error_not_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            small = os.path.join(td, "small.jpg")
            img = Image.open(os.path.join(DATA, "test15.jpg")).convert("RGB")
            img.resize((img.width // 2, img.height // 2)).save(small)
            frame = self.link.ingest(small)
        raw = self.link.resolve(frame)
        self.assertEqual(raw["status"], "error", raw)
        self.assertIn("VISION_FRAME_SIZE_MISMATCH", raw["reason"])
        self.assertIs(raw["tip_reliable"], False)

    def test_frame_bytes_tamper_detected(self):
        frame = self._frame("test15.jpg")
        with open(frame["image_path"], "r+b") as fh:
            fh.write(b"\x00")
        with self.assertRaises(ValueError):
            self.link.frame_bytes(frame)

    def test_frames_between_window(self):
        frame = self._frame("test15.jpg")
        got = self.link.frames_between(frame["captured_at_ms"] - 1,
                                       frame["captured_at_ms"] + 1)
        self.assertTrue(any(f["frame_id"] == frame["frame_id"] for f in got))


if __name__ == "__main__":
    unittest.main()
