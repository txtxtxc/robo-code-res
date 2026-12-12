"""窗口位置自检单测：屏列表挑选、贴屏判定、以及「绝不挪进用户内屏」这条硬规则。

    python3 -m unittest discover -s tests/orchestration -t tests/orchestration

复现的是真机踩到的坑：mutter 在窗口映射完成后又居中摆放一次，
800×800 的界面落到 2560×1600 内屏正中（880,400），客户屏上只剩壁纸。
"""

import sys
import unittest

sys.path.insert(0, ".")

from zhike.orchestration.face import (aligned, decide_placement,  # noqa: E402
                                       pin_to_monitor, resolve_target, TARGET)
from zhike.orchestration.server import FaceServer  # noqa: E402

EDP = {"index": 0, "model": "eDP-1", "width": 2560, "height": 1600, "x": 0, "y": 0}
HDMI = {"index": 1, "model": "HDMI-1-0", "width": 800, "height": 800, "x": 2560, "y": 0}
MONITORS = [EDP, HDMI]
# 窗口铺满外接屏
ON_HDMI = {"x": 2560, "y": 0, "width": 800, "height": 800}
# 事故现场：被 WM 居中到笔记本内屏
ON_EDP = {"x": 880, "y": 400, "width": 800, "height": 800}


class TestResolveTarget(unittest.TestCase):
    def test_prefers_the_800_screen(self):
        mon, status = resolve_target(MONITORS)
        self.assertEqual((mon["model"], status), ("HDMI-1-0", "target"))

    def test_explicit_index_wins(self):
        mon, status = resolve_target(MONITORS, want_index=0)
        self.assertEqual((mon["model"], status), ("eDP-1", "explicit"))

    def test_explicit_index_missing(self):
        mon, status = resolve_target(MONITORS, want_index=7)
        self.assertIsNone(mon)
        self.assertEqual(status, "index-missing")

    def test_explicit_size(self):
        mon, status = resolve_target(MONITORS, want_size=(2560, 1600))
        self.assertEqual((mon["model"], status), ("eDP-1", "size"))

    def test_size_falls_back_to_target_screen(self):
        # 点名的尺寸不存在时，仍优先 800×800，而不是随手抓主屏
        mon, status = resolve_target(MONITORS, want_size=(1024, 768))
        self.assertEqual((mon["model"], status), ("HDMI-1-0", "target"))

    def test_other_screen_before_primary(self):
        big = {"index": 2, "model": "DP-1", "width": 1920, "height": 1080, "x": 0, "y": 0}
        mon, status = resolve_target([EDP, big])
        self.assertEqual((mon["model"], status), ("DP-1", "fallback-other"))

    def test_primary_only_is_flagged(self):
        mon, status = resolve_target([EDP])
        self.assertEqual((mon["model"], status), ("eDP-1", "fallback-primary"))

    def test_empty(self):
        self.assertEqual(resolve_target([]), (None, "none"))

    def test_target_constant(self):
        self.assertEqual(TARGET, (800, 800))


class TestAligned(unittest.TestCase):
    def test_exact(self):
        self.assertTrue(aligned(ON_HDMI, HDMI))

    def test_within_tolerance(self):
        self.assertTrue(aligned(dict(ON_HDMI, x=2561), HDMI))
        self.assertTrue(aligned(dict(ON_HDMI, height=799), HDMI))

    def test_out_of_tolerance(self):
        self.assertFalse(aligned(dict(ON_HDMI, x=2555), HDMI))
        self.assertFalse(aligned(ON_EDP, HDMI))

    def test_missing_inputs(self):
        self.assertFalse(aligned(None, HDMI))
        self.assertFalse(aligned(ON_HDMI, None))


