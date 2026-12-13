"""vision_assist 契约测试：配置覆盖、guard 预留钩子、沙箱、合成图端到端、docstring 守则。

全部离线：不需要相机、机器人、mediapipe 或 physbrain 模型服务。
"""

from __future__ import annotations

import ast
import base64
import json
import pathlib
import time

import numpy as np
import pytest

from vision_assist import guard_hook, tools
from vision_assist.config import (
    Config,
    GuardConfig,
    ImagesConfig,
    MediapipeConfig,
    PhysbrainConfig,
    load_config,
)

SERVER = pathlib.Path("vision_assist/mcp_server.py")
REQUIRED_SECTIONS = ("Purpose:", "Limitations:", "Use when:")


def _test_cfg() -> Config:
    return Config(
        images=ImagesConfig(allow_dirs=("/tmp",), max_width=960),
        guard=GuardConfig(decision_file="/tmp/va_test_guard_absent.json", stale_after_s=10.0),
        mediapipe=MediapipeConfig(deps_dir="", task_model=""),
        physbrain=PhysbrainConfig(url="http://127.0.0.1:9/mcp",
                                  timeout_s=1.0, probe_timeout_s=1.0, probe_cache_s=1.0),
    )


# --------------------------------------------------------------------- 配置
def test_config_defaults_and_env_overrides(monkeypatch):
    monkeypatch.setenv("VISION_ASSIST_PORT", "9911")
    monkeypatch.setenv("VISION_ASSIST_PHYSBRAIN_URL", "http://127.0.0.1:9999/mcp")
    monkeypatch.setenv("PHYSBRAIN_MCP_TOKEN", "abc")
    monkeypatch.setenv("VISION_ASSIST_IMAGE_ALLOW_DIRS", "/tmp:/var/tmp")
    cfg = load_config("/nonexistent/vision_assist.yaml")
    assert cfg.server.port == 9911
    assert cfg.server.host == "127.0.0.1"
    assert cfg.physbrain.url == "http://127.0.0.1:9999/mcp"
    assert cfg.physbrain.token == "abc"
    assert cfg.images.allow_dirs == ("/tmp", "/var/tmp")
    assert cfg.guard.decision_file == "/tmp/guard_decision.json"


# --------------------------------------------------------------------- guard
def test_guard_hook_reserved_contract(tmp_path):
    path = tmp_path / "decision.json"
    cfg = GuardConfig(decision_file=str(path), stale_after_s=10.0)

    got = guard_hook.status(cfg)
    assert got["installed"] is False and got["schema_expected"] == "guard/1"

    decision = {
        "ok": True, "schema": "guard/1", "ts": time.time(),
        "phase": "MOVING", "phase_source": "mcp",
        "gate": "BLOCK", "action": "hold", "speed_scale": 0.0,
        "reason": "hand in corridor", "evidence": {}, "counters": {}, "warnings": [],
    }
    path.write_text(json.dumps(decision), encoding="utf-8")
    got = guard_hook.status(cfg)
    assert got["installed"] is True and got["fresh"] is True
    assert got["gate"] == "BLOCK" and got["action"] == "hold"
    assert got["warnings"] == []

    decision["ts"] = time.time() - 3600
    path.write_text(json.dumps(decision), encoding="utf-8")
    got = guard_hook.status(cfg)
    assert got["fresh"] is False
    assert any("stale" in w for w in got["warnings"])

    decision["schema"] = "guard/0"
    decision["ts"] = time.time()
    path.write_text(json.dumps(decision), encoding="utf-8")
    got = guard_hook.status(cfg)
    assert any("schema mismatch" in w for w in got["warnings"])


# --------------------------------------------------------------------- 沙箱
def test_sandbox_rejects_outside_paths(tmp_path):
    cfg = _test_cfg()
    cfg.images.allow_dirs = (str(tmp_path),)
    got = tools.slots_check(cfg, image_path="/etc/hostname", blank_path="x", slots=[])
    res = json.loads(got[0])
    assert res["ok"] is False and "outside" in res["reason"]


# --------------------------------------------------------------------- slots 端到端
def test_slots_synthetic_end_to_end(tmp_path):
    from PIL import Image

    blank = np.full((540, 960, 3), 40, dtype=np.uint8)
    now = blank.copy()
    now[350:500, 100:250] = 200          # 只占 1 号格
    blank_path, now_path = tmp_path / "blank.png", tmp_path / "now.png"
    Image.fromarray(blank).save(blank_path)
    Image.fromarray(now).save(now_path)

    cfg = _test_cfg()
    cfg.images.allow_dirs = (str(tmp_path),)
    got = tools.slots_check(
        cfg, image_path=str(now_path), blank_path=str(blank_path),
        slots=["0.03,0.62,0.28,0.95", "0.36,0.62,0.61,0.95"],
    )
    res = json.loads(got[0])
    assert res["ok"] is True, res.get("reason")
    assert [s["state"] for s in res["slots"]] == ["occupied", "empty"]
    assert res["suggestion"]["id"] == 2


