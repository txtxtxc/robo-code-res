"""启动入口：``python -m vision_assist``（或 ``vision-assist-mcp`` 控制台脚本）。

顺序与 physbrain_mcp 一致：先校验鉴权配置，再预检端口，最后起服务。
可选依赖（mediapipe / hand_landmarker.task）缺失不会阻止启动——
体检工具会如实报告哪个模块没就绪，不把整个服务拖死。
"""

from __future__ import annotations

import argparse
import json
import socket
import sys

from .config import load_config
from .mcp_http import HttpConfigError, build_asgi, validate
from .mcp_server import build_server
from .physbrain_client import PhysbrainClient


def port_in_use(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return True
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Vision assist MCP server (local CV helpers + physbrain advisory)")
    ap.add_argument("-c", "--config", default=None, help="path to vision_assist.yaml")
    ap.add_argument("--host", default=None, help="override listen host")
    ap.add_argument("--port", type=int, default=None, help="override listen port")
    ap.add_argument("--token", default=None, help="override bearer token(s), comma separated")
    ap.add_argument("--print-config", action="store_true",
                    help="dump effective config and exit")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    if args.host:
        cfg.server.host = args.host
    if args.port:
        cfg.server.port = args.port
    if args.token:
        cfg.server.tokens = tuple(t.strip() for t in args.token.split(",") if t.strip())

    if args.print_config:
        print(json.dumps({
            "server": {"host": cfg.server.host, "port": cfg.server.port,
                       "path": cfg.server.path,
                       "tokens_configured": len(cfg.server.tokens)},
            "physbrain": {"url": cfg.physbrain.url,
                          "token_configured": bool(cfg.physbrain.token),
                          "timeout_s": cfg.physbrain.timeout_s,
                          "probe_timeout_s": cfg.physbrain.probe_timeout_s},
            "images": {"allow_dirs": list(cfg.images.allow_dirs),
                       "max_width": cfg.images.max_width},
            "guard": {"decision_file": cfg.guard.decision_file,
                      "stale_after_s": cfg.guard.stale_after_s,
                      "installed_by_this_service": False},
            "mediapipe": {"deps_dir": cfg.mediapipe.deps_dir,
                          "task_model": cfg.mediapipe.task_model},
        }, indent=2, ensure_ascii=False))
        return 0

    try:
        validate(cfg.server.host, cfg.server.port, cfg.server.tokens)
    except HttpConfigError as exc:
        print(f"[vision_assist] 拒绝启动：{exc}", file=sys.stderr)
        return 2

    if port_in_use(cfg.server.host, cfg.server.port):
        print(
            f"[vision_assist] 拒绝启动：{cfg.server.host}:{cfg.server.port} 已被占用。\n"
            f"  换一个端口：--port 8811 或 VISION_ASSIST_PORT=8811\n"
            f"  查占用者 ：ss -lntp | grep :{cfg.server.port}",
            file=sys.stderr,
        )
        return 3

    client = PhysbrainClient(cfg.physbrain)
    app = build_server(cfg, client)
    asgi = build_asgi(app, cfg.server.tokens,
                      bind_host=cfg.server.host,
                      allowed_hosts=cfg.server.allowed_hosts)

    deps = cfg.mediapipe.deps_dir
    if deps and not __import__("os").path.isdir(deps):
        print(f"[vision_assist] WARNING mediapipe deps_dir not found: {deps} "
              "(hand/menu tools will report the missing module)", file=sys.stderr)

    import uvicorn

    print(f"[vision_assist] bound {cfg.server.host}:{cfg.server.port}"
          f"{cfg.server.path}  (tokens={len(cfg.server.tokens)}, "
          f"physbrain={cfg.physbrain.url}, guard_file={cfg.guard.decision_file})",
          file=sys.stderr)
    uvicorn.run(asgi, host=cfg.server.host, port=cfg.server.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