class TestDecidePlacement(unittest.TestCase):
    def test_ok_when_still_pinned(self):
        d = decide_placement(MONITORS, HDMI, ON_HDMI)
        self.assertEqual(d["status"], "ok")
        self.assertIsNone(d["move"])
        self.assertIs(d["target"], HDMI)

    def test_repin_after_wm_centers_on_laptop(self):
        """事故现场：窗口被挪到内屏正中，必须回外接屏而不是就地认了。"""
        d = decide_placement(MONITORS, HDMI, ON_EDP)
        self.assertEqual(d["status"], "repin")
        self.assertEqual(d["move"], (2560, 0, 800, 800))
        self.assertIn("880", d["detail"])

    def test_repin_when_only_size_drifted(self):
        d = decide_placement(MONITORS, HDMI, dict(ON_HDMI, width=1024, height=1024))
        self.assertEqual((d["status"], d["move"]), ("repin", (2560, 0, 800, 800)))

    def test_first_placement(self):
        d = decide_placement(MONITORS, None, ON_EDP)
        self.assertEqual(d["status"], "retarget")
        self.assertEqual(d["target"]["model"], "HDMI-1-0")

    def test_retarget_when_external_screen_appears(self):
        """先在主屏兜底开着，外接屏一插上来就该自动搬走。"""
        d = decide_placement(MONITORS, EDP, {"x": 0, "y": 0, "width": 2560, "height": 1600})
        self.assertEqual(d["status"], "retarget")
        self.assertEqual(d["move"], (2560, 0, 800, 800))

    def test_remode_when_geometry_changed(self):
        moved = dict(HDMI, x=1792, y=0)
        d = decide_placement([EDP, moved], HDMI, ON_HDMI)
        self.assertEqual(d["status"], "remode")
        self.assertEqual(d["move"], (1792, 0, 800, 800))

    def test_monitor_gone_never_moves_into_primary(self):
        """外接屏掉线：宁可原地不动，也绝不把客户界面搬到用户笔记本上。"""
        d = decide_placement([EDP], HDMI, ON_HDMI)
        self.assertEqual(d["status"], "monitor-gone")
        self.assertIsNone(d["move"])
        self.assertEqual(d["target"], HDMI)

    def test_monitor_gone_keeps_last_target_for_reconnect(self):
        d = decide_placement([EDP], HDMI, ON_HDMI)
        self.assertEqual(d["target"]["model"], "HDMI-1-0")
        # 屏回来了，下一轮立刻按原目标纠正
        back = decide_placement(MONITORS, d["target"], ON_EDP)
        self.assertEqual(back["status"], "repin")

    def test_no_monitor_at_all(self):
        d = decide_placement([], HDMI, ON_HDMI)
        self.assertEqual((d["status"], d["move"]), ("no-monitor", None))

    def test_explicit_index_may_use_primary(self):
        """--monitor 0 是用户点名要的，自检就该把它按回主屏，不算「闯内屏」。"""
        d = decide_placement([EDP], HDMI, ON_HDMI, want_index=0)
        self.assertEqual(d["status"], "retarget")
        self.assertEqual(d["move"], (0, 0, 2560, 1600))

    def test_explicit_size_followed(self):
        d = decide_placement(MONITORS, HDMI, ON_EDP, want_size=(2560, 1600))
        self.assertEqual(d["status"], "retarget")
        self.assertEqual(d["target"]["model"], "eDP-1")

    def test_unknown_window_geometry_still_repins(self):
        d = decide_placement(MONITORS, HDMI, None)
        self.assertEqual(d["status"], "repin")


class FakeWindow:
    """只记录调用的替身窗口，够测 pin_to_monitor 的两条支路。"""

    def __init__(self, fullscreen_ok=True):
        self.calls = []
        self.fullscreen_ok = fullscreen_ok

    def get_screen(self):
        return "screen-0"

    def fullscreen_on_monitor(self, screen, index):
        self.calls.append(("fullscreen", screen, index))
        if not self.fullscreen_ok:
            raise AttributeError("type object 'Window' has no attribute ...")

    def move(self, x, y):
        self.calls.append(("move", x, y))

    def resize(self, w, h):
        self.calls.append(("resize", w, h))


