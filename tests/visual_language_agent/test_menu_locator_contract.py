"""Test the fingertip decision boundary without loading camera/model dependencies."""
import ast
import __future__
import hashlib
from pathlib import Path
import unittest

from visual_language_agent import UnderstandingAgent, observation_from_ml


class FingertipContractTests(unittest.TestCase):
    def judge(self, tip):
        # Only load this pure decision function. Importing menu_locator also
        # loads optional Pillow/model packages irrelevant to this contract.
        source = Path(__file__).resolve().parents[2] / "zhike/vision/menu_locator.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        function = next(node for node in tree.body
                        if isinstance(node, ast.FunctionDef) and node.name == "judge_by_fingertip")
        namespace = {"find_fingertip": lambda *_: {"found": True, "tip": tip},
                     "calibrate": lambda *_: {"ok": False}}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec",
                     flags=__future__.annotations.compiler_flag), namespace)
        calibration = {"ok": True, "tuning": {}, "img_size": [800, 600],
                       "stickers": [{"id": 2, "name": "雪碧", "bbox": [100, 200, 300, 400],
                                     "cx": 200}]}
        return namespace["judge_by_fingertip"](None, calibration)

    def test_inside_box_is_reliable_and_consumable_by_understanding_agent(self):
        raw = self.judge([150, 250])
        self.assertEqual(raw["hit"], "inside_bbox")
        self.assertTrue(raw["tip_reliable"])
        frame = {"frame_id": "f1", "image_sha256": hashlib.sha256(b"fixture").hexdigest(),
                 "camera_id": "head", "width": 800, "height": 600}
        agent = UnderstandingAgent()
        pending = agent.start_turn("我要这个", session_id="s", turn_id="t", frame=frame)
        ready = agent.provide_vision(observation_from_ml(raw, frame, pending))
        self.assertEqual(ready["state"], "ready")
        self.assertEqual(ready["tasks"][0]["item_id"], "sprite")
        self.assertFalse(ready["execution_authorized"])

    def test_above_card_band_stays_unreliable(self):
        self.assertFalse(self.judge([200, 20])["tip_reliable"])


if __name__ == "__main__":
    unittest.main()
