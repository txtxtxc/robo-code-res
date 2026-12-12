"""自动切换联动层单测：语音 / 视觉 -> 事件 -> 屏幕。

    python3 -m unittest discover -s tests/orchestration -t tests/orchestration

全部离线，不碰真屏幕；调 menu_locator 只走「文件不存在」这条错误支路。
"""

import json
import os
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, ".")

from zhike.orchestration import scenes  # noqa: E402
from zhike.orchestration.links import (  # noqa: E402
    AutoLink,
    _tail_json,
    norm_status,
    norm_vision,
    order_items,
    parse_voice,
    pending_from_voice,
    read_vision_file,
    run_locator,
    slot_for,
    voice_events,
    vision_events,
)
from zhike.orchestration.server import FaceServer  # noqa: E402
from zhike.orchestration.state import FaceState  # noqa: E402

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     "..", ".."))
REPORT_CSV = os.path.join(REPO, "vision-test-data", "results-final", "report.csv")

WAITING = {"state": "waiting_vision", "normalized_text": "拿两瓶饮料", "turn_id": "t1",
           "order_version": 1,
           "changes": [{"operation": "set_quantity", "quantity": 2,
                        "reference": {"kind": "category", "name": "饮料"}}]}
READY = {"state": "ready", "turn_id": "t1", "order_version": 1,
         "tasks": [{"item_id": "sprite", "display_name": "雪碧", "quantity": 2}]}
UNIQUE = {"status": "unique", "target_id": 2, "target_name": "雪碧", "turn_id": "t1",
          "tip_reliable": True, "frame_id": "frame-t1",
          "tip_px": [713, 402], "reason": "指尖落在「雪碧」卡框内"}


def machine(**kw):
    return FaceState(now_ms=kw.pop("now_ms", 1000), **kw)


class TestParseVoice(unittest.TestCase):
    def test_flat_understanding(self):
        p = parse_voice(READY)
        self.assertEqual("ready", p["state"])
        self.assertEqual("t1", p["turn_id"])
        self.assertEqual(1, len(p["tasks"]))

    def test_snapshot_and_latest_shells(self):
        for shell in ({"latest": {"understanding": READY, "transcript": "两瓶雪碧"}},
                      {"data": {"latest": {"understanding": READY}}},
                      {"understanding": READY}):
            p = parse_voice(shell)
            self.assertEqual("ready", p["state"], shell)

    def test_bare_transcript(self):
        p = parse_voice("麻烦给我一瓶水")
        self.assertEqual("麻烦给我一瓶水", p["text"])
        self.assertIsNone(p["state"])

    def test_unknown_state_not_invented(self):
        # 语音侧自己加的中间态不能被当成 ready 直接下清单
        p = parse_voice({"state": "summarizing", "normalized_text": "嗯"})
        self.assertIsNone(p["state"])

    def test_pending_captures_quantity_and_category(self):
        pending = pending_from_voice(parse_voice(WAITING))
        self.assertEqual(2, pending["quantity"])
        self.assertIsNone(pending["item_id"])

    def test_pending_falls_back_to_text(self):
        pending = pending_from_voice(parse_voice({"state": "waiting_vision",
                                                 "normalized_text": "要一份宣传册"}))
        self.assertEqual("paper", pending["item_id"])
        self.assertIsNone(pending["quantity"])


