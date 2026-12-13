"""Real understanding + task coordinator + fake image/model/motion, no hardware."""
import hashlib
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from visual_language_agent.agent import UnderstandingAgent
from voice_console.task_runtime import TaskRuntime
from voice_console.task_io import TaskIOError, VisionProvider


class Motion:
    def __init__(self):
        self.sent = []
    def submit(self, command):
        self.sent.append(command)
        return {"state": "accepted", "command_id": command["command_id"]}
    def poll(self, command_id):
        return {"state": "completed", "command_id": command_id}
    def stop(self, command_id):
        return {"state": "cancelled", "command_id": command_id}
    def arm(self, confirm=False):
        return {"ok": confirm is True}


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        raw = b"synthetic image; not sent to a real model"
        self.frame = {"_image": raw, "frame_id": "image-1", "image_sha256": hashlib.sha256(raw).hexdigest(),
                      "width": 100, "height": 100, "captured_at_ms": int(time.time() * 1000)}
        understanding = UnderstandingAgent().start_turn("我要一瓶可乐和一瓶雪碧", session_id="s", turn_id="t")
        self.assertEqual(understanding["state"], "ready")
        counter = [0]
        def capture(*args, **kwargs):
            counter[0] += 1
            self.frame["frame_id"] = "image-" + str(counter[0])
            self.frame["captured_at_ms"] = int(time.time() * 1000)
            return [self.frame]
        camera = SimpleNamespace(capture=capture, get=lambda frame_id: self.frame)
        self.engine = SimpleNamespace(lock=threading.RLock(), _vision_lock=threading.RLock(),
            _vision_pending=None, _input_revision=1, latest={"understanding": understanding}, camera=camera)
        self.motion = Motion()
        self.routes = {task["item_id"]: {"source_id": "S" + str(index + 1), "drop_id": "D_PICKUP", "arm": "left",
                       "skill_profile": "transfer_one.isolated.mock", "action": "transfer_one"}
                       for index, task in enumerate(understanding["tasks"])}
        frame = self.frame
        routes = self.routes
        class Vision:
            def analyze(self, source, context):
                self.same_frame = source is frame
                return {"frame_id": frame["frame_id"], "image_sha256": frame["image_sha256"],
                        "observations": [dict(route, item_id=item, target_id="object-" + item, reliable=True,
                                            captured_at_ms=frame["captured_at_ms"])
                                         for item, route in routes.items()]}
        self.vision = Vision()
        self.runtime = TaskRuntime(self.engine, {"routes": self.routes}, vision=self.vision, motion=self.motion)
        self.addCleanup(self.runtime.close)

    def test_multi_item_plan_is_not_submitted_until_confirm_and_operator_dispatch(self):
        plan = self.runtime.prepare()
        self.assertTrue(self.vision.same_frame)
        self.assertEqual(self.motion.sent, [])
        context = plan["confirmation"]
        self.runtime.action("confirm", {"context": context})
        self.assertEqual(self.motion.sent, [])
        self.runtime.action("dispatch", {"context": context, "operator_confirm": True})
        for _ in range(6):
            self.runtime.state()
        self.assertEqual(len(self.motion.sent), 2)
        self.assertEqual({task["item_id"] for cmd in self.motion.sent for task in cmd["tasks"]}, set(self.routes))

    def test_new_speech_invalidates_previous_confirmation(self):
        plan = self.runtime.prepare()
        self.engine._input_revision += 1
        with self.assertRaisesRegex(TaskIOError, "SUPERSEDED"):
            self.runtime.action("dispatch", {"context": plan["confirmation"], "operator_confirm": True})
        self.assertEqual(self.motion.sent, [])

    def test_visual_frame_mismatch_is_rejected(self):
        original = self.vision.analyze
        def mismatch(*args):
            result = original(*args)
            result["frame_id"] = "old"
            return result
        self.vision.analyze = mismatch
        with self.assertRaisesRegex(TaskIOError, "FRAME_MISMATCH"):
            self.runtime.prepare()
        self.assertEqual(self.motion.sent, [])

    def test_speech_arriving_during_vision_is_not_submitted(self):
        original = self.vision.analyze
        def delayed(*args):
            self.engine._input_revision += 1
            return original(*args)
        self.vision.analyze = delayed
        with self.assertRaisesRegex(TaskIOError, "DURING_VISION"):
            self.runtime.prepare()

    def test_http_vision_passes_the_exact_frame_and_requires_turn_echo(self):
        context = {"session_id": "s", "turn_id": "t"}
        provider = VisionProvider({"backend": "http", "url": "http://unused.test/analyze"})
        response = {"frame_id": self.frame["frame_id"], "image_sha256": self.frame["image_sha256"],
                    "context": context, "observations": []}
        with patch("voice_console.task_io.request_json", return_value=response) as request:
            provider.analyze(self.frame, context)
            import base64
            self.assertEqual(base64.b64decode(request.call_args.kwargs["body"]["image_base64"]), self.frame["_image"])
        response["context"] = {"turn_id": "old"}
        with patch("voice_console.task_io.request_json", return_value=response), self.assertRaises(TaskIOError):
            provider.analyze(self.frame, context)
