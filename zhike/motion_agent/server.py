"""仅桥接经过校验的 RobotCommand，不生成关节轨迹或绕过执行层闸门。"""
from __future__ import annotations

import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
from urllib.parse import unquote, urlsplit

from zhike.execution import RobotAdapter

TOKEN_ENV = "ATLAS_MOTION_TOKEN"
MAX_BODY = 1024 * 1024


def failure(code, detail):
    return {"ok": False, "error_code": code, "detail": detail}


def load_adapter(path):
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or config.get("protocol_version") != "1.1":
        raise ValueError("配置必须是 protocol_version=1.1 的 JSON 对象")
    mode, driver = config.get("mode"), config.get("driver")
    if mode == "mock" and driver in (None, "mock"):
        pass
    elif mode in ("real", "mcp", "organizer") and driver != "mock":
        # 依赖缺失、凭据缺失或配置错误直接失败，绝不降级 mock。
        from zhike.infrastructure.mcp_gateway import McpGateway
        config["gateway"] = McpGateway(url=config.get("mcp_url"),
                                       timeout_s=config.get("mcp_timeout_s", 10.0))
    else:
        raise ValueError("mode/driver 不兼容，须明确指定 mock 或官方 MCP 驱动")
    try:
        return RobotAdapter(config)
    except Exception:
        if config.get("gateway"):
            config["gateway"].close()
        raise


class MotionService:
    def __init__(self, adapter):
        if adapter.executor.in_flight():
            raise ValueError("已有任务仍在执行，拒绝接管控制权")
        self.adapter = adapter
        self.lock = threading.RLock()
        self.closed = False
        self.ik_chains = {}
        self.ik_busy = threading.Lock()
        model = adapter.config.get("ik_analysis_model")
        if model:
            from zhike.kinematics import URDFChain
            self.ik_chains = {arm: URDFChain.from_file(model, "world_root", arm + "_gripper_tip_middle_link",
                              effective_limits=adapter.config.get("ik_analysis_limits", {}).get(arm))
                              for arm in ("left", "right")}

    def analyze_ik(self, body):
        arm = body.get("arm")
        if arm not in self.ik_chains:
            return 503, failure("IK_ANALYSIS_NOT_CONFIGURED", "配置ik_analysis_model及left/right手臂后可做只读求解")
        if not self.ik_busy.acquire(blocking=False):
            return 429, failure("IK_ANALYSIS_BUSY", "已有IK分析请求，避免并发求解挤占控制资源")
        try:
            from zhike.kinematics.request import analyze_request
            return 200, analyze_request(self.ik_chains[arm], body)
        finally:
            self.ik_busy.release()

    def submit(self, command):
        with self.lock:
            if self.closed or self.adapter.executor._closed:
                return 503, failure("SERVICE_CLOSED", "主运动服务已关闭")
            if command.get("schema_version") != "1.1":
                return 400, failure("PROTOCOL_VERSION_MISMATCH", "只支持 1.1 RobotCommand")
            active = self.adapter.executor.in_flight()
            if active:
                # 同一 ID 重试交给执行器的账本进行内容一致性与幂等校验。
                if any(item["command_id"] != command.get("command_id") for item in active):
                    return 409, failure("CONTROL_BUSY", "旧任务仍在执行，拒绝新的控制任务")
            if command.get("action") not in ("transfer_one", "execute_task", "execute_batch"):
                return 400, failure("ACTION_UNSUPPORTED", "此服务只执行单份白名单技能")
            entries = command.get("tasks") if command.get("action") != "transfer_one" else command.get("targets")
            if (not isinstance(entries, list) or len(entries) != 1
                    or not isinstance(entries[0], dict)
                    or type(entries[0].get("quantity", 1)) is not int
                    or entries[0].get("quantity", 1) != 1):
                return 400, failure("SINGLE_ITEM_ONLY", "每次只接收一个任务、一份物料")
            existing = self.adapter.journal.get(command.get("command_id", ""))
            if existing:
                from zhike.execution.journal import content_sha256
                if content_sha256(command) != existing.get("content_sha256"):
                    return 409, failure("COMMAND_CONFLICT", "该命令ID已绑定不同内容，原命令状态保持不变")
                return 200, self.adapter.poll(command["command_id"])
            feedback = self.adapter.submit(command)
            return (422 if feedback.get("state") == "rejected" else 200), feedback

    def arm(self, body):
        with self.lock:
            if body.get("confirm") is not True:
                return 400, failure("NOT_ARMED", "仅显式布尔 confirm=true 才可人工 arm")
            if (self.closed or self.adapter.executor._closed
                    or self.adapter.executor._channel_blocked or self.adapter.executor.in_flight()):
                return 409, failure("CONTROL_BUSY", "已有任务、未知结果隔离或服务关闭，拒绝接管")
            result = self.adapter.arm(confirm=True)
            return (200 if result.get("ok") else 409), result

    def close(self):
        with self.lock:
            self.closed = True
            self.adapter.close()


class MotionHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, service, *, token=None):
        host, _ = address
        self.token = (os.environ.get(TOKEN_ENV, "") if token is None else token).strip()
        if host not in ("127.0.0.1", "localhost", "::1") and not self.token:
            raise ValueError("跨主机监听必须设置 ATLAS_MOTION_TOKEN")
        self.service = service
        super().__init__(address, Handler)

    def server_close(self):
        try:
            self.service.close()
        finally:
            super().server_close()


class Handler(BaseHTTPRequestHandler):
    server_version = "ZhikeMotion/1.0"

    def log_message(self, *_args):
        pass  # 不把任务正文、token 或语音转写写进 HTTP 访问日志。

    def send_error(self, code, message=None, explain=None):
        self.reply(code, failure("HTTP_ERROR", "HTTP 请求格式或方法不受支持"))

    def reply(self, status, payload):
        raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def authorized(self):
        token = self.server.token
        if token and not hmac.compare_digest(self.headers.get("Authorization", "").encode("utf-8"),
                                              ("Bearer " + token).encode("utf-8")):
            self.reply(401, failure("UNAUTHORIZED", "需要有效的主运动服务访问 token"))
            return False
        return True

    def body(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("请求须使用 application/json")
        if self.headers.get("Transfer-Encoding"):
            raise ValueError("不支持分块请求体")
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_BODY:
            raise ValueError("请求体长度须在 1..1048576 字节内")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError("请求体不完整")
        data = json.loads(raw, parse_constant=lambda _value: (_ for _ in ()).throw(ValueError("不允许非有限数")))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def setup(self):
        super().setup()
        self.connection.settimeout(10.0)

    def do_GET(self):
        if not self.authorized():
            return
        try:
            path = urlsplit(self.path).path
            if path == "/health":
                data = self.server.service.adapter.health()
                data["motion_service"] = {"closed": self.server.service.closed,
                    "dispatch_blocked": self.server.service.adapter.executor._channel_blocked,
                    "in_flight": self.server.service.adapter.executor.in_flight()}
                return self.reply(200, data)
            if path.startswith("/commands/") and len(path) > len("/commands/"):
                return self.reply(200, self.server.service.adapter.poll(unquote(path[len("/commands/"):])))
            self.reply(404, failure("NOT_FOUND", "未找到接口"))
        except Exception:
            self.reply(500, failure("INTERNAL_ERROR", "只读查询失败，未执行恢复或动作"))

    def do_POST(self):
        if not self.authorized():
            return
        try:
            path = urlsplit(self.path).path
            body = self.body()
            service = self.server.service
            if path == "/ik/analyze":
                status, data = service.analyze_ik(body)
            elif path == "/commands":
                status, data = service.submit(body)
            elif path == "/arm":
                status, data = service.arm(body)
            elif path == "/stop":
                command_id = body.get("command_id")
                if not isinstance(command_id, str) or not command_id:
                    raise ValueError("stop 需要非空 command_id")
                status, data = 200, service.adapter.request_stop(command_id)
            else:
                status, data = 404, failure("NOT_FOUND", "未找到接口")
        except (ValueError, TypeError) as exc:
            status, data = 400, failure("BAD_REQUEST", str(exc))
        except Exception:
            status, data = 500, failure("INTERNAL_ERROR", "调用失败；执行状态须通过命令查询核对")
        self.reply(status, data)

    def do_OPTIONS(self):
        self.reply(405, failure("METHOD_NOT_ALLOWED", "不开放浏览器跨域控制"))

    do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS


def main(argv=None):
    parser = argparse.ArgumentParser(description="知客主运动 HTTP 服务")
    parser.add_argument("--config", required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8877)
    args = parser.parse_args(argv)
    adapter = None
    server = None
    try:
        adapter = load_adapter(args.config)
        server = MotionHTTPServer((args.host, args.port), MotionService(adapter))
        print(json.dumps({"ok": True, "host": args.host, "port": server.server_port,
                          "mode": adapter.mode, "armed_automatically": False}))
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(json.dumps(failure("STARTUP_FAILED", type(exc).__name__)))
        return 2
    finally:
        if server:
            server.server_close()
        elif adapter:
            adapter.close()
    return 0