class TestVoiceEvents(unittest.TestCase):
    def test_ready_builds_order(self):
        ev = voice_events(parse_voice(READY))
        self.assertEqual(["order_updated"], [e["type"] for e in ev])
        self.assertEqual([{"item_id": "sprite", "label": "雪碧", "quantity": 2,
                           "stock": "unknown"}], ev[0]["items"])
        self.assertEqual(1, ev[0]["order_version"])

    def test_ready_without_tasks_is_ignored(self):
        ev = voice_events(parse_voice({"state": "ready", "tasks": []}))
        self.assertEqual("ignored", ev[0]["scene"])

    def test_state_to_scene_mapping(self):
        for state, scene in scenes.VOICE_SCENES.items():
            ev = voice_events(parse_voice({"state": state, "normalized_text": "嗯"}))
            self.assertEqual(scene, ev[0]["scene"], state)

    def test_clarify_uses_agents_question(self):
        ev = voice_events(parse_voice({"state": "clarifying",
                                       "clarification": {"question": "您要几瓶？"},
                                       "normalized_text": "拿点水"}))
        self.assertEqual("您要几瓶？", ev[0]["headline"])

    def test_failed_carries_error_as_note(self):
        ev = voice_events(parse_voice({"state": "failed", "error": "ASR 超时"}))
        self.assertEqual("ASR 超时", ev[0]["note"])

    def test_parsing_with_text_listens(self):
        ev = voice_events(parse_voice({"state": "parsing", "normalized_text": "你好"}))
        self.assertEqual("listening", ev[0]["scene"])

    def test_idle_without_text_does_nothing(self):
        self.assertEqual([], voice_events(parse_voice({"state": "idle"})))

    def test_confirm_window_answers(self):
        cases = {"对": "confirmed", "不要": "mismatch", "拿错了": "mismatch",
                 "少给了一瓶": "miss"}
        for text, etype in cases.items():
            ev = voice_events(parse_voice({"state": "ready", "normalized_text": text}),
                              confirm_open=True)
            self.assertEqual(etype, ev[0]["type"], text)

    def test_miss_names_the_item_when_recognised(self):
        ev = voice_events(parse_voice({"normalized_text": "漏拿了纪念品"}),
                          confirm_open=True)[0]
        self.assertEqual("souvenir", ev["item_id"])

    def test_unrecognized_answer_falls_through(self):
        # 窗口开着但答的是新需求：按理解状态走，宁可重新复述也不静默
        ev = voice_events(parse_voice({"state": "clarifying", "normalized_text": "那个",
                                       "clarification": "您说哪一款？"}),
                          confirm_open=True)
        self.assertEqual("clarify", ev[0]["scene"])

    def test_feedback_window_only_takes_miss_and_wrong(self):
        # 交货后说「对」不算第二次确认；说漏拿才走困惑分支
        self.assertEqual([], voice_events(parse_voice({"normalized_text": "对"}),
                                          feedback=True))
        self.assertEqual("miss", voice_events(parse_voice({"normalized_text": "少拿了一瓶"}),
                                              feedback=True)[0]["type"])
        self.assertEqual([], voice_events(parse_voice({"normalized_text": "不要"}),
                                          feedback=True))


class TestNormVision(unittest.TestCase):
    def test_locator_shape(self):
        v = norm_vision(UNIQUE)
        self.assertEqual(("unique", 2, "雪碧", "sprite"),
                         (v["status"], v["card_id"], v["card_name"], v["item_id"]))
        self.assertEqual([713, 402], v["evidence"]["tip_px"])

    def test_csv_chinese_keys(self):
        v = norm_vision({"状态": "unique", "判定": "芬达", "指尖x": "700",
                         "距卡心": "23", "说明": "最近卡心"})
        self.assertEqual(("unique", "芬达", "fanta", "最近卡心"),
                         (v["status"], v["card_name"], v["item_id"], v["reason"]))

    def test_status_synonyms(self):
        self.assertEqual("unique", norm_status("ok"))
        self.assertEqual("unknown", norm_status("no_point"))
        self.assertEqual("unknown", norm_status("unknown"))

    def test_unrecognized_status_is_error_not_empty(self):
        # 接口没按约定回话 = 故障，绝不能翻成「这里没有物品」
        self.assertEqual("error", norm_status("timeout"))
        self.assertEqual("error", norm_status(None))

    def test_unique_without_target_is_error(self):
        v = norm_vision({"status": "unique"})
        self.assertEqual("error", v["status"])
        self.assertIn("没给目标", v["reason"])

    def test_non_dict(self):
        self.assertEqual("error", norm_vision("雪碧")["status"])

    def test_slot_and_items(self):
        self.assertEqual("S2", slot_for(2))
        self.assertEqual("S1", slot_for("1", {1: "S1"}))
        self.assertIsNone(slot_for(None))
        items = order_items([{"item_id": "unknown_sku", "display_name": "钥匙扣",
                              "quantity": 3}])
        self.assertEqual("unknown_sku", items[0]["item_id"])
        self.assertEqual("钥匙扣", items[0]["label"])

    def test_order_items_falls_back_to_vision(self):
        items = order_items([], vision=norm_vision(UNIQUE), slot_map={2: "S9"})
        self.assertEqual([{"item_id": "sprite", "label": "雪碧", "quantity": 1,
                           "stock": "unknown", "source_id": "S9"}], items)


