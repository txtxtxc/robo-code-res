"""在指定的外接小屏上开一个 800×800 的黑底界面窗口，并周期性自检它有没有跑掉。

只用系统自带的 GTK3 + WebKit2GI（本机无需 pip、无需 sudo）：

    python3 -m zhike.orchestration.face                # 起服务 + 开屏 + 每 60s 自检
    python3 -m zhike.orchestration.face --serve-only   # 只起服务，自己开浏览器
    python3 -m zhike.orchestration.face --list         # 列出所有屏幕
    python3 -m zhike.orchestration.face --check-interval 15   # 改自检周期
    python3 -m zhike.orchestration.face --no-watchdog  # 关掉自检

窗口会跑到笔记本内屏上是实测踩过的坑：GNOME/mutter 在新窗口映射完成之后
还会再居中摆放一次，把我们启动时的一次性定位覆盖掉（800×800 落在 880,400
正好是 2560×1600 内屏的正中），`keep_above` 又让它盖住用户自己的页面。
所以先用 `fullscreen_on_monitor` 把画面整屏钉在目标屏（合成器接管摆放、
不再参与居中，这个模式下也不设 keep_above），再补三层保险：
「映射后立即纠正 + 被 WM 挪动时即时纠正 + 每 60s 兜底巡检」。

没装 WebKit 的环境可以退回到任意浏览器：页面本身按 800×800 设计，
在本机笔记本屏上打开也能直接看效果。
"""

import argparse
import sys
import time

DEFAULT_PORT = 8770
TARGET = (800, 800)
CHECK_INTERVAL = 60   # 兜底巡检周期（秒）
TOLERANCE = 2         # 位置/尺寸容忍，避免亚像素抖动反复挪窗
FIGHT_COOLDOWN = 0.5  # 两次即时纠正之间的最小间隔（秒）
FIGHT_LIMIT = 6       # 连续纠正无效就停手，等下一轮巡检


def _import_ui():
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gtk, Gdk, GLib
    from gi.repository import WebKit2

    return Gtk, Gdk, GLib, WebKit2


def list_monitors(Gdk):
    disp = Gdk.Display.get_default()
    out = []
    for i in range(disp.get_n_monitors()):
        mon = disp.get_monitor(i)
        if mon is None:
            continue
        g = mon.get_geometry()
        out.append({
            "index": i,
            "model": mon.get_model() or "",
            "width": g.width,
            "height": g.height,
            "x": g.x,
            "y": g.y,
        })
    return out


def resolve_target(monitors, want_index=None, want_size=None):
    """返回 (目标屏, 判定说明)。优先级：显式序号 > 显式尺寸 > 800×800 > 其他非主屏。

    主屏（笔记本内屏）只在实在没得选时兜底，并标成 `fallback-primary`；
    自检阶段不会把窗口往它上面挪——那块屏是用户自己在用的。
    """
    if not monitors:
        return None, "none"
    if want_index is not None:
        hit = [m for m in monitors if m["index"] == want_index]
        return (hit[0], "explicit") if hit else (None, "index-missing")
    if want_size:
        w, h = want_size
        exact = [m for m in monitors if (m["width"], m["height"]) == (w, h)]
        if exact:
            return exact[0], "size"
    ordered = sorted(monitors, key=lambda m: m["width"] * m["height"])
    small = [m for m in ordered if (m["width"], m["height"]) == TARGET]
    if small:
        return small[0], "target"
    others = [m for m in ordered if m["index"] != 0]
    if others:
        return others[0], "fallback-other"
    return ordered[0], "fallback-primary"


def fmt_geom(m):
    if not m:
        return "未知"
    return "%s %dx%d+%d+%d" % (m.get("model", "?"), m["width"], m["height"], m["x"], m["y"])


