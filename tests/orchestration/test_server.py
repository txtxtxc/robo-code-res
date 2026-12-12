"""HTTP / SSE 接口单测（纯标准库，随机端口，不碰真实屏幕）。

    python3 -m unittest discover -s tests/orchestration -t tests/orchestration
"""

import json
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, ".")

from zhike.orchestration.server import FaceServer, origin_allowed  # noqa: E402

# 最小合法 PNG 头 + 一段假数据；服务端只看 Content-Type，不解码像素
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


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
        machine = self.srv.machine
        if machine.snapshot()["has_image"]:
            machine.clear_image()
        machine.replace({"state": "idle", "headline": "", "items": [],
                         "order_version": 0, "text_mode": "policy",
                         "display_mode": "face", "power": True,
                         "brightness": 88, "accent": "plain"})

    def _get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return r.status, r.read().decode("utf-8")

    def _post(self, path, payload, raw=False, ctype="application/json"):
        body = payload if raw else json.dumps(payload, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        req = urllib.request.Request(self.base + path, data=body, method="POST")
        req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _post_bytes(self, path, data, ctype):
        req = urllib.request.Request(self.base + path, data=data, method="POST")
        req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get_raw(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as exc:
            return exc.code, None, b""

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

    # ------------------------------------------------------ 屏面 / 图像通道

    def test_text_endpoint_takes_over_and_releases(self):
        status, body = self._post("/api/text", {"headline": "欢迎光临"})
        self.assertEqual(200, status)
        self.assertEqual("manual", body["state"]["text_mode"])
        self._post("/api/event", {"type": "visitor_detected"})
        _, body = self._post("/api/event", {
            "type": "order_updated", "order_version": 1,
            "items": [{"item_id": "water", "quantity": 2}]})
        self.assertEqual("欢迎光临", body["state"]["headline"])
        _, body = self._post("/api/text", {"auto": True})
        self.assertEqual("policy", body["state"]["text_mode"])
        self.assertIn("瓶装水×2", body["state"]["headline"])

    def test_display_endpoint(self):
        status, body = self._post("/api/display", {"brightness": 25, "accent": "ice"})
        self.assertEqual(200, status)
        self.assertEqual((25, "ice"), (body["state"]["brightness"], body["state"]["accent"]))
        status, body = self._post("/api/display", {"brightness": 0})
        self.assertEqual(409, status)
        self.assertIn("brightness", body["result"]["reason"])

    def test_display_power_survives_state_events(self):
        self._post("/api/display", {"power": False, "brightness": 12})
        self._post("/api/event", {"type": "visitor_detected"})
        _, body = self._post("/api/state", {"state": "idle"})
        self.assertFalse(body["state"]["power"])
        self.assertEqual(12, body["state"]["brightness"])

    def test_image_mode_needs_an_image(self):
        status, body = self._post("/api/display", {"display_mode": "image"})
        self.assertEqual(409, status)
        self.assertIn("图片", body["result"]["reason"])

    def test_image_round_trip(self):
        self.assertEqual(404, self._get_raw("/api/image")[0])
        status, body = self._post("/api/image", PNG, raw=True, ctype="image/png")
        self.assertEqual(200, status, body)
        self.assertTrue(body["state"]["has_image"])
        status, ctype, data = self._get_raw("/api/image")
        self.assertEqual(200, status)
        self.assertEqual("image/png", ctype)
        self.assertEqual(PNG, data)

    def test_image_type_whitelist(self):
        status, body = self._post("/api/image", PNG, raw=True,
                                  ctype="image/png;charset=binary")
        self.assertEqual(200, status, body)      # 参数要剥掉再比白名单
        self.assertEqual("image/png", body["state"]["image_mime"])
        status, body = self._post("/api/image", b"MZ\x90\x00", raw=True,
                                  ctype="application/x-msdownload")
        self.assertEqual(400, status)
        self.assertIn("不支持", body["error"])

    def test_image_clear_endpoint(self):
        self._post("/api/image", PNG, raw=True, ctype="image/png")
        self._post("/api/display", {"display_mode": "image"})
        status, body = self._post("/api/image/clear", {})
        self.assertEqual(200, status)
        self.assertFalse(body["state"]["has_image"])
        self.assertEqual("face", body["state"]["display_mode"])
        self.assertEqual(409, self._post("/api/image/clear", {})[0])

    def test_snapshot_carries_version_not_bytes(self):
        before = json.loads(self._get("/api/state")[1])["image_version"]
        self._post("/api/image", PNG, raw=True, ctype="image/png")
        snap = json.loads(self._get("/api/state")[1])
        self.assertNotIn("image", snap)
        self.assertTrue(snap["has_image"])
        self.assertEqual(before + 1, snap["image_version"])


class TestCors(unittest.TestCase):
    """总控网站跨域：回环与 file:// 放行，外部来源拿不到 CORS 头。"""

    @classmethod
    def setUpClass(cls):
        cls.srv = FaceServer(port=0, allow_origins=["http://100.65.8.62:8780"])
        cls.srv.start()
        cls.base = cls.srv.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def _request(self, path, origin, method="GET"):
        req = urllib.request.Request(self.base + path, method=method)
        req.add_header("Origin", origin)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), r
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc

    def test_loopback_origin_allowed(self):
        status, headers, _ = self._request("/api/state", "http://127.0.0.1:8780")
        self.assertEqual(200, status)
        self.assertEqual("http://127.0.0.1:8780",
                         headers.get("Access-Control-Allow-Origin"))

    def test_file_origin_allowed(self):
        # 直接双击 index.html 打开时浏览器发的就是 Origin: null
        status, headers, _ = self._request("/api/state", "null")
        self.assertEqual(200, status)
        self.assertEqual("null", headers.get("Access-Control-Allow-Origin"))

    def test_foreign_origin_gets_no_cors_header(self):
        status, headers, _ = self._request("/api/state", "https://evil.example")
        self.assertEqual(200, status)  # 同源用法不受影响，只是浏览器会拦下跨域读取
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_explicit_allow_origin(self):
        status, headers, _ = self._request("/api/event", "http://100.65.8.62:8780",
                                           method="OPTIONS")
        self.assertEqual(204, status)
        self.assertEqual("http://100.65.8.62:8780",
                         headers.get("Access-Control-Allow-Origin"))

    def test_preflight_allows_json_post(self):
        status, headers, _ = self._request("/api/event", "http://localhost:8780",
                                           method="OPTIONS")
        self.assertEqual(204, status)
        self.assertIn("POST", headers.get("Access-Control-Allow-Methods"))
        self.assertIn("Content-Type", headers.get("Access-Control-Allow-Headers"))

    def test_preflight_rejects_foreign_origin(self):
        status, headers, _ = self._request("/api/event", "https://evil.example",
                                           method="OPTIONS")
        self.assertEqual(403, status)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_sse_handshake_carries_cors_header(self):
        status, headers, resp = self._request("/api/events", "http://127.0.0.1:8780")
        try:
            self.assertEqual(200, status)
            self.assertEqual("http://127.0.0.1:8780",
                             headers.get("Access-Control-Allow-Origin"))
        finally:
            resp.close()


class TestOriginAllowed(unittest.TestCase):
    def test_accepted(self):
        for origin in ("null", "file://", "http://127.0.0.1:8770",
                       "http://localhost:3000", "http://[::1]:8780"):
            self.assertTrue(origin_allowed(origin), origin)

    def test_rejected(self):
        for origin in ("", None, "https://evil.example",
                       "http://127.0.0.1.evil.example", "http://10.0.0.5:8780",
                       "evil.example"):
            self.assertFalse(origin_allowed(origin), origin)

    def test_extra_origin_needs_exact_match(self):
        self.assertTrue(origin_allowed("http://100.65.8.62:8780",
                                       ["http://100.65.8.62:8780/"]))
        self.assertFalse(origin_allowed("http://100.65.8.62:9999",
                                        ["http://100.65.8.62:8780"]))


if __name__ == "__main__":
    unittest.main()