class TestTailJson(unittest.TestCase):
    def test_single_line(self):
        out = _tail_json('{"status": "error", "reason": "读图失败"}')
        self.assertEqual("error", out["status"])

    def test_progress_then_pretty_json(self):
        stdout = "校准完成：\n  #1 雪碧 面积=9024px\n{\n  \"hand\": {\"found\": true},\n  \"status\": \"unique\"\n}\n"
        out = _tail_json(stdout)
        self.assertEqual("unique", out["status"])
        self.assertNotIn("found", out)  # 取的是最外层，不是嵌进去的那个 hand

    def test_no_json(self):
        self.assertIsNone(_tail_json("Traceback...\n"))


class TestVisionFiles(unittest.TestCase):
    def test_report_csv(self):
        rows = read_vision_file(REPORT_CSV)
        self.assertEqual(24, len(rows))
        self.assertIn(rows[0]["status"], ("unique", "unknown"))
        self.assertEqual("雪碧", rows[0]["card_name"])
        self.assertEqual("sprite", rows[0]["item_id"])
        self.assertEqual("test1.jpg", rows[0]["file"])
        self.assertEqual(23, len([r for r in rows if r["status"] == "unique"]))

    def test_unknown_rows_have_no_target(self):
        rows = read_vision_file(REPORT_CSV)
        for row in rows:
            if row["status"] != "unique":
                self.assertEqual("", row["card_name"])

    def test_json_shapes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            single = os.path.join(tmp, "one.json")
            with open(single, "w", encoding="utf-8") as fh:
                json.dump(UNIQUE, fh)
            self.assertEqual(1, len(read_vision_file(single)))
            wrapped = os.path.join(tmp, "many.json")
            with open(wrapped, "w", encoding="utf-8") as fh:
                json.dump({"results": [UNIQUE, {"status": "unknown"}]}, fh)
            rows = read_vision_file(wrapped)
            self.assertEqual(["unique", "unknown"], [r["status"] for r in rows])
            with self.assertRaises(ValueError):
                bad = os.path.join(tmp, "x.txt")
                open(bad, "w").close()
                read_vision_file(bad)
            with self.assertRaises(IOError):
                read_vision_file(os.path.join(tmp, "nope.json"))


class TestRunLocator(unittest.TestCase):
    def test_missing_frame_reports_error_not_empty(self):
        result = run_locator("/tmp/绝对不存在的帧.jpg")
        self.assertEqual("error", result["status"])
        self.assertTrue(result["reason"])

    def test_vision_events_from_failure_scene(self):
        ev = vision_events(norm_vision(run_locator("/tmp/绝对不存在的帧.jpg")))
        self.assertEqual("camera_fault", ev[0]["scene"])


