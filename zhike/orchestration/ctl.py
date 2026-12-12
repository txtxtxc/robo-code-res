"""屏显控制命令行。

    python3 -m zhike.orchestration.ctl state
    python3 -m zhike.orchestration.ctl watch
    python3 -m zhike.orchestration.ctl event visitor_detected
    python3 -m zhike.orchestration.ctl order "water=2@S2" "souvenir=1@S1"
    python3 -m zhike.orchestration.ctl event mismatch --json '{"reason":"把纪念品认成了宣传资料"}'
    python3 -m zhike.orchestration.ctl expression "(＾ω＾)"   # agent 接管表情
    python3 -m zhike.orchestration.ctl expression            # 交还给 policy 推导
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
    return _show(*_request(args.url, "POST", "/api/event", payload))


def cmd_order(args):
    items = [OrderLine.from_any(raw).to_dict() for raw in args.items]
    payload = {"type": "order_updated", "items": items}
    if args.version is not None:
        payload["order_version"] = args.version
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
    ("done", {"text": ""}, 1.2),
)


def cmd_demo(args):
    # 先把机器复位：否则上一轮遗留的高 order_version 会把脚本里的小版本
    # 事件全判成过期，demo 就不可重复了。
    _request(args.url, "POST", "/api/event", {"type": "reset"})
    for etype, payload, dwell in DEMO_FLOW:
        body = dict(payload)
        body["type"] = etype
        status, resp = _request(args.url, "POST", "/api/event", body)
        s = resp.get("state", {})
        print("%-16s -> %-9s %s  %s" % (etype, s.get("state"), s.get("expression"),
                                        s.get("headline")), flush=True)
        if status >= 400:
            print("  被拒绝：%s" % (resp.get("result", {}).get("reason")), file=sys.stderr)
        time.sleep(dwell * args.speed)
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

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
