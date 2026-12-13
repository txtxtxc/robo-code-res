"""MCP 的 HTTP 传输：复用 physbrain_mcp.mcp_http 的实现，服务名换成 vision_assist。

鉴权口径与 physbrain 完全一致：默认只绑 loopback；非 loopback 必须配 token；
``/healthz`` 免鉴权，只回 ``{"ok": true, "service": "vision_assist"}``。
"""

from __future__ import annotations

from typing import Any, Sequence

from physbrain_mcp import mcp_http as _base

SERVICE = "vision_assist"
HttpConfigError = _base.HttpConfigError
BearerMiddleware = _base.BearerMiddleware


def validate(host: str, port: int, tokens: Sequence[str]) -> None:
    _base.validate(host, port, tokens)


def build_asgi(app: Any, tokens: Sequence[str], *,
               bind_host: str = "127.0.0.1",
               allowed_hosts: Sequence[str] = ()) -> Any:
    return _base.build_asgi(app, tokens, bind_host=bind_host,
                            allowed_hosts=allowed_hosts, service=SERVICE)