def aligned(geom, monitor, tol=TOLERANCE):
    """窗口是否正好铺满目标屏：位置与尺寸都要对上，允许 tol 像素误差。"""
    if not geom or not monitor:
        return False
    return (abs(geom["x"] - monitor["x"]) <= tol
            and abs(geom["y"] - monitor["y"]) <= tol
            and abs(geom["width"] - monitor["width"]) <= tol
            and abs(geom["height"] - monitor["height"]) <= tol)


def decide_placement(monitors, target, win_geom, want_index=None, want_size=None,
                     tol=TOLERANCE):
    """自检判定：要不要把窗口挪回去、挪到哪。纯函数，不碰 GTK，方便离线测。

    返回 `{"status", "target", "move", "detail"}`，`move` 为 `(x, y, w, h)` 或 None。
    状态：`ok / repin / retarget / remode / monitor-gone / no-monitor`。
    """
    fresh, status = resolve_target(monitors, want_index, want_size)
    explicit = want_index is not None or bool(want_size)
    if fresh is None:
        return {"status": "no-monitor", "target": target, "move": None,
                "detail": "读不到可用屏幕，窗口原地不动"}
    if status == "fallback-primary" and target is not None and not explicit:
        # 外接屏掉线：留在原坐标（那块屏此刻本来就不出图），绝不挪进用户的内屏
        return {"status": "monitor-gone", "target": target, "move": None,
                "detail": "%s 不在了，窗口不挪到内屏；接回后下一轮自检自动归位"
                          % target.get("model", "外接屏")}
    box = (fresh["x"], fresh["y"], fresh["width"], fresh["height"])
    if target is None:
        return {"status": "retarget", "target": fresh, "move": box,
                "detail": "首次定位到 %s" % fmt_geom(fresh)}
    if target["index"] != fresh["index"]:
        return {"status": "retarget", "target": fresh, "move": box,
                "detail": "改用 %s（原 %s）" % (fmt_geom(fresh), fmt_geom(target))}
    if (target["x"], target["y"], target["width"], target["height"]) != box:
        return {"status": "remode", "target": fresh, "move": box,
                "detail": "%s 几何变了，按新几何重贴" % fmt_geom(fresh)}
    if aligned(win_geom, fresh, tol):
        return {"status": "ok", "target": fresh, "move": None,
                "detail": "窗口仍铺满 %s" % fresh["model"]}
    return {"status": "repin", "target": fresh, "move": box,
            "detail": "窗口跑到 %s 去了，按目标屏纠正" % _fmt_win(win_geom)}


def _fmt_win(g):
    if not g:
        return "未知位置"
    return "%dx%d+%d+%d" % (g["width"], g["height"], g["x"], g["y"])


def pin_to_monitor(win, monitor, index=None):
    """把窗口钉在指定显示器上，返回用的手段。

    首选 `fullscreen_on_monitor`：合成器会把这块画面整个交给目标屏，
    既不会被居中到笔记本上，也不会盖住用户自己的窗口。
    不支持（老绑定 / 平铺 WM 拒绝）时回落到 move + resize，靠自检兜底。
    """
    idx = monitor["index"] if index is None else index
    try:
        win.fullscreen_on_monitor(win.get_screen(), idx)
        return "fullscreen"
    except Exception:
        win.move(monitor["x"], monitor["y"])
        win.resize(monitor["width"], monitor["height"])
        return "geometry"


def build_window(Gtk, Gdk, WebKit2, url, monitor):
    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_title("知客前台屏")
    win.set_decorated(False)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_resizable(False)

    view = WebKit2.WebView()
    settings = view.get_settings()
    settings.set_property("enable-developer-extras", False)
    settings.set_property("enable-write-console-messages-to-stdout", True)
    view.load_uri(url)
    win.add(view)

    g = (monitor["width"], monitor["height"], monitor["x"], monitor["y"]) if monitor else None
    if g:
        win.set_default_size(g[0], g[1])
        win.set_size_request(g[0], g[1])
    win.show_all()
    mode = "none"
    if monitor:
        mode = pin_to_monitor(win, monitor)
        if mode == "geometry":
            # 只有回落到几何定位时才 keep_above。整屏模式天然就在目标屏最上层，
            # 而 keep_above 的窗口一旦被 WM 挪到内屏，会直接盖住用户自己的页面。
            win.set_keep_above(True)
    return win, view, mode


