"""真机 MCP 网关只读烟测（第 3 步 b）。

一条命令回答两件事：txc 的 `McpGateway` 打不打得通 `lite_mcp_server`，以及 la 的
`probe_readonly()` 在真机上如实报出什么（标定前 depth 应当是 block，不是 pass）。

安全：只碰只读工具，`ReadOnlyGuard` 把 arm/disarm/stop/hold/move_*/夹爪一律拦在本地，
所以即使上层代码写错也不会下发运动指令。被拦的调用会出现在报告的 `blocked` 里，
正常必须是空列表。

用法：
    source runtime/ubuntu_edition/env.sh            # 或直接 export LITE_MCP_URL / LITE_MCP_TOKEN
    python3 qoder_agent/tools/gateway_smoke.py      # 人读
    python3 qoder_agent/tools/gateway_smoke.py --json
    python3 qoder_agent/tools/gateway_smoke.py --fake   # 不连机器人，自检这条脚本本身
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from zhike import protocol  # noqa: E402
from zhike.infrastructure.mcp_gateway import (  # noqa: E402
    DEFAULT_TOKEN_ENV, FALLBACK_TOKEN_ENVS, McpGateway, McpGatewayError)
from zhike.orchestration.mock_run import probe_summary  # noqa: E402

DEFAULT_URL = "http://127.0.0.1:8765/mcp"
TOKEN_FILES = ("/home/txc/lite-community/.work/mcp_token",)
READ_ONLY_TOOLS = ("capabilities", "get_status", "get_joint_state", "get_ee_state",
                   "get_gripper_state", "get_camera_image", "get_depth_image")
MOTION_TOOLS = ("arm", "disarm", "stop", "hold", "move_joints_linear",
                "move_pose_linear", "move_pose_global", "open_gripper",
                "close_gripper", "set_gripper")
# 这几步失败说明链路本身不通；其余（末端/夹爪/相机/深度）失败只降级，不否定网关
REQUIRED_STEPS = ("tools/list", "capabilities", "get_status", "get_joint_state")


class ReadOnlyGuard:
    """网关代理：非只读工具一律本地拒绝，并把尝试记进 blocked。"""

    def __init__(self, inner):
        self.inner = inner
        self.calls = []
        self.blocked = []

    def list_tools(self):
        return self.inner.list_tools()

    def call_tool(self, name, arguments=None, timeout_s=None):
        args = dict(arguments or {})
        if name not in READ_ONLY_TOOLS:
            self.blocked.append({"tool": name, "arguments": args})
            return {"ok": False, "data": None, "images": [], "raw_content": [],
                    "error": {"kind": "smoke_guard",
                              "message": f"{name}: 烟测只允许只读工具"}}
        payload = self.inner.call_tool(name, args, timeout_s=timeout_s)
        self.calls.append({"tool": name,
                           "ok": bool(payload.get("ok")),
                           "error_kind": (payload.get("error") or {}).get("kind")})
        return payload

    def close(self):
        self.inner.close()


def resolve_token(explicit=None):
    if explicit:
        return explicit.strip(), "--token"
    for name in (DEFAULT_TOKEN_ENV,) + FALLBACK_TOKEN_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            return value, name
    for path in TOKEN_FILES:
        target = Path(path)
        if target.is_file():
            value = target.read_text(encoding="utf-8").strip()
            if value:
                return value, f"file:{target.name}"
    return "", "none"


class Block:
    """模拟 SDK 的 content block（.text / .data / .mimeType）。"""

    def __init__(self, text=None, data=None, mime="image/jpeg"):
        self.text, self.data, self.mimeType = text, data, mime


class Result:
    def __init__(self, payload):
        if isinstance(payload, list):
            self.content = payload
        else:
            self.content = [Block(text=json.dumps(payload, ensure_ascii=False))]


FAKE_JOINTS = tuple([f"left_arm_joint{i}" for i in range(1, 8)] + ["left_gripper_joint"]
                    + [f"right_arm_joint{i}" for i in range(1, 8)] + ["right_gripper_joint"])


class FakeTransport:
    """假 SDK 传输层：返回真机原始形状，让 McpGateway 的解析/桥接真的跑一遍。"""

    TOOLS = ("capabilities", "get_status", "get_joint_state", "get_ee_state",
             "get_gripper_state", "arm", "disarm", "hold", "stop",
             "move_joints_linear", "move_pose_linear", "move_pose_global",
             "open_gripper", "close_gripper", "set_gripper", "get_camera_image",
             "get_depth_image")
    JOINTS = tuple(FAKE_JOINTS)

    def __init__(self):
        self.closed = False

    def list_tools_sync(self):
        return list(self.TOOLS)

    def call_tool_sync(self, name, arguments, timeout_s=None):
        if name == "capabilities":
            return Result({"ok": True, "armed": False,
                           "available_modes": ["pose", "joints"], "rate_hz": 30.0,
                           "pose_frame": "world_root", "arms": ["left", "right"],
                           "joint_dim": len(self.JOINTS), "joint_names": list(self.JOINTS),
                           "cameras": ["head"], "interfaces": {}, "planning": {},
                           "tools": list(self.TOOLS)})
        if name == "get_status":
            return Result({"ok": True, "status": {"armed": False, "stopped": True,
                                                  "mode": "idle", "interfaces": {},
                                                  "plan": None,
                                                  "planning": {"in_flight": False},
                                                  "last_plan_error": None,
                                                  "downstream": {}}})
        if name == "get_joint_state":
            return Result({"ok": True, "age_s": 0.03, "stamp_s": 1.0,
                           "joints": {joint: {"position": 0.0, "velocity": None,
                                              "effort": None} for joint in self.JOINTS},
                           "units": {}})
        if name == "get_ee_state":
            return Result({"ok": True, "frame": "world_root",
                           "arms": {side: {"position": [0.0, 0.0, 0.0], "age_s": 0.05}
                                    for side in ("left", "right")}})
        if name == "get_gripper_state":
            return Result({"ok": True, "travel_m": 0.047,
                           "grippers": {"left": {"opening_m": 0.02},
                                        "right": {"opening_m": 0.0}}})
        if name == "get_camera_image":
            # 真机这里是裸 content 列表：元数据文本块 + JPEG 图像块
            return Result([Block(text=json.dumps({"ok": True, "age_s": 0.1,
                                                  "latency_ms": 42, "bytes": 4096,
                                                  "width": 640, "height": 360})),
                           Block(data="aGVhZA==", mime="image/jpeg")])
        if name == "get_depth_image":
            return Result({"ok": False, "reason": "no depth stream (D435i absent)"})
        return Result({"ok": True, "name": name})

    def close(self):
        self.closed = True


def _summarise(name, payload):
    """把每步只读调用压成一行人能扫的字段，字段缺失就如实写 missing。"""
    if not payload.get("ok"):
        err = payload.get("error") or {}
        return "fail", f"{err.get('kind')}: {str(err.get('message'))[:110]}"
    data = payload.get("data") or {}
    if name == "capabilities":
        return "ok", (f"armed={data.get('armed')} frame={data.get('pose_frame')} "
                      f"rate={data.get('rate_hz')} modes={data.get('available_modes')} "
                      f"joint_dim={data.get('joint_dim')} tools={len(data.get('tools') or [])}")
    if name == "get_status":
        status = data.get("status") or {}
        planning = status.get("planning") or {}
        return "ok", (f"armed={status.get('armed')} mode={status.get('mode')} "
                      f"plan_in_flight={bool(status.get('plan'))} "
                      f"planning={planning.get('in_flight')} "
                      f"last_plan_error={status.get('last_plan_error')}")
    if name == "get_joint_state":
        age = data.get("age_s")
        fresh = "fresh" if isinstance(age, (int, float)) and age < 0.2 else "STALE"
        return ("ok" if fresh == "fresh" else "degraded"), (
            f"age_s={age} joints={len(data.get('joints') or {})} {fresh}")
    if name == "get_ee_state":
        arms = data.get("arms") or {}
        return "ok", f"frame={data.get('frame')} arms={sorted(arms)} " \
                     f"age_s={[arms[a].get('age_s') for a in sorted(arms)]}"
    if name == "get_gripper_state":
        return "ok", f"travel_m={data.get('travel_m')} grippers={sorted(data.get('grippers') or {})}"
    if name == "get_camera_image":
        inner = data.get("status") if isinstance(data.get("status"), dict) else data
        return "ok", (f"images={len(payload.get('images') or [])} "
                      f"bytes={inner.get('bytes')} age_s={inner.get('age_s')}")
    return "ok", f"keys={sorted(k for k in data if k != 'ok')[:8]}"


def build_adapter_config(gateway):
    config = json.loads((REPO / "zhike/execution/examples/config.mcp.json")
                        .read_text(encoding="utf-8"))
    mock = json.loads((REPO / "zhike/execution/examples/config.mock.json")
                      .read_text(encoding="utf-8"))
    # profile 仍是 examples 里的 *.mock，只为让 RobotAdapter 过配置校验；不代表真机技能已验证
    config["skills"] = mock["skills"]
    config["gateway"] = gateway
    journal = REPO / "runtime" / "execution" / f"smoke_journal-{os.getpid()}.jsonl"
    journal.parent.mkdir(parents=True, exist_ok=True)
    config["journal"] = {"path": str(journal), "fsync": False, "recover_on_startup": False}
    config.pop("_comment", None)
    return config


def run(url=None, token=None, camera=True, fake=False, as_json=False):
    steps = []
    notes = []
    token = token or ""
    if fake:
        inner = McpGateway(transport=FakeTransport())
        inner.url = "http://fake/mcp（未联网，走同一套解析与桥接）"
        resolved_url, token_source = inner.url, "fake"
    else:
        resolved_url = (url or os.environ.get("LITE_MCP_URL") or DEFAULT_URL).strip()
        token, token_source = resolve_token(token)
        try:
            inner = McpGateway(url=resolved_url, token=token, timeout_s=10.0)
        except McpGatewayError as exc:
            inner = None
            resolved_url = str(exc)
    guard = ReadOnlyGuard(inner) if inner is not None else None

    reachable = guard is not None
    if reachable:
        tools = [str(entry) for entry in (guard.list_tools() or [])]
        tools_error = getattr(inner, "last_error", None)
        missing_ro = [name for name in READ_ONLY_TOOLS if name not in tools]
        steps.append({"step": "tools/list", "status": "ok" if tools else "fail",
                      "detail": (f"{len(tools)} 个工具；只读缺 "
                                 f"{missing_ro or '无'}" if tools
                                 else f"空表：{tools_error or '服务端没返回工具'}")})
    else:
        tools = []
        steps.append({"step": "tools/list", "status": "fail",
                      "detail": f"网关构造失败：{resolved_url}"})

    called = list(READ_ONLY_TOOLS)
    if not camera:
        called.remove("get_camera_image")
    for name in called:
        if not reachable:
            steps.append({"step": name, "status": "skip", "detail": "网关未建立"})
            continue
        timeout = 8.0 if name == "get_camera_image" else 5.0
        args = ({"camera": "head", "max_width": 640, "quality": 60}
                if name == "get_camera_image" else {})
        status, detail = _summarise(name, guard.call_tool(name, args, timeout_s=timeout))
        steps.append({"step": name, "status": status, "detail": detail})
    for step in steps:
        step["required"] = step["step"] in REQUIRED_STEPS

    arm_gate = {"called": False}
    adapter_section = {"ran": False}
    if reachable:
        from zhike.execution import RobotAdapter

        adapter = None
        try:
            adapter = RobotAdapter(build_adapter_config(guard))
            gate = adapter.arm(False)
            arm_gate = {"called": True, "ok": gate.get("ok"),
                        "error_code": gate.get("error_code"),
                        "detail": str(gate.get("detail") or "")[:120]}
            probe = adapter.probe_readonly(int(time.time() * 1000))
            health = protocol.health_snapshot(adapter.health(int(time.time() * 1000)),
                                             ts_ms=int(time.time() * 1000),
                                             mode="mcp")
            adapter_section = {"ran": True, "probe": probe_summary(probe),
                               "probe_ok": bool(probe.get("ok")),
                               "health": health,
                               "notes": list(adapter.config.get("_notes") or [])}
        except Exception as exc:  # noqa: BLE001 - 烟测要把失败如实报出来，不抛栈
            adapter_section = {"ran": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            if adapter is not None:
                adapter.close()

    notes.append("未标定前 depth 只会是 block：像素→world_root 的三维目标不可执行")
    notes.append("技能 profile 取自 examples 的 *.mock，仅用于通过配置校验，不是真机验证")
    if arm_gate.get("called"):
        notes.append("adapter.arm(confirm=False) 在驱动层之前返回 NOT_ARMED：程序里没有自动 arm 路径")

    blocking = [step["step"] for step in steps
                if step["status"] == "fail" and step["required"]]
    advisory = [step["step"] for step in steps
                if step["status"] in ("fail", "degraded") and not step["required"]]
    if not reachable:
        verdict = "unreachable"
    elif blocking:
        verdict = "fail"
    elif advisory:
        verdict = "degraded"
    else:
        verdict = "read-only-ok"
    gaps = adapter_section.get("probe", {}).get("gaps", []) if adapter_section.get("ran") else []
    only_depth_blocked = [item["id"] for item in gaps if item["status"] == "block"] == ["depth"]

    report = {
        "url": resolved_url,
        "token_source": token_source,
        "token_len": 0 if fake else len(token or ""),
        "tools_advertised": len(tools),
        "guard_motion_tools": len(MOTION_TOOLS),
        "steps": steps,
        "arm_gate": arm_gate,
        "adapter": adapter_section,
        "guard_blocked": (guard.blocked if guard else []),
        "guard_calls": (guard.calls if guard else []),
        "reachable": reachable,
        "blocking_steps": blocking,
        "advisory_steps": advisory,
        "verdict": verdict,
        "depth_only_block": only_depth_blocked,
        "notes": notes,
        "safety": "只读烟测：未 arm，未下发任何运动/夹爪/stop 指令",
    }
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        mark = {"ok": "✓", "degraded": "!", "fail": "✗", "skip": "-"}
        print(f"网关 {report['url']}  token={token_source}  "
              f"服务端工具 {report['tools_advertised']} 个")
        for step in steps:
            tag = "" if step["required"] else "  (参考)"
            print(f"  {mark.get(step['status'], '?')} {step['step']:<17} {step['detail']}{tag}")
        if adapter_section.get("ran"):
            summary = adapter_section["probe"]["summary"]
            print(f"  la probe_readonly: ok={adapter_section['probe_ok']} "
                  f"pass={summary.get('pass')} degraded={summary.get('degraded')} "
                  f"block={summary.get('block')}")
            for item in gaps:
                print(f"      [{item['status']}] {item['id']}: {item['detail'][:100]}")
            if only_depth_blocked:
                print("      block 只来自 depth：无 D435i/未标定，符合当前预期")
        elif adapter_section.get("error"):
            print(f"  la probe_readonly: 未跑成 —— {adapter_section['error']}")
        print(f"  arm(False) → {arm_gate.get('error_code', 'n/a')}"
              if arm_gate.get("called") else "  arm(False): 未测")
        print(f"  守卫拦截的运动调用：{len(report['guard_blocked'])} 项"
              f"{'' if not report['guard_blocked'] else ' ← 必须为 0'}")
        for note in notes:
            print(f"  · {note}")
        print(f"  结论：{verdict}（{report['safety']}；真机运动仍未验证）")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="真机 MCP 网关只读烟测（不下发运动）")
    parser.add_argument("--url", default=None, help="默认 $LITE_MCP_URL，再默认 " + DEFAULT_URL)
    parser.add_argument("--token", default=None, help="默认 $LITE_MCP_TOKEN，再默认本机 token 文件")
    parser.add_argument("--no-camera", action="store_true", help="跳过 get_camera_image")
    parser.add_argument("--fake", action="store_true", help="用假传输自检脚本，不联网")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 报告")
    args = parser.parse_args(argv)
    report = run(url=args.url, token=args.token, camera=not args.no_camera,
                 fake=args.fake, as_json=args.json)
    if report["guard_blocked"]:
        print("✗ 守卫拦到运动调用，先查上层代码", file=sys.stderr)
        return 2
    return {"read-only-ok": 0, "degraded": 0}.get(report["verdict"], 1)


if __name__ == "__main__":
    sys.exit(main())