class TestVisionEvents(unittest.TestCase):
    def test_unique_announces_and_waits(self):
        # 语音没在等指认时，视觉只报「看清了」，不擅自改订单
        ev = vision_events(norm_vision(UNIQUE))
        self.assertEqual(["scene"], [e["type"] for e in ev])
        self.assertEqual("pointed", ev[0]["scene"])
        self.assertIn("雪碧", ev[0]["headline"])

    def test_unique_builds_order_when_voice_is_waiting(self):
        ev = vision_events(norm_vision(UNIQUE), quantity=2, build_order=True)
        self.assertEqual(["scene", "order_updated"], [e["type"] for e in ev])
        self.assertEqual("S2", ev[1]["items"][0]["source_id"])
        self.assertEqual(2, ev[1]["items"][0]["quantity"])

    def test_conflict_asks_again(self):
        # 嘴上说纪念品，手指点在饮料卡上：不替用户改需求
        ev = vision_events(norm_vision(UNIQUE), pending_item="souvenir")
        self.assertEqual("wrong", ev[0]["scene"])
        self.assertIn("纪念品", ev[0]["reason"])

    def test_four_statuses_each_have_a_scene(self):
        for status, scene in scenes.VISION_SCENES.items():
            if status == "unique":
                continue
            payload = {"status": status, "target_name": "雪碧", "reason": "接口理由"}
            if status == "ambiguous":
                payload["candidates"] = [1, 2]
            ev = vision_events(norm_vision(payload))
            self.assertEqual(scene, ev[0]["scene"], status)
            self.assertEqual("接口理由", ev[0]["reason"])

    def test_ambiguous_lists_candidates(self):
        ev = vision_events(norm_vision({"status": "ambiguous", "candidates": [1, 2]}))
        self.assertIn("1、2", ev[0]["note"])

    def test_unknown_never_guesses(self):
        ev = vision_events(norm_vision({"status": "unknown", "target_name": "雪碧"}))
        self.assertEqual("no_point", ev[0]["scene"])
        self.assertNotIn("order_updated", [e["type"] for e in ev])


