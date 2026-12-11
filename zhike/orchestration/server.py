"""零依赖屏显控制服务：状态机 + HTTP + SSE。

只用标准库（与执行版块「克隆即可跑」的约定一致）。

    GET  /                界面（800×800 专用页面）
    GET  /face.css        样式
    GET  /face.js         脚本
    GET  /api/state       当前快照
    POST /api/event       推一个事件字典 -> 状态机
    POST /api/expression  agent 接管/交还表情（等价 set_expression 事件）
    POST /api/state       直接覆盖显示（绕过状态机，调试用）
    GET  /api/events      SSE 长连接，状态变化时推送快照
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .state import FaceState

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"/": "index.html", "/index.html": "index.html",
          "/face.css": "face.css", "/face.js": "face.js"}
CONTENT_TYPE = {".html": "text/html; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8"}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    machine = None  # 由 make_server 注入

    # ------------------------------------------------------------ 基础

    def log_message(self, fmt, *args):
        return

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
        for k, v in (extra or {}).items():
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

    # ------------------------------------------------------------ 路由

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in STATIC:
            return self._static(STATIC[path])
        if path == "/api/state":
            return self._send(200, json.dumps(self.machine.snapshot(), ensure_ascii=False))
        if path == "/api/events":
            return self._sse()
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            body = self._json_body()
        except ValueError as exc:
            return self._send(400, {"error": str(exc)})
        if path == "/api/event":
            if "type" not in body:
                return self._send(400, {"error": "事件需要 type 字段"})
            result = self.machine.apply(body)
            code = 200 if result.get("ok") else 409
            return self._send(code, json.dumps(
                {"result": result, "state": self.machine.snapshot()}, ensure_ascii=False))
        if path == "/api/state":
            ok, err = self.machine.replace(body)
            return self._send(200 if ok else 400, {"error": err, "state": self.machine.snapshot()})
        if path == "/api/expression":
            # agent 接管表情的专用入口，等价于 POST /api/event {"type":"set_expression"}
            event = {"type": "set_expression", "expression": body.get("expression")}
            if body.get("auto") is True:
                event["type"] = "auto_expression"
            result = self.machine.apply(event)
            code = 200 if result.get("ok") else 409
            return self._send(code, json.dumps(
                {"result": result, "state": self.machine.snapshot()}, ensure_ascii=False))
        return self._send(404, {"error": "not found"})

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
    """把状态机、可选的 GTK 窗口和 HTTP 服务放在一起。"""

    def __init__(self, machine=None, host="127.0.0.1", port=8770):
        self.machine = machine or FaceState()
        self.host = host
        self.port = port
        self.httpd = make_server(self.machine, host, port)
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


def make_server(machine, host="127.0.0.1", port=8770):
    handler = type("BoundHandler", (_Handler,), {"machine": machine})
    return ThreadingHTTPServer((host, port), handler)