def _wait_forever(srv):
    print("保持运行中，Ctrl-C 退出。", flush=True)
    try:
        import time
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        srv.stop()


def main(argv=None):
    ap = argparse.ArgumentParser(description="知客前台屏 · 800×800 界面宿主")
    ap.add_argument("--host", default="127.0.0.1", help="监听地址，默认 127.0.0.1")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--monitor", type=int, default=None, help="指定屏幕序号（见 --list）")
    ap.add_argument("--size", default=None, help="按分辨率选屏，如 800x800")
    ap.add_argument("--serve-only", action="store_true", help="不起窗口，只开服务")
    ap.add_argument("--list", action="store_true", help="列出屏幕后退出")
    ap.add_argument("--check-interval", type=int, default=CHECK_INTERVAL, metavar="秒",
                    help="窗口位置自检周期，默认 60；最小 5")
    ap.add_argument("--no-watchdog", action="store_true",
                    help="关掉位置自检（只保留开窗后的一次性纠正）")
    ap.add_argument("--allow-origin", action="append", default=[], metavar="ORIGIN",
                    help="额外允许跨域调用本服务的来源，可重复；回环与 file:// 默认已放行")
    args = ap.parse_args(argv)

    try:
        Gtk, Gdk, GLib, WebKit2 = _import_ui()
    except Exception as exc:
        if args.list:
            print("未能载入 GTK/WebKit：%s" % exc, file=sys.stderr)
            return 1
        Gtk = None
        print("提示：本机未能载入 GTK/WebKit（%s），只启动控制服务。" % exc, flush=True)
    else:
        monitors = list_monitors(Gdk)
        if args.list:
            for m in monitors:
                print("屏 %d  %-14s %dx%d+%d+%d"
                      % (m["index"], m["model"], m["width"], m["height"], m["x"], m["y"]))
            return 0

    from .server import FaceServer

    srv = FaceServer(host=args.host, port=args.port, allow_origins=args.allow_origin)
    srv.start()
    print("控制接口已启动：%s" % srv.url, flush=True)
    print("推事件：python3 -m zhike.orchestration.ctl event visitor_detected", flush=True)

    if args.serve_only or Gtk is None:
        srv.machine.set_placement({"status": "no-window", "checks": 0,
                                   "detail": "未开界面窗口，位置自检不适用"})
        _wait_forever(srv)
        return 0

    want_size = None
    if args.size:
        try:
            w, h = args.size.lower().split("x")
            want_size = (int(w), int(h))
        except ValueError:
            print("--size 格式应为 宽x高，例如 800x800", file=sys.stderr)
            srv.stop()
            return 2

    target, status = resolve_target(monitors, args.monitor, want_size)
    if target is None:
        print("没找到可用屏幕，改用主屏。", flush=True)
    else:
        print("上屏：%s（%s）" % (fmt_geom(target), status), flush=True)
        if status == "fallback-primary":
            print("警告：没找到 800×800 外接屏，窗口先开在主屏上，外接屏一出现就自动搬走。",
                  flush=True)

    win, view, pin_mode = build_window(Gtk, Gdk, WebKit2, srv.url, target)
    print("定位方式：%s" % ("整屏钉在目标屏" if pin_mode == "fullscreen"
                          else "几何定位 + 周期自检" if pin_mode == "geometry"
                          else "未定位"), flush=True)

    pin = {"target": target, "checks": 0, "fight": 0, "last": 0.0, "mode": pin_mode}

    def window_geom():
        try:
            x, y = win.get_position()
            w, h = win.get_size()
            return {"x": int(x), "y": int(y), "width": int(w), "height": int(h)}
        except Exception:
            return None

    def run_check(source):
        """一轮自检：重读屏列表 → 判定 → 必要时把窗口贴回去 → 记进快照。

        返回判定结果本身；GLib 的「是否继续调用」交给下面的 once / every。
        """
        try:
            mons = list_monitors(Gdk)
        except Exception as exc:
            srv.machine.set_placement({"status": "no-monitor", "checks": pin["checks"],
                                       "source": source, "detail": "读屏失败：%s" % exc})
            return None
        wg = window_geom()
        d = decide_placement(mons, pin["target"], wg, args.monitor, want_size)
        moved = False
        if d["move"]:
            x, y, w, h = d["move"]
            moved = True
            if pin["mode"] == "fullscreen":
                # 整屏模式下 move/resize 会被合成器忽略，重发一次「钉在这块屏」才有效
                pin["mode"] = pin_to_monitor(win, d["target"])
            else:
                # 只发缺的那一半：mutter 收到 resize 请求会重新摆放窗口，
                # 先动尺寸、后动位置，最后落点一定是目标屏；位置本来就对时干脆别 resize。
                if (wg is None or abs(wg["width"] - w) > TOLERANCE
                        or abs(wg["height"] - h) > TOLERANCE):
                    win.resize(w, h)
                if wg is None or abs(wg["x"] - x) > TOLERANCE or abs(wg["y"] - y) > TOLERANCE:
                    win.move(x, y)
            pin["last"] = time.monotonic()
        if d["status"] == "ok":
            pin["fight"] = 0
        pin["target"] = d["target"]
        pin["checks"] += 1
        info = {"status": d["status"], "detail": d["detail"], "source": source,
                "checks": pin["checks"], "moved": moved, "interval": args.check_interval,
                "pin_mode": pin["mode"],
                "target": fmt_geom(d["target"]), "window": wg,
                "monitors": [fmt_geom(m) for m in mons],
                "checked_ms": int(time.time() * 1000)}
        srv.machine.set_placement(info)
        if d["status"] != "ok":
            print("[%s] 自检[%s]：%s —— %s"
                  % (time.strftime("%H:%M:%S"), source, d["status"], d["detail"]), flush=True)
        return info

    def once(source):
        """一次性回调。GLib 约定返回 True 会继续调用，idle 里等于死循环烧 CPU。"""
        run_check(source)
        return False

    def every(source):
        """周期巡检回调，返回 True 保持注册。"""
        run_check(source)
        return True

    def on_configure(_widget, event):
        """WM 一挪窗就纠正：mutter 会在映射完成后再居中一次，等不到下一轮巡检。"""
        if pin["fight"] >= FIGHT_LIMIT:
            return False
        if time.monotonic() - pin["last"] < FIGHT_COOLDOWN:
            return False
        g = {"x": int(event.x), "y": int(event.y),
             "width": int(event.width), "height": int(event.height)}
        if aligned(g, pin["target"]):
            pin["fight"] = 0
            return False
        pin["fight"] += 1
        GLib.idle_add(lambda: once("wm-move"))
        return False

    def probe():
        """给 HTTP 侧用的「立即自检」——只能从 GTK 主循环里挪窗，所以走 idle_add。"""
        GLib.idle_add(lambda: once("manual"))
        return True

    srv.machine.set_placement_probe(probe)
    win.connect("configure-event", on_configure)
    win.connect("destroy", lambda *_: Gtk.main_quit())

    # 映射完成后再纠正一次（WM 的居中摆放就在这之后发生），随后进入周期巡检
    GLib.timeout_add(600, lambda: once("startup"))
    GLib.timeout_add(1600, lambda: once("startup"))
    if not args.no_watchdog:
        GLib.timeout_add_seconds(max(5, args.check_interval), lambda: every("timer"))
        print("位置自检已开启：每 %ds 一次，被窗口管理器挪动时即时纠正。"
              % max(5, args.check_interval), flush=True)
    else:
        print("位置自检已关闭（--no-watchdog）。", flush=True)
    print("窗口已打开，Ctrl-C 或关窗退出。", flush=True)
    try:
        Gtk.main()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