class TestAutoLink(unittest.TestCase):
    def setUp(self):
        self.m = machine()
        self.lk = AutoLink(self.m, now_ms=lambda: 1000)

    def vision(self, payload):
        result = self.lk.feed_vision(payload)
        snap = self.m.snapshot()
        if snap["presentation_pending"]:
            self.m.apply({"type": "presented", **{k: snap[k] for k in
                          ("session_id", "order_version", "confirmation_id")}})
        return result

    def binding(self):
        snap = self.m.snapshot()
        return {k: snap[k] for k in ("session_id", "order_version", "confirmation_id")}

    def snap(self):
        return self.m.snapshot()

    def test_full_flow_is_screen_only(self):
        self.lk.feed_voice({"state": "parsing", "normalized_text": "你好"})
        self.assertEqual(("listening", "guest"), (self.snap()["scene"], self.snap()["state"]))
        self.lk.feed_voice(WAITING)
        self.assertEqual("waiting_vision", self.snap()["scene"])
        self.assertEqual(2, self.lk.pending["quantity"])
        self.vision(UNIQUE)
        s = self.snap()
        self.assertEqual(("confirm", "confirm"), (s["scene"], s["state"]))
        self.assertTrue(s["confirm_open"], "复述上屏就该开确认窗口")
        self.assertEqual("S2", s["items"][0]["source_id"])
        self.lk.feed_voice(READY)
        self.assertEqual(1, len(self.snap()["items"]))

    def test_one_confirmation_only(self):
        self.lk.feed_voice(WAITING)
        self.vision(UNIQUE)
        first = self.lk.feed_voice({"state": "ready", "normalized_text": "对", **self.binding(),
                                    "turn_id": "t1"})
        self.assertEqual("executing", self.snap()["state"])
        self.assertFalse(self.snap()["confirm_open"])
        # 再点头一次：确认阶段只有一次，这句连事件都不会生成，屏幕不动
        second = self.lk.feed_voice({"state": "ready", "normalized_text": "对", **self.binding(),
                                     "turn_id": "t9"})
        self.assertEqual("no_change", second["skipped"])
        self.assertEqual([], second["applied"])
        self.assertEqual("executing", self.snap()["state"])
        self.assertEqual("confirmed", first["applied"][0]["type"])

    def test_miss_switches_to_confused_and_reasks(self):
        self.lk.feed_voice(WAITING)
        self.vision(UNIQUE)
        self.lk.feed_voice({"state": "ready", "normalized_text": "对", **self.binding(), "turn_id": "t1"})
        self.lk.feed_voice({"state": "ready", "normalized_text": "好像漏拿了一瓶",
                            "turn_id": "t2"})
        s = self.snap()
        self.assertEqual(("miss", "error", "O_o"), (s["scene"], s["state"], s["expression"]))
        self.assertEqual(scenes.REASK, s["headline"])

    def test_wrong_answer_uses_same_line(self):
        self.lk.feed_voice(WAITING)
        self.vision(UNIQUE)
        self.lk.feed_voice({"state": "ready", "normalized_text": "拿错了", "turn_id": "t1"})
        s = self.snap()
        self.assertEqual(("wrong", "O_o", scenes.REASK),
                         (s["scene"], s["expression"], s["headline"]))

    def test_duplicate_snapshot_applied_once(self):
        first = self.lk.feed_voice(WAITING)
        again = self.lk.feed_voice(WAITING)
        self.assertIsNone(first["skipped"])
        self.assertEqual("duplicate", again["skipped"])

    def test_repeated_vision_frame_is_deduped(self):
        self.lk.feed_voice(WAITING)
        self.assertEqual(2, len(self.vision(UNIQUE)["applied"]))
        self.assertEqual("duplicate", self.vision(UNIQUE)["skipped"])

    def test_vision_without_waiting_voice_keeps_order(self):
        self.lk.feed_voice({"state": "parsing", "normalized_text": "你好"})
        self.vision(UNIQUE)
        self.assertEqual("pointed", self.snap()["scene"])
        self.assertEqual([], self.snap()["items"])

    def test_vision_conflict_blocks_order(self):
        self.lk.feed_voice(dict(WAITING, normalized_text="拿一个纪念品",
                                changes=[{"quantity": 1, "reference": {"name": "纪念品"}}]))
        out = self.vision(UNIQUE)
        self.assertEqual(["scene"], [e["type"] for e in out["events"]])
        self.assertEqual("wrong", self.snap()["scene"])

    def test_vision_error_never_shows_no_item(self):
        out = self.vision({"status": "error", "reason": "相机掉线"})
        self.assertEqual("camera_fault", self.snap()["scene"])
        self.assertEqual("O_o", self.snap()["expression"])
        self.assertNotIn("没有物品", json.dumps(self.snap(), ensure_ascii=False))
        self.assertEqual(1, len(out["applied"]))

    def test_source_id_merged_from_vision_into_ready_order(self):
        self.lk.feed_voice(WAITING)
        self.vision(UNIQUE)
        self.lk.feed_voice(READY)
        self.assertEqual("S2", self.snap()["items"][0]["source_id"])

    def test_camera_file_feeds_last_rows(self):
        out = self.lk.feed_vision_file(REPORT_CSV, limit=1)
        self.assertEqual(1, out["count"])
        self.assertIn(self.snap()["scene"], ("pointed", "no_point"))

    def test_vision_conflicts_with_list_on_screen(self):
        # 屏上已经是纪念品，视觉却指在饮料卡上：不静默换需求，回去问
        self.m.apply({"type": "order_updated", "items": [
            {"item_id": "souvenir", "label": "纪念品", "quantity": 1}]})
        out = self.vision(UNIQUE)
        self.assertEqual("wrong", self.snap()["scene"])
        self.assertEqual("O_o", self.snap()["expression"])
        self.assertEqual(scenes.REASK, self.snap()["headline"])
        self.assertEqual(1, len(out["applied"]))

    def test_different_brands_are_a_conflict(self):
        # 可乐与雪碧是不同物料，不应因同属饮料而交换。
        self.m.apply({"type": "order_updated", "items": [
            {"item_id": "coke", "label": "可口可乐", "quantity": 2}]})
        self.vision(UNIQUE)
        self.assertEqual("wrong", self.snap()["scene"])

    def test_journal_and_describe(self):
        from zhike.orchestration.links import describe
        res = self.lk.feed_voice(WAITING)
        self.assertEqual(1, len(self.lk.journal))
        self.assertIn("waiting_vision", describe(res))
        self.assertIn("duplicate", describe(self.lk.feed_voice(WAITING)))

    def test_reset_clears_link_memory(self):
        self.lk.feed_voice(WAITING)
        self.vision(UNIQUE)
        self.lk.reset()
        self.assertEqual({}, self.lk.pending)
        self.assertIsNone(self.lk.last_result)
        self.assertEqual("idle", self.snap()["state"])
        # 复位后同一份 WAITING 又能上屏
        self.assertIsNone(self.lk.feed_voice(WAITING)["skipped"])

    def test_manual_expression_survives_auto_switch(self):
        # 表情被 agent 接管后，自动切换只改状态与文字，不抢脸
        self.m.apply({"type": "set_expression", "expression": "(-.-)zzZ"})
        self.lk.feed_voice(WAITING)
        self.assertEqual("(-.-)zzZ", self.snap()["expression"])
        self.assertEqual("waiting_vision", self.snap()["scene"])
        self.m.apply({"type": "auto_expression"})
        self.assertEqual(scenes.SCENES["waiting_vision"]["face"], self.snap()["expression"])

    def test_manual_text_survives_auto_switch(self):
        self.m.apply({"type": "set_text", "headline": "正在调试"})
        self.lk.feed_voice(WAITING)
        self.assertEqual("正在调试", self.snap()["headline"])
        self.assertEqual(scenes.SCENES["waiting_vision"]["headline"],
                         self.snap()["headline_auto"])


class TestLinkHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FaceServer(port=0)
        cls.srv.start()
        cls.base = cls.srv.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def setUp(self):
        self.srv.link.reset()

    def _post(self, path, payload):
        req = urllib.request.Request(self.base + path,
                                     data=json.dumps(payload, ensure_ascii=False).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def _get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_voice_and_vision_endpoints(self):
        status, body = self._post("/api/voice", WAITING)
        self.assertEqual(200, status)
        self.assertEqual("waiting_vision", body["state"]["scene"])
        status, body = self._post("/api/vision", UNIQUE)
        self.assertEqual(200, status)
        self.assertEqual("confirm", body["state"]["scene"])
        self.assertFalse(body["state"]["confirm_open"])
        binding = {k: body["state"][k] for k in ("session_id", "order_version", "confirmation_id")}
        _, shown = self._post("/api/event", {"type": "presented", **binding})
        self.assertTrue(shown["state"]["confirm_open"])

    def test_bare_text_is_accepted_as_transcript(self):
        status, body = self._post("/api/voice", {"normalized_text": "你好呀"})
        self.assertEqual(200, status)
        self.assertEqual("listening", body["state"]["scene"])

    def test_link_endpoint_reports_state(self):
        self._post("/api/voice", WAITING)
        status, body = self._get("/api/link")
        self.assertEqual(200, status)
        self.assertTrue(body["enabled"])
        self.assertEqual(2, body["pending"]["quantity"])
        self.assertIsNone(body["last_vision"])

    def test_vision_file_within_vision_dir(self):
        status, body = self._post("/api/vision/file",
                                  {"path": "results-final/report.csv", "limit": 1})
        self.assertEqual(200, status)
        self.assertEqual(1, body["result"]["count"])

    def test_vision_file_outside_dir_rejected(self):
        for path in ("../../zhike/orchestration/state.py", "/etc/passwd"):
            status, body = self._post("/api/vision/file", {"path": path})
            self.assertEqual(400, status, path)
            self.assertIn("vision-test-data", body["error"])

    def test_missing_file_is_400(self):
        status, body = self._post("/api/vision/file", {"path": "results-final/nope.csv"})
        self.assertEqual(400, status)


if __name__ == "__main__":
    unittest.main()
