"""声音控制面板演示服务（仅标准库）。

    python -m qianduan_demo1.server --open

默认只监听 127.0.0.1:8790。不打开麦克风、相机或前台屏；语音文本由页面
或外部桥接注入。安装了项目 .venv-language（transitions 0.9.3）时，理解
直接复用 visual_language_agent；否则退回演示规则，并在页面和日志中标明。
"""
from __future__ import annotations

import argparse
from collections import deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import webbrowser

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from .voice_port import (  # noqa: E402
    MockVoice, build_understanding, demo_understand,
)

WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC = {
    "/": "index.html",
    "/index.html": "index.html",
    "/app.css": "app.css",
    "/app.js": "app.js",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}
MAX_BODY_BYTES = 64_000
LOG_LIMIT = 300


class PanelState:
    """页面、声音连接口和运行日志的共享状态。"""

    def __init__(self, understand=None, engine_name="demo_rules", engine_note=None):
        self._lock = threading.RLock()
        self._understand = understand or demo_understand
        self._engine_name = engine_name
        self._engine_note = engine_note
        self.panel_id = hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:12]
        self._logs = deque(maxlen=LOG_LIMIT)
        self._log_seq = 0
        self._started_at_ms = int(time.time() * 1000)
        self.voice = MockVoice(self._understand, self._engine_name)
        self._log("system", "声音控制台（演示版）已启动；未打开麦克风。", "success")
        if engine_note:
            self._log("system", "语音理解使用内置演示规则：%s" % engine_note, "warn")
        else:
            self._log("system", "语音理解复用真实离线 Agent（无网络）。", "info")

    # ------------------------------------------------------------- 日志

    def _log(self, source, message, level="info"):
        with self._lock:
            self._log_seq += 1
            self._logs.append({
                "seq": self._log_seq,
                "at": int(time.time() * 1000),
                "source": source,
                "level": level,
                "message": str(message)[:500],
            })

    def log_from_handler(self, message, level="error"):
        self._log("system", message, level)

    def clear_logs(self):
        with self._lock:
            self._logs.clear()
            self._log("system", "运行日志已清空。", "info")
            return self._log_seq

    # ------------------------------------------------------------- 语音

    def asr_start(self):
        with self._lock:
            snapshot = self.voice.start()
            self._log("voice", "开始监听（模拟 ASR，未打开麦克风）。", "info")
            return snapshot

    def asr_stop(self):
        with self._lock:
            snapshot = self.voice.stop()
            self._log("voice", "停止监听。", "info")
            return snapshot

    def asr_ingest(self, payload):
        with self._lock:
            snapshot = self.voice.ingest(payload)
            latest = snapshot["latest"]
            transcript = latest["transcript"]
            result = latest["understanding"]
            state = result.get("state", "unknown")
            level = {"ready": "success", "waiting_vision": "warn",
                     "clarifying": "warn", "ignored": "warn",
                     "cancelled": "warn", "failed": "error"}.get(state, "info")
            source = "外部 ASR" if transcript.get("source") == "external" else "模拟语音"
            self._log("voice", "%s“%s” → %s（%s）" % (
                source, transcript["text"], state, snapshot["engine"]), level)
            return snapshot

    def run_demo(self, text):
        with self._lock:
            steps = []
            if not self.voice.snapshot()["listening"]:
                self.asr_start()
                steps.append("asr_start")
            snapshot = self.asr_ingest({"text": text})
            steps.append("asr")
            return {"steps": steps, "asr": snapshot}

    def reset_demo(self):
        with self._lock:
            self.voice = MockVoice(self._understand, self._engine_name)
            self._logs.clear()
            self._log_seq += 1
            self._logs.append({
                "seq": self._log_seq,
                "at": int(time.time() * 1000),
                "source": "system",
                "level": "success",
                "message": "演示已复位：监听关闭，最近一轮结果清空。",
            })
            return self.snapshot()

    # ------------------------------------------------------------- 快照

    def snapshot(self, since=0):
        with self._lock:
            logs = [dict(item) for item in self._logs if item["seq"] > since]
            return {
                "demo": True,
                "version": "qianduan_demo1",
                "scope": "voice_only",
                "panel_id": self.panel_id,
                "server_time_ms": int(time.time() * 1000),
                "started_at_ms": self._started_at_ms,
                "understanding_engine": {
                    "name": self._engine_name,
                    "note": self._engine_note,
                },
                "services": {"asr": "mock", "microphone": "not_connected"},
                "asr": self.voice.snapshot(),
                "logs": logs,
                "log_seq": self._log_seq,
            }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "QianduanVoiceDemo/1.0"

    def log_message(self, fmt, *args):
        return

    @property
    def panel(self) -> PanelState:
        return self.server.panel  # type: ignore[attr-defined]

    def _send(self, code, body=b"", content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _error(self, code, error, detail=""):
        return self._send(code, {"ok": False, "error": error, "detail": detail})

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("BODY_LENGTH_INVALID")
        if length > MAX_BODY_BYTES:
            raise ValueError("BODY_TOO_LARGE")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError("BODY_JSON_INVALID: %s" % exc)
        if not isinstance(data, dict):
            raise ValueError("BODY_OBJECT_REQUIRED")
        return data

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in STATIC:
            return self._static(STATIC[path])
        if path == "/api/state":
            try:
                since = int(parse_qs(parsed.query).get("since", ["0"])[0])
            except ValueError:
                return self._error(400, "SINCE_INVALID", "since 必须是整数")
            return self._send(200, self.panel.snapshot(max(0, since)))
        return self._error(404, "NOT_FOUND", "没有这个路径")

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._read_json()
        except ValueError as exc:
            return self._error(400, "BODY_INVALID", str(exc))
        try:
            return self._route_post(path, body)
        except ValueError as exc:
            return self._error(409, str(exc), self._value_error_detail(str(exc)))
        except Exception:
            detail = traceback.format_exc(limit=2)
            self.panel.log_from_handler("请求处理异常：%s" % detail.splitlines()[-1])
            return self._error(500, "INTERNAL_ERROR", "服务端异常，详见运行日志")

    @staticmethod
    def _value_error_detail(code):
        return {
            "VOICE_NOT_LISTENING": "请先打开声音监听开关",
            "VOICE_EMPTY_TEXT": "模拟语音文本不能为空",
            "VOICE_TEXT_TOO_LONG": "模拟语音文本过长",
            "VOICE_UNDERSTANDING_INVALID": "外部理解结果缺少有效 state",
        }.get(code, "")

    def _route_post(self, path, body):
        if path == "/api/asr/start":
            return self._send(200, {"ok": True, "asr": self.panel.asr_start()})
        if path == "/api/asr/stop":
            return self._send(200, {"ok": True, "asr": self.panel.asr_stop()})
        if path == "/api/asr/ingest":
            return self._send(200, {"ok": True, "asr": self.panel.asr_ingest(body)})
        if path == "/api/demo/run":
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise ValueError("VOICE_EMPTY_TEXT")
            return self._send(200, {"ok": True,
                                    "demo": self.panel.run_demo(text.strip())})
        if path == "/api/demo/reset":
            return self._send(200, {"ok": True, "state": self.panel.reset_demo()})
        if path == "/api/logs/clear":
            return self._send(200, {"ok": True, "log_seq": self.panel.clear_logs()})
        return self._error(404, "NOT_FOUND", "没有这个接口")

    def _static(self, name):
        full = (WEB_DIR / name).resolve()
        if WEB_DIR.resolve() not in full.parents or not full.is_file():
            return self._error(404, "STATIC_MISSING", "静态文件不存在")
        data = full.read_bytes()
        content_type = CONTENT_TYPES.get(full.suffix, "application/octet-stream")
        return self._send(200, data, content_type)


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True


def create_server(host="127.0.0.1", port=8790, panel=None):
    server = PanelServer((host, port), _Handler)
    if panel is None:
        understand, engine, note = build_understanding()
        panel = PanelState(understand, engine, note)
    server.panel = panel
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="知客声音控制台（演示版）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    parser.add_argument("--demo-engine", action="store_true",
                        help="强制使用内置演示理解规则，不加载 visual_language_agent")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    understand, engine, note = build_understanding(force_demo=args.demo_engine)
    server = PanelServer((args.host, args.port), _Handler)
    server.panel = PanelState(understand, engine, note)
    url = "http://%s:%d/" % (
        "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host,
        server.server_address[1])
    print("声音控制台演示：%s" % url)
    print("理解引擎：%s（ASR 为模拟，未打开麦克风）" % engine)
    if note:
        print("引擎说明：%s" % note)
    print("按 Ctrl+C 停止。")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
