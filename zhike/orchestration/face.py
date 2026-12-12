"""在指定的外接小屏上开一个 800×800 的黑底界面窗口。

只用系统自带的 GTK3 + WebKit2GI（本机无需 pip、无需 sudo）：

    python3 -m zhike.orchestration.face                # 起服务 + 开屏
    python3 -m zhike.orchestration.face --serve-only   # 只起服务，自己开浏览器
    python3 -m zhike.orchestration.face --list         # 列出所有屏幕

没装 WebKit 的环境可以退回到任意浏览器：页面本身按 800×800 设计，
在本机笔记本屏上打开也能直接看效果。
"""

import argparse
import sys

DEFAULT_PORT = 8770
TARGET = (800, 800)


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


def pick_monitors(monitors, want_index=None, want_size=None):
    """按优先级挑屏：显式序号 > 显式尺寸 > 800×800 > 面积最小的非主屏 > 主屏。"""
    if want_index is not None:
        return [m for m in monitors if m["index"] == want_index]
    if want_size:
        w, h = want_size
        exact = [m for m in monitors if (m["width"], m["height"]) == (w, h)]
        if exact:
            return exact
    ordered = sorted(monitors, key=lambda m: m["width"] * m["height"])
    small = [m for m in ordered if (m["width"], m["height"]) == TARGET]
    if small:
        return small
    others = [m for m in ordered if m["index"] != 0]
    return others or ordered


def build_window(Gtk, Gdk, WebKit2, url, monitor):
    win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
    win.set_title("知客前台屏")
    win.set_decorated(False)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_keep_above(True)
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
    if g:
        # show_all 之后再定位，避免被 WM 的初始摆放覆盖
        win.move(g[2], g[3])
        win.resize(g[0], g[1])
    return win, view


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

    target = (pick_monitors(monitors, args.monitor, want_size) or [None])[0]
    if target is None:
        print("没找到可用屏幕，改用主屏。", flush=True)
    else:
        print("上屏：%s %dx%d+%d+%d"
              % (target["model"], target["width"], target["height"],
                 target["x"], target["y"]), flush=True)

    win, view = build_window(Gtk, Gdk, WebKit2, srv.url, target)

    def reposition():
        if target:
            win.move(target["x"], target["y"])
            win.resize(target["width"], target["height"])
        return False

    # WM 可能在 show_all 之后重新摆放一次，一秒后按目标屏几何校正
    GLib.timeout_add(1000, reposition)
    win.connect("destroy", lambda *_: Gtk.main_quit())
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
