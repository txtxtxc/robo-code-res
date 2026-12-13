"""Voice-console HTTP -> coordinator -> motion HTTP -> actual mock executor."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib.request import Request, urlopen
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/execution"))
import helpers
from voice_console import voice_server as voice
from voice_console.task_runtime import TaskRuntime
from visual_language_agent.agent import UnderstandingAgent
from zhike.motion_agent.server import MotionHTTPServer, MotionService


class ChainHTTPTests(unittest.TestCase):
    def test_text_and_same_image_become_two_executed_http_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter, clock, config = helpers.make_adapter(tmpdir=directory)
            motion = MotionHTTPServer(("127.0.0.1", 0), MotionService(adapter), token="")
            stop = threading.Event()
            def advance():
                while not stop.wait(0.001):
                    clock.advance(100)
            ticker = threading.Thread(target=advance, daemon=True)
            ticker.start()
            worker = threading.Thread(target=motion.serve_forever, daemon=True)
            worker.start()
            def prepare(engine):
                engine._agent_cls = UnderstandingAgent
                engine._transcriber_cls = object
                engine._formatter = lambda value: value["state"]
                engine.engine_name = "visual_language_agent"
            with patch.object(voice, "CAMERA_ENABLED", False), patch.object(voice.VoiceEngine, "_prepare_engine", prepare), \
                 patch.object(voice.VoiceEngine, "_prewarm_async"), patch.dict("os.environ", {"ATLAS_TASK_CONFIG": "", "ATLAS_MOTION_TOKEN": ""}):
                engine = voice.VoiceEngine()
            class Camera:
                def capture(self, *args, **kwargs):
                    raw = b"synthesized-image"
                    self.frame = {"frame_id": "frame-" + str(time.time_ns()), "_image": raw,
                        "image_sha256": hashlib.sha256(raw).hexdigest(), "width": 100, "height": 100,
                        "captured_at_ms": int(time.time() * 1000)}
                    return [self.frame]
                def get(self, identity): return self.frame
                def frame_near(self, *a, **k): return None
                def snapshot(self): return {}
            engine.camera = Camera()
            routes = {"cola": {"source_id": "S1", "drop_id": "D_LEFT", "arm": "left", "skill_profile": "transfer_one.isolated.mock"},
                      "sprite": {"source_id": "S2", "drop_id": "D_RIGHT", "arm": "right", "skill_profile": "transfer_one.isolated.mock"}}
            # Use the exact item IDs produced by the real language module.
            parsed = UnderstandingAgent().start_turn("我要一瓶可乐和一瓶雪碧", session_id="s", turn_id="t")
            routes = {task["item_id"]: value for task, value in zip(parsed["tasks"], routes.values())}
            for item, route in routes.items():
                adapter.executor._capabilities["routes"].append(dict(route, item_id=item, arms=[route["arm"]]))
            class Vision:
                def analyze(self, frame, context):
                    return {"frame_id": frame["frame_id"], "image_sha256": frame["image_sha256"], "observations": [
                        dict(item_id=item, source_id=route["source_id"], target_id="target_" + item,
                             reliable=True, captured_at_ms=frame["captured_at_ms"])
                        for item, route in routes.items()]}
            engine.task_runtime = TaskRuntime(engine, {"routes": routes, "auto_prepare": True,
                "motion_url": f"http://127.0.0.1:{motion.server_port}"}, vision=Vision())
            front = voice.VoiceServer(("127.0.0.1", 0), voice.Handler)
            front.engine = engine
            frontend = threading.Thread(target=front.serve_forever, daemon=True)
            frontend.start()
            def request(path, body=None):
                data = None if body is None else json.dumps(body).encode()
                with urlopen(Request(f"http://127.0.0.1:{front.server_port}" + path, data=data,
                                      headers={"Content-Type": "application/json"}), timeout=5) as response:
                    return json.load(response)
            try:
                request("/api/voice/inject", {"text": "我要一瓶可乐和一瓶雪碧"})
                for _ in range(100):
                    plan = request("/api/tasks/state")
                    if plan["state"] == "prepared":
                        break
                    time.sleep(0.005)
                self.assertEqual(len(plan["commands"]), 2)
                context = plan["confirmation"]
                request("/api/tasks/confirm", {"context": context})
                request("/api/tasks/arm", {"operator_confirm": True})
                request("/api/tasks/dispatch", {"context": context, "operator_confirm": True})
                for _ in range(500):
                    status = request("/api/tasks/state")
                    if status["state"] in ("completed", "failed", "unknown"):
                        break
                    time.sleep(0.005)
                self.assertEqual(status["state"], "completed", status)
                self.assertEqual(status["completed_tasks"], 2)
                self.assertFalse(status["safe_for_pickup"])
                self.assertFalse(status["placement_verified"])
            finally:
                front.shutdown(); front.server_close(); engine.shutdown()
                motion.shutdown(); motion.server_close()
                stop.set(); ticker.join(2); worker.join(2); frontend.join(2)
