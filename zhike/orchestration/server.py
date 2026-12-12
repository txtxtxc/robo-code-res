"""零依赖屏显控制服务：状态机 + HTTP + SSE。

只用标准库（与执行版块「克隆即可跑」的约定一致）。

    GET  /                界面（800×800 专用页面）
    GET  /face.css        样式
    GET  /face.js         脚本
    GET  /api/state       当前快照
    GET  /api/image       当前整屏图字节（快照里只有版本号，不含字节）
    GET  /api/events      SSE 长连接，状态变化时推送快照
    POST /api/event       推一个事件字典 -> 状态机
    POST /api/voice       喂语音理解（快照 / latest / understanding / 一句转写）-> 自动切换
    POST /api/vision      喂一条视觉返还（menu_locator 的判定字典）-> 自动切换
    POST /api/vision/file 读视觉落下的文件（report.csv / 单张 JSON），只允许白名单目录
    GET  /api/link        联动层的现场：pending / 最近判定 / 最近翻译结果
    POST /api/expression  agent 接管/交还表情（等价 set_expression 事件）
    POST /api/text        接管/交还屏上文字（等价 set_text / auto_text 事件）
    POST /api/display     屏面通道：display_mode / power / brightness / accent
    GET  /api/placement   窗口位置自检结果（face.py 每 60s 写一次）
    POST /api/placement   催一次立即自检（挪窗要在 GTK 主循环里做，会等结果）
    POST /api/image       整屏图；请求体就是图片二进制，用 Content-Type 标类型
    POST /api/image/clear 撤下整屏图
    POST /api/state       直接覆盖显示（绕过状态机，调试用）

跨域：默认只放行回环来源（`http://127.0.0.1:*` / `http://localhost:*`）与 `file://`，
其余 Origin 需要显式写进 `allow_origins`，见 `face.py --allow-origin`。
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from .links import AutoLink
from .state import MAX_IMAGE_BYTES, FaceState

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
# 摄像头/视觉模块落文件的默认目录：HTTP 侧只读它下面的东西，
# 否则任何能连上这块屏的页面都能借接口读本机任意文件。
# orchestration/ -> zhike/ -> 仓库根 -> vision-test-data/
DEFAULT_VISION_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(WEB_DIR))),
                 "vision-test-data"))
STATIC = {"/": "index.html", "/index.html": "index.html",
          "/face.css": "face.css", "/face.js": "face.js"}
CONTENT_TYPE = {".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8"}

# 总控网站（另一个本机进程/文件页）要跨域调用，所以按来源放行；
# 默认只放行回环与 file://，避免任意网页能往这块对外展示的屏上推内容。
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def origin_allowed(origin, extra=()):
    """判断一个请求 Origin 是否可以用本服务。"""
    if not origin:
        return False
    if origin in ("null", "file://"):
        return True
    extra = tuple(o.rstrip("/") for o in extra)
    if origin.rstrip("/") in extra:
        return True
    if urlparse(origin).hostname in LOOPBACK_HOSTS:
        return True
    return False


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    machine = None  # 由 make_server 注入
    link = None
    vision_dir = DEFAULT_VISION_DIR
    allow_origins = ()

    # ------------------------------------------------------------ 基础

    def log_message(self, fmt, *args):
        return

    def _cors(self):
        """命中白名单才发 CORS 头；不命中就让它按同源策略失败。"""
        origin = self.headers.get("Origin")
        if not origin or not origin_allowed(origin, self.allow_origins):
            return {}
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"}

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        # 必须先转成 bytes 再发：Content-Length 已经按长度写好，
        # 若 body 类型不对而漏写，客户端会读到 IncompleteRead。
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        headers = dict(self._cors())
        headers.update(extra or {})
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("请求体不是合法 JSON：%s" % exc)
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def _raw_body(self, limit):
        """读原始字节体。超限直接回 413 并断连——多余的 body 不能留在 keep-alive 上。"""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Content-Length 非法")
        if n > limit:
            self.close_connection = True
            self._send(413, {"error": "图片超过 %dMB" % (limit // (1024 * 1024))},
                       extra={"Connection": "close"})
            return None
        return self.rfile.read(n) if n else b""

    def _allowed_path(self, raw):
        """视觉文件必须落在 vision_dir 里：软链接与 ../ 都不给绕出去。"""
        if not raw or not isinstance(raw, str):
            return None, "需要 path 字段（视觉文件路径）"
        base = os.path.realpath(self.vision_dir)
        target = os.path.realpath(os.path.join(base, raw)) if not os.path.isabs(raw) \
            else os.path.realpath(raw)
        if target != base and not target.startswith(base + os.sep):
            return None, "只允许读 %s 下的视觉文件" % base
        if not os.path.isfile(target):
            return None, "文件不存在：%s" % raw
        return target, None

    # ------------------------------------------------------------ 路由

    def do_OPTIONS(self):
        cors = self._cors()
        if "Access-Control-Allow-Origin" not in cors:
            return self._send(403, {"error": "来源不在允许列表"})
        return self._send(204, b"", extra=dict(cors, **{
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "600",
        }))

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            return self._static(STATIC[path])
        if path == "/api/state":
            return self._send(200, json.dumps(self.machine.snapshot(), ensure_ascii=False))
        if path == "/api/image":
            data, mime = self.machine.get_image()
            if data is None:
                return self._send(404, {"error": "屏上还没有图片"})
            return self._send(200, data, mime)
        if path == "/api/events":
            return self._sse()
        if path == "/api/link":
            return self._send(200, self._link_state())
        if path == "/api/placement":
            return self._send(200, {"placement": self.machine.placement})
        return self._send(404, {"error": "not found"})

    def _link_state(self):
        if self.link is None:
            return {"enabled": False}
        return {"enabled": True, "pending": self.link.pending,
                "last_voice": self.link.last_voice, "last_vision": self.link.last_vision,
                "last_result": self.link.last_result,
                "journal": list(self.link.journal)[-8:],
                "vision_dir": os.path.realpath(self.vision_dir)}

    def _placement_check(self, body):
        """催一次窗口位置自检。挪窗只能在 GTK 主循环里做，所以结果要等一下。"""
        probe = getattr(self.machine, "placement_probe", lambda: None)()
        if probe is None:
            return self._send(503, {"error": "界面窗口未启动，位置自检不可用",
                                    "placement": self.machine.placement})
        before = (self.machine.placement or {}).get("checks")
        try:
            probe()
        except Exception as exc:
            return self._send(500, {"error": "自检调度失败：%s" % exc})
        try:
            wait = min(max(float(body.get("timeout") or 2.0), 0.0), 10.0)
        except (TypeError, ValueError):
            wait = 2.0
        deadline = time.monotonic() + wait
        snap = self.machine.placement
        while time.monotonic() < deadline:
            snap = self.machine.placement
            if (snap or {}).get("checks") != before:
                break
            time.sleep(0.05)
        return self._send(200, {"placement": snap,
                                "fresh": (snap or {}).get("checks") != before})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/image":
            # 图片请求的请求体就是图片二进制，不能先按 JSON 解一遍
            try:
                raw = self._raw_body(MAX_IMAGE_BYTES)
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            if raw is None:
                return  # _raw_body 已经回了 413
            ok, err = self.machine.set_image(raw, self.headers.get("Content-Type"))
            return self._send(200 if ok else 400, {
                "error": err, "ok": ok, "state": self.machine.snapshot()})
        try:
            body = self._json_body()
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        if path == "/api/event":
            if "type" not in body:
                return self._send(400, {"error": "事件需要 type 字段"})
            return self._event_reply(self.machine.apply(body))
        if path == "/api/state":
            ok, err = self.machine.replace(body)
            return self._send(200 if ok else 400, {"error": err, "state": self.machine.snapshot()})
        if path == "/api/image/clear":
            ok, err = self.machine.clear_image()
            return self._send(200 if ok else 409, {
                "error": err, "ok": ok, "state": self.machine.snapshot()})
        if path in ("/api/voice", "/api/vision"):
            if self.link is None:
                return self._send(503, {"error": "联动层未启用"})
            kind = path.rsplit("/", 1)[-1]
            if kind == "voice":
                result = self.link.feed_voice(body)
            else:
                result = self.link.feed_vision(body, turn_id=body.get("turn_id"))
            return self._send(200, {"result": result, "state": self.machine.snapshot()})
        if path == "/api/vision/file":
            if self.link is None:
                return self._send(503, {"error": "联动层未启用"})
            target, error = self._allowed_path(body.get("path"))
            if error:
                return self._send(400, {"error": error})
            try:
                result = self.link.feed_vision_file(
                    target, turn_id=body.get("turn_id"), limit=body.get("limit"))
            except (ValueError, IOError, OSError) as exc:
                return self._send(400, {"error": "读视觉文件失败：%s" % exc})
            return self._send(200, {"result": result, "state": self.machine.snapshot()})
        if path == "/api/placement":
            return self._placement_check(body)
        if path in ("/api/text", "/api/display"):
            kind = "auto_text" if body.get("auto") is True else (
                "set_text" if path == "/api/text" else "set_display")
            event = dict(body)
            event["type"] = kind
            result = self.machine.apply(event)
            return self._event_reply(result)
        if path == "/api/expression":
            # agent 接管表情的专用入口，等价于 POST /api/event {"type":"set_expression"}
            event = {"type": "set_expression", "expression": body.get("expression")}
            if body.get("auto") is True:
                event["type"] = "auto_expression"
            result = self.machine.apply(event)
            return self._event_reply(result)
        return self._send(404, {"error": "not found"})

    def _event_reply(self, result):
        return self._send(200 if result.get("ok") else 409, json.dumps(
            {"result": result, "state": self.machine.snapshot()}, ensure_ascii=False))

    # ------------------------------------------------------------ 实现

    def _static(self, name):
        full = os.path.normpath(os.path.join(WEB_DIR, name))
        if not full.startswith(WEB_DIR) or not os.path.isfile(full):
            return self._send(404, {"error": "missing %s" % name})
        with open(full, "rb") as fh:
            data = fh.read()
        return self._send(200, data, CONTENT_TYPE.get(os.path.splitext(full)[1], "text/plain"))

    def _sse(self):
        q, unsub = self.machine.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        for k, v in self._cors().items():
            self.send_header(k, v)
        self.end_headers()
        try:
            while True:
                try:
                    snap = q.get(timeout=15)
                except Exception:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                payload = "data: %s\n\n" % json.dumps(snap, ensure_ascii=False)
                self.wfile.write(payload.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            unsub()


class FaceServer:
    """把状态机、联动层、可选的 GTK 窗口和 HTTP 服务放在一起。"""

    def __init__(self, machine=None, host="127.0.0.1", port=8770, allow_origins=(),
                 link=None, vision_dir=None):
        self.machine = machine or FaceState()
        self.link = link if link is not None else AutoLink(self.machine)
        self.vision_dir = vision_dir or DEFAULT_VISION_DIR
        self.host = host
        self.port = port
        self.httpd = make_server(self.machine, host, port, allow_origins,
                                 link=self.link, vision_dir=self.vision_dir)
        self._thread = None

    @property
    def url(self):
        host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return "http://%s:%d/" % (host, self.httpd.server_address[1])

    def start(self):
        self._thread = threading.Thread(target=self.httpd.serve_forever,
                                        name="face-http", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread:
            self._thread.join(timeout=3)


def make_server(machine, host="127.0.0.1", port=8770, allow_origins=(),
                link=None, vision_dir=None):
    handler = type("BoundHandler", (_Handler,), {
        "machine": machine,
        "link": link if link is not None and link.machine is machine else AutoLink(machine),
        "vision_dir": vision_dir or DEFAULT_VISION_DIR,
        "allow_origins": tuple(allow_origins or ())})
    return ThreadingHTTPServer((host, port), handler)