class TestPinToMonitor(unittest.TestCase):
    def test_fullscreen_is_preferred(self):
        win = FakeWindow()
        self.assertEqual(pin_to_monitor(win, HDMI), "fullscreen")
        self.assertEqual(win.calls, [("fullscreen", "screen-0", 1)])
        # 整屏模式下不该再发 move/resize——那正是把窗口甩回内屏的诱因
        self.assertFalse([c for c in win.calls if c[0] in ("move", "resize")])

    def test_falls_back_to_geometry(self):
        win = FakeWindow(fullscreen_ok=False)
        self.assertEqual(pin_to_monitor(win, HDMI), "geometry")
        self.assertIn(("move", 2560, 0), win.calls)
        self.assertIn(("resize", 800, 800), win.calls)

    def test_index_override(self):
        win = FakeWindow()
        pin_to_monitor(win, HDMI, index=0)
        self.assertEqual(win.calls[0], ("fullscreen", "screen-0", 0))


class TestPlacementTelemetry(unittest.TestCase):
    def test_store_and_snapshot(self):
        from zhike.orchestration.state import FaceState

        st = FaceState(now_ms=lambda: 1234)
        self.assertIsNone(st.snapshot()["placement"])
        self.assertTrue(st.set_placement({"status": "ok", "checks": 1}))
        snap = st.snapshot()
        self.assertEqual(snap["placement"]["status"], "ok")
        self.assertEqual(snap["placement"]["checked_ms"], 1234)

    def test_rejects_non_dict(self):
        from zhike.orchestration.state import FaceState

        st = FaceState()
        self.assertFalse(st.set_placement(None))
        self.assertFalse(st.set_placement("ok"))
        self.assertIsNone(st.snapshot()["placement"])

    def test_does_not_notify_subscribers(self):
        """遥测不该让 800×800 屏每分钟重绘一次。"""
        import queue
        from zhike.orchestration.state import FaceState

        st = FaceState()
        q, unsub = st.subscribe()
        q.get(timeout=1)                      # 订阅时先推的那一份快照
        st.set_placement({"status": "ok", "checks": 2})
        self.assertRaises(queue.Empty, q.get, False, 0.05)
        unsub()

    def test_probe_roundtrip(self):
        from zhike.orchestration.state import FaceState

        st = FaceState()
        self.assertIsNone(st.placement_probe())
        st.set_placement_probe(lambda: True)
        self.assertTrue(callable(st.placement_probe()))
        st.set_placement_probe("not callable")
        self.assertIsNone(st.placement_probe())


class TestPlacementHttp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FaceServer(port=0)
        cls.srv.start()
        cls.base = cls.srv.url.rstrip("/")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()

    def tearDown(self):
        self.srv.machine.set_placement_probe(None)
        self.srv.machine.placement = None

    def _req(self, method, path, payload=None):
        import json
        import urllib.error
        import urllib.request

        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_get_without_data(self):
        status, body = self._req("GET", "/api/placement")
        self.assertEqual(status, 200)
        self.assertIsNone(body["placement"])

    def test_post_without_window_is_503(self):
        status, body = self._req("POST", "/api/placement", {})
        self.assertEqual(status, 503)
        self.assertIn("位置自检", body["error"])

    def test_post_triggers_probe_and_returns_fresh(self):
        machine = self.srv.machine
        box = {"n": 0}

        def probe():
            box["n"] += 1
            machine.set_placement({"status": "repin", "checks": box["n"],
                                   "detail": "挪回 HDMI-1-0", "target": "HDMI-1-0 800x800+2560+0",
                                   "window": ON_EDP})

        machine.set_placement_probe(probe)
        status, body = self._req("POST", "/api/placement", {})
        self.assertEqual(status, 200)
        self.assertTrue(body["fresh"])
        self.assertEqual(body["placement"]["status"], "repin")
        self.assertEqual(box["n"], 1)

    def test_bad_timeout_still_works(self):
        machine = self.srv.machine
        machine.set_placement_probe(lambda: machine.set_placement(
            {"status": "ok", "checks": 9}))
        status, body = self._req("POST", "/api/placement", {"timeout": "soon"})
        self.assertEqual(status, 200)
        self.assertEqual(body["placement"]["status"], "ok")

    def test_state_carries_placement(self):
        self.srv.machine.set_placement({"status": "monitor-gone", "checks": 3})
        status, body = self._req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(body["placement"]["status"], "monitor-gone")


if __name__ == "__main__":
    unittest.main()
