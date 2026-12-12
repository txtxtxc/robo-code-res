"""HTTP / SSE 接口单测（纯标准库，随机端口，不碰真实屏幕）。

    python3 -m unittest discover -s tests/orchestration -t tests/orchestration
"""

import json
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, ".")

from zhike.orchestration.server import FaceServer  # noqa: E402


class TestFaceServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FaceServer(port=0)
        cls.srv.start()
        cls.base = cls.srv.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.machine.replace({"state": "idle", "headline": "", "items": [],
                                  "order_version": 0})

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    def _post(self, path, payload, raw=False):
        body = payload if raw else json.dumps(payload, ensure_ascii=False)
        req = urllib.request.Request(self.base + path, data=body.encode("utf-8"),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    # ------------------------------------------------------------ 静态

    def test_index_served(self):
        status, text = self._get("/")
        self.assertEqual(200, status)
        self.assertIn('id="face"', text)

    def test_assets_served(self):
        for path, needle in (("/face.css", "background: #000"), ("/face.js", "EventSource")):
            status, text = self._get(path)
            self.assertEqual(200, status, path)
            self.assertIn(needle, text, path)

    def test_unknown_path_is_404(self):
        try:
            self._get("/nope")
            self.fail("应当抛 404")
        except urllib.error.HTTPError as exc:
            self.assertEqual(404, exc.code)

    def test_no_directory_traversal(self):
        try:
            self._get("/../zhike/orchestration/server.py")
            self.fail("目录穿越请求必须被拒")
        except urllib.error.HTTPError as exc:
            self.assertIn(exc.code, (400, 404))

    # ------------------------------------------------------------ 状态

    def test_state_endpoint(self):
        status, text = self._get("/api/state")
        self.assertEqual(200, status)
        self.assertEqual("idle", json.loads(text)["state"])

    def test_event_moves_state(self):
        status, body = self._post("/api/event", {"type": "visitor_detected"})
        self.assertEqual(200, status)
        self.assertEqual("guest", body["state"]["state"])
        self.assertEqual("(*^ω^*)", body["state"]["expression"])

    def test_event_can_drive_the_confirm_screen(self):
        self._post("/api/event", {"type": "visitor_detected"})
        status, body = self._post("/api/event", {
            "type": "order_updated",
            "items": [{"item_id": "water", "quantity": 2, "source_id": "S2", "stock": "low"}]})
        self.assertEqual(200, status)
        self.assertEqual("confirm", body["state"]["state"])
        self.assertIn("瓶装水×2", body["state"]["headline"])

    def test_refused_transition_returns_409(self):
        status, body = self._post("/api/event", {"type": "confirmed"})
        self.assertEqual(409, status)
        self.assertFalse(body["result"]["ok"])
        self.assertEqual("idle", body["state"]["state"])

    def test_bad_json_returns_400(self):
        status, body = self._post("/api/event", "{not json", raw=True)
        self.assertEqual(400, status)
        self.assertIn("error", body)

    def test_missing_type_returns_400(self):
        status, body = self._post("/api/event", {"items": []})
        self.assertEqual(400, status)

    def test_unknown_type_returns_409(self):
        status, body = self._post("/api/event", {"type": "teleport"})
        self.assertEqual(409, status)
        self.assertIn("未知事件", body["result"]["reason"])

    def test_state_override_endpoint(self):
        status, body = self._post("/api/state", {"state": "error", "headline": "外部直写"})
        self.assertEqual(200, status)
        self.assertEqual("O_o", body["state"]["expression"])

    def test_state_override_rejects_bad_state(self):
        status, body = self._post("/api/state", {"state": "party"})
        self.assertEqual(400, status)
        self.assertIn("未知状态", body["error"])

    # ------------------------------------------------------------ SSE

    def test_sse_first_frame_is_current_state(self):
        self._post("/api/event", {"type": "visitor_detected"})
        with urllib.request.urlopen(self.base + "/api/events", timeout=5) as resp:
            self.assertEqual(200, resp.status)
            self.assertIn("text/event-stream", resp.headers.get("Content-Type", ""))
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    snap = json.loads(line[5:].strip())
                    self.assertEqual("guest", snap["state"])
                    break

    def test_sse_pushes_on_change(self):
        with urllib.request.urlopen(self.base + "/api/events", timeout=5) as resp:
            for raw in resp:                       # 第一帧是建立连接时的快照
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    json.loads(line[5:].strip())
                    break
            self._post("/api/event", {"type": "visitor_detected"})
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if line.startswith("data:"):
                    snap = json.loads(line[5:].strip())
                    self.assertEqual("guest", snap["state"])
                    break

    # -------------------------------------------------- 事件顺序

    def test_two_clients_share_one_machine(self):
        self._post("/api/event", {"type": "visitor_detected"})
        _, a = self._get("/api/state")
        _, b = self._get("/api/state")
        self.assertEqual(json.loads(a), json.loads(b))


if __name__ == "__main__":
    unittest.main()
