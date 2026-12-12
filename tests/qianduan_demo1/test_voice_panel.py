"""声音控制台演示的接口与规则测试（不访问麦克风、相机或网络）。"""
import json
import threading
import unittest
import urllib.error
import urllib.request

from qianduan_demo1.server import PanelState, create_server
from qianduan_demo1.voice_port import demo_understand


class VoicePanelApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        panel = PanelState(demo_understand, "demo_rules", "单元测试使用演示规则")
        cls.httpd = create_server(port=0, panel=panel)
        cls.base = "http://127.0.0.1:%d" % cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        status, _, _ = self.request("POST", "/api/demo/reset", body={})
        self.assertEqual(status, 200)

    # ---------------------------------------------------------------- 工具

    def request(self, method, path, body=None, raw=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if raw is not None:
            data = raw
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data,
                                     headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, response.headers.get("Content-Type"), response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Content-Type"), error.read()

    def get_json(self, path):
        status, _, body = self.request("GET", path)
        return status, json.loads(body.decode("utf-8"))

    def post_json(self, path, body=None):
        status, _, response = self.request("POST", path, body=body or {})
        return status, json.loads(response.decode("utf-8"))

    def start_listening(self):
        status, payload = self.post_json("/api/asr/start")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["asr"]["listening"])

    # ---------------------------------------------------------------- 快照与静态资源

    def test_snapshot_contract_is_voice_only(self):
        status, payload = self.get_json("/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(payload["demo"])
        self.assertEqual(payload["scope"], "voice_only")
        self.assertEqual(payload["version"], "qianduan_demo1")
        self.assertEqual(payload["services"], {"asr": "mock", "microphone": "not_connected"})
        self.assertFalse(payload["asr"]["listening"])
        self.assertIsNone(payload["asr"]["latest"])
        self.assertEqual(payload["understanding_engine"]["name"], "demo_rules")
        self.assertIn("note", payload["understanding_engine"])
        self.assertTrue(payload["panel_id"])
        self.assertIn("logs", payload)
        self.assertGreaterEqual(payload["log_seq"], 1)

    def test_index_page_is_served(self):
        status, content_type, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", content_type)
        text = body.decode("utf-8")
        self.assertIn("声音控制台", text)
        self.assertIn("/app.js", text)

    def test_only_voice_endpoints_are_exposed(self):
        status, _, _ = self.request("POST", "/api/camera/capture", body={})
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/api/camera/frame.svg")
        self.assertEqual(status, 404)
        status, _, _ = self.request("POST", "/api/display/event", body={"type": "done"})
        self.assertEqual(status, 404)

    def test_unknown_path_returns_404(self):
        status, _, _ = self.request("GET", "/api/nothing")
        self.assertEqual(status, 404)
        status, _, _ = self.request("POST", "/api/nothing", body={})
        self.assertEqual(status, 404)

    # ---------------------------------------------------------------- 监听与模拟 ASR

    def test_ingest_requires_listening(self):
        status, payload = self.post_json("/api/asr/ingest", {"text": "拿一瓶水"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "VOICE_NOT_LISTENING")
        self.assertIn("监听", payload["detail"])

    def test_start_send_water_and_stop(self):
        self.start_listening()
        status, payload = self.post_json("/api/asr/ingest", {"text": "拿一瓶水"})
        self.assertEqual(status, 200)
        asr = payload["asr"]
        self.assertEqual(asr["status"], "listening")
        latest = asr["latest"]
        self.assertEqual(latest["transcript"]["text"], "拿一瓶水")
        self.assertEqual(latest["transcript"]["source"], "demo")
        self.assertTrue(latest["transcript"]["mock"])
        self.assertEqual(latest["transcript"]["provider"], "demo-preset")
        understanding = latest["understanding"]
        self.assertEqual(understanding["state"], "ready")
        self.assertEqual(understanding["route"], "language_only")
        self.assertEqual(understanding["tasks"][0]["item_id"], "water")
        self.assertEqual(understanding["tasks"][0]["quantity"], 1)
        self.assertFalse(understanding["execution_authorized"])
        self.assertFalse(understanding["physbrain_called"])

        status, payload = self.post_json("/api/asr/stop")
        self.assertEqual(status, 200)
        self.assertFalse(payload["asr"]["listening"])
        self.assertEqual(payload["asr"]["status"], "idle")

    def test_visual_pointing_waits_for_vision(self):
        self.start_listening()
        status, payload = self.post_json("/api/asr/ingest", {"text": "这个来两瓶"})
        self.assertEqual(status, 200)
        understanding = payload["asr"]["latest"]["understanding"]
        self.assertEqual(understanding["state"], "waiting_vision")
        self.assertEqual(understanding["route"], "visual")
        self.assertEqual(understanding["tasks"], [])
        self.assertEqual(understanding["changes"][0]["quantity"], 2)
        self.assertEqual(understanding["changes"][0]["reference"]["kind"], "pointing")

    def test_spatial_phrase_keeps_constraint_and_waits(self):
        self.start_listening()
        status, payload = self.post_json(
            "/api/asr/ingest", {"text": "拿左边的一瓶雪碧"})
        self.assertEqual(status, 200)
        understanding = payload["asr"]["latest"]["understanding"]
        self.assertEqual(understanding["state"], "waiting_vision")
        reference = understanding["changes"][0]["reference"]
        self.assertEqual(reference["item_id_hint"], "sprite")
        self.assertEqual(reference["spatial_constraint"]["direction"], "left")

    def test_cancel_and_unclear_sentence(self):
        self.start_listening()
        _, payload = self.post_json("/api/asr/ingest", {"text": "取消"})
        self.assertEqual(payload["asr"]["latest"]["understanding"]["state"], "cancelled")
        _, payload = self.post_json("/api/asr/ingest", {"text": "你好"})
        self.assertEqual(payload["asr"]["latest"]["understanding"]["state"], "clarifying")

    def test_stopped_channel_rejects_ingest(self):
        self.start_listening()
        self.post_json("/api/asr/stop")
        status, payload = self.post_json("/api/asr/ingest", {"text": "拿一瓶水"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "VOICE_NOT_LISTENING")

    def test_empty_and_overlong_text(self):
        self.start_listening()
        status, payload = self.post_json("/api/asr/ingest", {"text": "   "})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "VOICE_EMPTY_TEXT")
        status, payload = self.post_json("/api/asr/ingest", {"text": "水" * 201})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "VOICE_TEXT_TOO_LONG")

    # ---------------------------------------------------------------- 外部接入

    def test_external_transcript_and_understanding_are_accepted(self):
        self.start_listening()
        external = {
            "text": "外部桥接的一句话",
            "source": "external",
            "provider": "funasr-test",
            "inference_s": 0.31,
            "understanding": {
                "state": "ready",
                "route": "language_only",
                "tasks": [{"item_id": "sprite", "display_name": "雪碧", "quantity": 2}],
            },
        }
        status, payload = self.post_json("/api/asr/ingest", external)
        self.assertEqual(status, 200)
        latest = payload["asr"]["latest"]
        self.assertEqual(latest["transcript"]["source"], "external")
        self.assertFalse(latest["transcript"]["mock"])
        self.assertEqual(latest["transcript"]["provider"], "funasr-test")
        self.assertEqual(latest["transcript"]["inference_s"], 0.31)
        self.assertEqual(latest["understanding"]["tasks"][0]["item_id"], "sprite")
        self.assertIn("session_id", latest["understanding"])
        self.assertIn("turn_id", latest["understanding"])

    def test_transcript_object_can_drive_understanding(self):
        self.start_listening()
        status, payload = self.post_json("/api/asr/ingest", {
            "transcript": {"text": "拿两瓶可乐", "provider": "funasr-object"},
        })
        self.assertEqual(status, 200)
        latest = payload["asr"]["latest"]
        self.assertEqual(latest["transcript"]["provider"], "funasr-object")
        self.assertEqual(latest["understanding"]["tasks"][0]["item_id"], "coke")
        self.assertEqual(latest["understanding"]["tasks"][0]["quantity"], 2)

    def test_invalid_external_understanding_is_rejected(self):
        self.start_listening()
        status, payload = self.post_json("/api/asr/ingest", {
            "text": "拿一瓶水",
            "understanding": {"tasks": []},
        })
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "VOICE_UNDERSTANDING_INVALID")

    # ---------------------------------------------------------------- 演示流程

    def test_one_click_demo_starts_listening_and_understands(self):
        status, payload = self.post_json("/api/demo/run", {"text": "拿两瓶可乐"})
        self.assertEqual(status, 200)
        demo = payload["demo"]
        self.assertIn("asr_start", demo["steps"])
        self.assertIn("asr", demo["steps"])
        asr = demo["asr"]
        self.assertTrue(asr["listening"])
        understanding = asr["latest"]["understanding"]
        self.assertEqual(understanding["state"], "ready")
        self.assertEqual(understanding["tasks"][0]["item_id"], "coke")
        self.assertEqual(understanding["tasks"][0]["quantity"], 2)

    def test_reset_clears_latest_and_stops(self):
        self.start_listening()
        self.post_json("/api/asr/ingest", {"text": "拿一瓶水"})
        status, payload = self.post_json("/api/demo/reset")
        self.assertEqual(status, 200)
        asr = payload["state"]["asr"]
        self.assertFalse(asr["listening"])
        self.assertIsNone(asr["latest"])
        messages = [row["message"] for row in payload["state"]["logs"]]
        self.assertTrue(any("演示已复位" in message for message in messages))

    # ---------------------------------------------------------------- 日志

    def test_logs_since_filters_old_entries(self):
        _, before = self.get_json("/api/state")
        self.start_listening()
        _, after = self.get_json("/api/state?since=%d" % before["log_seq"])
        self.assertTrue(after["logs"])
        self.assertTrue(all(row["seq"] > before["log_seq"] for row in after["logs"]))
        self.assertTrue(any(row["source"] == "voice" for row in after["logs"]))

    def test_logs_clear_keeps_one_marker(self):
        self.start_listening()
        status, cleared = self.post_json("/api/logs/clear")
        self.assertEqual(status, 200)
        _, payload = self.get_json("/api/state?since=0")
        self.assertEqual(len(payload["logs"]), 1)
        self.assertIn("已清空", payload["logs"][0]["message"])
        self.assertEqual(payload["log_seq"], cleared["log_seq"])

    # ---------------------------------------------------------------- 请求校验

    def test_invalid_json_and_non_object_body(self):
        status, payload = self.post_json_raw(b"{")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "BODY_INVALID")
        status, payload = self.post_json_raw(b"[]")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "BODY_INVALID")

    def post_json_raw(self, raw):
        status, _, body = self.request("POST", "/api/asr/start", raw=raw)
        return status, json.loads(body.decode("utf-8"))

    def test_invalid_since_query(self):
        status, payload = self.get_json("/api/state?since=nope")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "SINCE_INVALID")


class DemoUnderstandingRulesTest(unittest.TestCase):
    def test_ready_rule(self):
        result = demo_understand("拿两瓶雪碧", "s", "t")
        self.assertEqual(result["state"], "ready")
        self.assertEqual(result["tasks"][0]["item_id"], "sprite")
        self.assertEqual(result["tasks"][0]["quantity"], 2)

    def test_visual_rule(self):
        result = demo_understand("我要这个", "s", "t")
        self.assertEqual(result["state"], "waiting_vision")
        self.assertEqual(result["route"], "visual")

    def test_cancel_rule(self):
        self.assertEqual(demo_understand("算了", "s", "t")["state"], "cancelled")

    def test_clarify_rule(self):
        self.assertEqual(demo_understand("随便看看", "s", "t")["state"], "clarifying")

    def test_engine_note_is_kept(self):
        panel = PanelState(demo_understand, "demo_rules", "测试说明")
        snapshot = panel.snapshot()
        self.assertEqual(snapshot["understanding_engine"]["note"], "测试说明")
        self.assertTrue(any("测试说明" in row["message"] for row in snapshot["logs"]))


if __name__ == "__main__":
    unittest.main()