# --------------------------------------------------------------------- 体检
def test_capabilities_shape():
    got = tools.capabilities(_test_cfg(), None)
    res = json.loads(got[0])
    assert res["ok"] is True and res["service"] == "vision_assist"
    assert res["tools"] == tools.TOOL_NAMES
    assert res["guard"]["installed"] is False
    assert res["physbrain"]["advisory_only"] is True
    assert res["modules"]["hand_model"]["present"] is True
    assert res["images"]["max_width"] == 960


# --------------------------------------------------------------------- menu session
def test_menu_init_with_manual_cards(tmp_path):
    from PIL import Image

    img = np.full((540, 960, 3), 60, dtype=np.uint8)
    img[200:300, 100:220] = (210, 20, 25)
    img[200:300, 420:540] = (30, 200, 60)
    img[200:300, 740:860] = (245, 140, 20)
    blank_path = tmp_path / "blank.png"
    Image.fromarray(img).save(blank_path)

    cfg = _test_cfg()
    cfg.images.allow_dirs = (str(tmp_path),)
    out = tmp_path / "session.json"
    got = tools.menu_init(
        cfg, blank_image_path=str(blank_path), session_out_path=str(out),
        brands="可口可乐,雪碧,芬达",
        slots=["0.03,0.62,0.28,0.95"],
        manual_cards=["0.104,0.370,0.229,0.556",
                      "0.4375,0.370,0.5625,0.556",
                      "0.7708,0.370,0.8958,0.556"],
    )
    res = json.loads(got[0])
    assert res["ok"] is True, res.get("reason")
    assert out.is_file()
    sess = json.loads(out.read_text(encoding="utf-8"))
    assert sess["schema"] == "session/1"
    assert [c["brand"] for c in sess["cards"]] == ["可口可乐", "雪碧", "芬达"]
    assert len(sess["slots"]) == 1 and sess["slots"][0]["id"] == 1


# --------------------------------------------------------------------- physbrain 客户端
def test_physbrain_client_offline_never_raises():
    from vision_assist.physbrain_client import PhysbrainClient

    client = PhysbrainClient(PhysbrainConfig(
        url="http://127.0.0.1:9/mcp", timeout_s=1.0,
        probe_timeout_s=1.0, probe_cache_s=1.0))
    probe = client.probe()
    assert probe["reachable"] is False and probe["error"]
    loc = client.locate("cup", image_path="/tmp/never-exists.jpg")
    assert loc["ok"] is False and loc["reason"]


def test_physbrain_client_remote_uses_base64(tmp_path, monkeypatch):
    """image_path 在服务端解析：远端地址必须换成 base64，本机地址保持原样。"""
    from vision_assist.physbrain_client import PhysbrainClient

    img = tmp_path / "frame.jpg"
    img.write_bytes(b"\xff\xd8fake-jpeg")
    seen: dict = {}

    def fake_call(self, tool, arguments, *, timeout=None):
        seen.clear()
        seen.update(arguments)
        return {"payload": {"ok": True, "point_pixels": {"x": 1.0, "y": 2.0}},
                "texts": [], "images": [], "is_error": False}

    monkeypatch.setattr(PhysbrainClient, "_call", fake_call)
    remote = PhysbrainClient(PhysbrainConfig(url="http://192.168.101.203:8823/mcp"))
    assert remote.locate("bottle", image_path=str(img))["ok"] is True
    assert "image_path" not in seen
    assert base64.b64decode(seen["image_base64"]) == b"\xff\xd8fake-jpeg"

    local = PhysbrainClient(PhysbrainConfig(url="http://127.0.0.1:8800/mcp"))
    local.locate("bottle", image_path=str(img))
    assert seen["image_path"] == str(img) and "image_base64" not in seen

    remote_missing = remote.locate("bottle", image_path=str(tmp_path / "absent.jpg"))
    assert remote_missing["ok"] is False and "cannot read" in remote_missing["reason"]


# --------------------------------------------------------------------- 工具面守则
def test_tool_docstrings_contract():
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    funcs: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and any(
                isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "tool"
                for d in node.decorator_list):
            funcs[node.name] = ast.get_docstring(node) or ""
    assert set(funcs) == set(tools.TOOL_NAMES)
    for name, doc in funcs.items():
        assert all(sec in doc for sec in REQUIRED_SECTIONS), name
        doc.encode("ascii")   # 非 ASCII 会抛 UnicodeEncodeError


def test_build_server_registers():
    from vision_assist.mcp_server import build_server

    app = build_server(_test_cfg(), None)
    assert app is not None
