"""屏显控制命令行。

    python3 -m zhike.orchestration.ctl state
    python3 -m zhike.orchestration.ctl watch
    python3 -m zhike.orchestration.ctl event visitor_detected
    python3 -m zhike.orchestration.ctl order "water=2@S2" "souvenir=1@S1"
    python3 -m zhike.orchestration.ctl event mismatch --json '{"reason":"把纪念品认成了宣传资料"}'
    python3 -m zhike.orchestration.ctl expression "(＾ω＾)"   # agent 接管表情
    python3 -m zhike.orchestration.ctl expression            # 交还给 policy 推导
    python3 -m zhike.orchestration.ctl scene waiting_vision  # 按情境整屏切
    python3 -m zhike.orchestration.ctl voice '{"state":"ready","tasks":[...]}'  # 喂语音理解
    python3 -m zhike.orchestration.ctl vision '{"status":"unique","target_name":"雪碧","target_id":2}'
    python3 -m zhike.orchestration.ctl vision --file results-final/report.csv --limit 1
    python3 -m zhike.orchestration.ctl link                  # 联动层现场（pending / 最近判定）
    python3 -m zhike.orchestration.ctl auto          # 自动切换全流程：声音 + 图像返还 + 一次确认
    python3 -m zhike.orchestration.ctl demo          # 跑一遍含纠错分支的完整流程

语言 / 视觉 / 执行模块也可以不走命令行，直接 requests 式地 POST
`/api/event`，或者干脆 import 同一个 FaceState 对象。
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

from .state import OrderLine

DEFAULT_URL = "http://127.0.0.1:8770"


def _confirmation_context(state):
    """Client-side binding; never manufacture context in the server."""
    return {key: state.get(key) for key in ("session_id", "order_version", "confirmation_id")}



def _request(url, method, path, payload=None, timeout=5):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + path, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)}
    except urllib.error.URLError as exc:
        print("连不上 %s：%s\n（先跑 python3 -m zhike.orchestration.face）" % (url, exc.reason),
              file=sys.stderr)
        raise SystemExit(2)


def _show(status, body):
    mark = "✓" if status < 400 else "✗"
    print("%s %s %s" % (mark, status, json.dumps(body, ensure_ascii=False, indent=2)))
    return 0 if status < 400 else 1


def cmd_expression(args):
    payload = {"expression": args.face} if args.face else {"auto": True}
    return _show(*_request(args.url, "POST", "/api/expression", payload))


def cmd_state(args):
    status, body = _request(args.url, "GET", "/api/state")
    if status >= 400:
        return _show(status, body)
    # 只输出裸 JSON，便于 `ctl state | jq` 与脚本消费
    print(json.dumps(body, ensure_ascii=False, indent=2))
    return 0


def cmd_event(args):
    payload = {"type": args.type}
    if args.json:
        try:
            extra = json.loads(args.json)
        except ValueError as exc:
            print("--json 解析失败：%s" % exc, file=sys.stderr)
            return 2
        if not isinstance(extra, dict):
            print("--json 必须是对象", file=sys.stderr)
            return 2
        payload.update(extra)
    payload["type"] = args.type
    if args.type == "confirmed":
        status, state = _request(args.url, "GET", "/api/state")
        if status >= 400:
            return _show(status, state)
        # Preserve any explicitly supplied bindings, including stale ones: the server rejects them.
        payload = {**_confirmation_context(state), **payload}
    return _show(*_request(args.url, "POST", "/api/event", payload))


def cmd_order(args):
    items = [OrderLine.from_any(raw).to_dict() for raw in args.items]
    payload = {"type": "order_updated", "items": items}
    if args.version is not None:
        payload["order_version"] = args.version
    return _show(*_request(args.url, "POST", "/api/event", payload))


def _payload_arg(args):
    """位置参数可以是一句裸文本，也可以是 JSON 对象；`-` 表示从 stdin 读。"""
    raw = args.payload
    if raw == "-":
        raw = sys.stdin.read()
    if not raw or not raw.strip():
        print("要喂一份理解结果（JSON 对象）或一句转写文本", file=sys.stderr)
        return 2, None
    text = raw.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            print("JSON 解析失败：%s" % exc, file=sys.stderr)
            return 2, None
        if not isinstance(data, dict):
            print("必须是 JSON 对象", file=sys.stderr)
            return 2, None
        return 0, data
    return 0, {"normalized_text": text}


def cmd_voice(args):
    code, data = _payload_arg(args)
    if code:
        return code
    return _show(*_request(args.url, "POST", "/api/voice", data))


def cmd_vision(args):
    if args.file:
        body = {"path": args.file}
        if args.limit:
            body["limit"] = args.limit
        if args.turn:
            body["turn_id"] = args.turn
        return _show(*_request(args.url, "POST", "/api/vision/file", body))
    code, data = _payload_arg(args)
    if code:
        return code
    return _show(*_request(args.url, "POST", "/api/vision", data))


def cmd_link(args):
    status, body = _request(args.url, "GET", "/api/link")
    if status >= 400:
        return _show(status, body)
    print(json.dumps(body, ensure_ascii=False, indent=2))
    return 0


def cmd_placement(args):
    method = "POST" if args.check else "GET"
    status, body = _request(args.url, method, "/api/placement", {} if args.check else None)
    if args.json:
        # 裸 JSON，方便管道；出错时仍走 _show 带上状态码
        if status < 400:
            print(json.dumps(body, ensure_ascii=False, indent=2))
            return 0
        return _show(status, body)
    if status >= 400:
        return _show(status, body)
    p = body.get("placement") or {}
    if not p:
        print("还没有自检记录（界面窗口没起来？先跑 python3 -m zhike.orchestration.face）")
        return 0
    mode = {"fullscreen": "整屏钉住", "geometry": "几何定位"}.get(p.get("pin_mode"), "-")
    print("%-13s 第 %s 次 · %s · 目标 %s · 窗口 %s · %s"
          % (p.get("status"), p.get("checks"), mode, p.get("target"),
             _fmt_win(p.get("window")), p.get("detail")))
    for m in p.get("monitors") or []:
        print("  屏 %s" % m)
    return 0


def _fmt_win(g):
    if not g:
        return "未知"
    return "%dx%d+%d+%d" % (g["width"], g["height"], g["x"], g["y"])


def cmd_scene(args):
    payload = {"type": "scene", "scene": args.name}
    if args.text:
        payload["headline"] = args.text
    return _show(*_request(args.url, "POST", "/api/event", payload))


def cmd_watch(args):
    print("订阅 %s/api/events，Ctrl-C 退出。" % args.url.rstrip("/"), flush=True)
    try:
        with urllib.request.urlopen(args.url.rstrip("/") + "/api/events", timeout=None) as resp:
            for raw in resp:
                line = raw.decode("utf-8").strip()
                if not line.startswith("data:"):
                    continue
                s = json.loads(line[5:].strip())
                rows = " | ".join("%s×%d %s %s" % (i["label"], i["quantity"],
                                                   i["source_id"] or "--", i["stock_symbol"])
                                  for i in s["items"])
                print("[%s] %s  %s  %s" % (s["state"], s["expression"],
                                           s["headline"], rows), flush=True)
    except KeyboardInterrupt:
        pass
    return 0


# 一段能演给人看的话术：先给清单，被指认理解错误，补全后再确认执行。
DEMO_FLOW = (
    ("visitor_detected", {"text": "您好，需要什么请讲"}, 2.6),
    ("order_updated", {"items": [
        {"item_id": "water", "quantity": 2, "source_id": "S2", "stock": "ok"},
        {"item_id": "souvenir", "quantity": 1, "source_id": "S1", "stock": "low"}],
        "order_version": 1}, 4.0),
    ("mismatch", {"reason": "纪念品不是我要的"}, 3.4),
    ("order_updated", {"items": [
        {"item_id": "water", "quantity": 2, "source_id": "S2", "stock": "ok"},
        {"item_id": "paper", "quantity": 1, "source_id": "S3", "stock": "ok"}],
        "order_version": 2}, 4.0),
    ("confirmed", {}, 3.2),
    ("reset", {"text": ""}, 1.2),
)


def cmd_demo(args):
    # 先把机器复位：否则上一轮遗留的高 order_version 会把脚本里的小版本
    # 事件全判成过期，demo 就不可重复了。
    _request(args.url, "POST", "/api/event", {"type": "reset"})
    previous_state = {}
    for etype, payload, dwell in DEMO_FLOW:
        body = dict(payload)
        body.pop("order_version", None)
        body["type"] = etype
        if etype == "confirmed":
            body.update(_confirmation_context(previous_state))
        status, resp = _request(args.url, "POST", "/api/event", body)
        s = resp.get("state", {})
        previous_state = s
        print("%-16s -> %-9s %s  %s" % (etype, s.get("state"), s.get("expression"),
                                        s.get("headline")), flush=True)
        if status >= 400:
            print("  被拒绝：%s" % (resp.get("result", {}).get("reason")), file=sys.stderr)
        time.sleep(dwell * args.speed)
    return 0


# 自动切换：只喂「听到的」和「看到的」，屏由联动层自己决定摆什么。
# 一轮完整对话 + 一次确认 + 一次漏拿纠错 + 一次视觉歧义，够演给评委看。
AUTO_FLOW = (
    ("/api/voice", {"state": "parsing", "normalized_text": "你好，麻烦给我拿两瓶饮料"},
     "有人说话"),
    ("/api/voice", {"state": "waiting_vision", "normalized_text": "拿两瓶饮料",
                    "turn_id": "t_demo", "order_version": 1,
                    "changes": [{"operation": "set_quantity", "quantity": 2,
                                 "reference": {"kind": "category", "name": "饮料"}}]},
     "等视觉指认"),
    ("/api/vision", {"status": "unique", "target_id": 2, "target_name": "雪碧",
                     "turn_id": "t_demo", "tip_reliable": True, "frame_id": "demo-frame", "tip_px": [713, 402],
                     "reason": "指尖落在「雪碧」卡框内"}, "看清了指哪款"),
    ("/api/voice", {"state": "ready", "turn_id": "t_demo", "order_version": 1,
                    "tasks": [{"item_id": "sprite", "display_name": "雪碧", "quantity": 2}]},
     "复述清单"),
    ("/api/voice", {"state": "ready", "normalized_text": "对", "turn_id": "t_demo"},
     "一次确认"),
    ("/api/voice", {"state": "ready", "normalized_text": "好像漏拿了一瓶",
                    "turn_id": "t_demo2"}, "用户说漏拿"),
    ("/api/vision", {"status": "ambiguous", "candidates": [1, 2], "turn_id": "t_demo2",
                     "reason": "两张降幅太接近"}, "视觉也拿不准"),
    ("/api/voice", {"state": "ready", "turn_id": "t_demo3", "order_version": 2,
                    "tasks": [{"item_id": "sprite", "display_name": "雪碧", "quantity": 2},
                              {"item_id": "paper", "display_name": "宣传册", "quantity": 1}]},
     "补全后重新复述"),
    ("/api/voice", {"state": "ready", "normalized_text": "没错", "turn_id": "t_demo3"},
     "再次确认"),
    ("/api/voice", {"state": "failed", "normalized_text": "", "error": "ASR 超时",
                    "turn_id": "t_demo4"}, "识别挂了"),
    ("/api/event", {"type": "reset", "text": ""}, "结束屏显演示（不表示交付核验）"),
)


def cmd_auto(args):
    _request(args.url, "POST", "/api/event", {"type": "reset"})
    previous_state = {}
    for path, payload, label in AUTO_FLOW:
        body = dict(payload)
        body.pop("order_version", None)
        if path == "/api/voice" and body.get("normalized_text") in ("对", "没错"):
            body.update(_confirmation_context(previous_state))
        status, resp = _request(args.url, "POST", path, body)
        s = resp.get("state", {})
        previous_state = s
        res = resp.get("result", {})
        tag = res.get("skipped") or ("ok" if status < 400 else "拒")
        print("%-14s %-16s %s  %-9s %-8s %s" % (
            path.replace("/api/", ""), tag, s.get("state"), s.get("scene"),
            s.get("expression"), s.get("headline") or label), flush=True)
        if status >= 400:
            print("  被拒绝：%s" % (res.get("reason") or resp.get("error")), file=sys.stderr)
        time.sleep(args.speed)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="知客前台屏控制")
    ap.add_argument("--url", default=DEFAULT_URL)
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("state", help="打印当前快照").set_defaults(func=cmd_state)
    sub.add_parser("watch", help="终端跟随界面变化").set_defaults(func=cmd_watch)

    p = sub.add_parser("event", help="推一个事件")
    p.add_argument("type")
    p.add_argument("--json", default=None, help="附加字段，JSON 对象")
    p.set_defaults(func=cmd_event)

    p = sub.add_parser("expression", help="agent 接管表情；不带参数则交还给 policy 推导")
    p.add_argument("face", nargs="?", default=None)
    p.set_defaults(func=cmd_expression)

    p = sub.add_parser("order", help="简写推清单：water=2@S2")
    p.add_argument("items", nargs="+")
    p.add_argument("--version", type=int, default=None)
    p.set_defaults(func=cmd_order)

    p = sub.add_parser("demo", help="跑完整演示流程")
    p.add_argument("--speed", type=float, default=1.0, help="每步停留时间倍率")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("voice", help="喂一份语音理解结果（JSON 或一句转写；- 读 stdin）")
    p.add_argument("payload", help='{"state":"ready","tasks":[...]} 或 "拿两瓶水"')
    p.set_defaults(func=cmd_voice)

    p = sub.add_parser("vision", help="喂一条视觉返还，或从 report.csv / JSON 文件读")
    p.add_argument("payload", nargs="?", default=None, help="判定 JSON；给了 --file 就不用写")
    p.add_argument("--file", default=None, help="vision-test-data 下的 report.csv / *.json")
    p.add_argument("--limit", type=int, default=None, help="只喂文件里最后 N 条")
    p.add_argument("--turn", default=None, help="本轮 turn_id")
    p.set_defaults(func=cmd_vision)

    sub.add_parser("link", help="联动层现场：pending / 最近判定 / 最近翻译").set_defaults(
        func=cmd_link)

    p = sub.add_parser("placement", help="窗口位置自检：是否还贴在外接屏上")
    p.add_argument("--check", action="store_true", help="催一次立即自检并等结果")
    p.add_argument("--json", action="store_true", help="原样打印 JSON")
    p.set_defaults(func=cmd_placement)

    p = sub.add_parser("scene", help="按情境名整屏切换")
    p.add_argument("name")
    p.add_argument("--text", default=None, help="覆盖这个情境的标题句")
    p.set_defaults(func=cmd_scene)

    p = sub.add_parser("auto", help="自动切换全流程：声音 + 图像返还 + 一次确认 + 纠错")
    p.add_argument("--speed", type=float, default=3.0, help="每步停留秒数")
    p.set_defaults(func=cmd_auto)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
