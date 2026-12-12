"""热测：桥 → /api/event → 物理 800×800 屏。一次性脚本，不入库。"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
SHOTS = str(REPO / "runtime" / "hot_test")
URL = "http://127.0.0.1:8770"


def shot(name):
    out = os.path.join(SHOTS, f"panel_{name}.png")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-f", "x11grab", "-video_size", "800x800", "-i", ":1+2560,0",
                    "-frames:v", "1", "-y", out], check=True,
                   env={**os.environ, "DISPLAY": ":1"})
    state = json.loads(urllib.request.urlopen(URL + "/api/state", timeout=3).read())
    print(f"  [shot] {name:14s} state={state['state']:9s} expr={state['expression']} "
          f"headline={state['headline']!r} reason={state['reason']!r} "
          f"items={[i['item_id'] for i in state['items']]}")
    return out


def event(evt):
    req = urllib.request.Request(URL + "/api/event",
                                 data=json.dumps(evt, ensure_ascii=False).encode(),
                                 method="POST")
    req.add_header("Content-Type", "application/json")
    return json.loads(urllib.request.urlopen(req, timeout=3).read())


def main():
    from zhike import protocol
    from zhike.execution import RobotAdapter
    from zhike.execution.clock import ManualClock
    from zhike.infrastructure.mcp_gateway import McpGateway
    from zhike.infrastructure.robot_link import RobotLink, ScreenSink
    from zhike.orchestration.mock_run import build_command, load_config

    sink = ScreenSink(url=URL)
    print("== A) mock 反馈驱动：下单 → 执行 → 桥自己发 done ==")
    event({"type": "reset"})
    event({"type": "visitor_detected"})
    event({"type": "order_updated", "order_version": 11, "items": [
        {"item_id": "cup", "label": "纸杯", "quantity": 2, "source_id": "S1", "stock": "ok"}]})
    time.sleep(0.6)
    shot("a1_order")
    event({"type": "confirmed"})
    time.sleep(0.6)
    shot("a2_executing")

    clock = ManualClock()
    config = load_config()
    config["clock"] = clock
    adapter = RobotAdapter(config)
    link = RobotLink(adapter, sink=sink, clock=lambda: clock.now_ms())
    command = build_command()
    print("  validate:", protocol.validate_message(command)["ok"])
    link.register(command["command_id"], None, command=True)
    for task in command["tasks"]:
        link.register(task["task_id"], "cup")
    accepted = adapter.submit(command, clock.now_ms())
    print("  submit:", accepted.get("state"))
    rounds = 0
    while link.pending() and rounds < 3000:
        clock.advance(50)
        link.poll()
        rounds += 1
    print(f"  rounds={rounds} pending={link.pending()} pushed={[p['event'] for p in sink.pushed]}")
    time.sleep(0.8)
    shot("a3_done")
    adapter.close()

    print("== B) 失败反馈：桥发 miss，屏上保留清单 + 原文原因 ==")
    event({"type": "reset"})
    event({"type": "order_updated", "order_version": 12, "items": [
        {"item_id": "water", "label": "瓶装水", "quantity": 1, "source_id": "S2", "stock": "ok"}]})
    event({"type": "confirmed"})
    time.sleep(0.6)
    shot("b1_executing")
    link2 = RobotLink(adapter=None, sink=sink, clock=lambda: int(time.time() * 1000))
    link2.register("cmd_live_1", "water")
    link2.on_feedback("cmd_live_1", {"state": "failed", "error_code": "GRASP_EMPTY",
                                     "detail": "夹爪未触达：空抓"})
    time.sleep(0.8)
    shot("b2_miss")
    print("  errors:", sink.errors)

    print("== C) 真机 MCP 只读：status / probe / health 都不许改屏 ==")
    before = json.loads(urllib.request.urlopen(URL + "/api/state", timeout=3).read())
    sys.path.insert(0, str(REPO / "qoder_agent" / "tools"))
    from gateway_smoke import ReadOnlyGuard      # 本地拦掉 arm/move/stop，物理侧不可能被动

    gw = ReadOnlyGuard(McpGateway(url="http://127.0.0.1:8765/mcp", timeout_s=8.0))
    mcp_cfg = json.loads((REPO / "zhike/execution/examples/config.mcp.json").read_text())
    mcp_cfg["skills"] = load_config()["skills"]
    mcp_cfg["gateway"] = gw
    mcp_cfg["journal"] = {"path": str(REPO / "runtime/execution/hot_journal.jsonl"),
                          "fsync": False, "recover_on_startup": False}
    live = RobotAdapter(mcp_cfg)
    link3 = RobotLink(live, sink=sink, clock=lambda: int(time.time() * 1000))
    st = link3.status()
    print("  status keys:", sorted(st)[:8])
    print("  arm(False):", {k: link3.arm(False).get(k) for k in ("ok", "error_code")})
    pr = link3.probe()
    counts = {}
    for entry in pr.get("items", []):
        counts[entry.get("status")] = counts.get(entry.get("status"), 0) + 1
    print("  probe:", pr.get("ok"), counts, "summary=", pr.get("summary"))
    for entry in pr.get("items", []):
        if entry.get("status") != "pass":
            print(f"    - {entry['id']:16s} {entry['status']:8s} {entry.get('detail','')[:70]}")
    hp = link3.health()
    print("  health advisory_only:", hp.get("advisory_only"), "alerts:",
          [a.get("code") for a in hp.get("alerts", [])])
    after = json.loads(urllib.request.urlopen(URL + "/api/state", timeout=3).read())
    print("  屏状态未被动过:", before["state"] == after["state"], before["state"], "->", after["state"])
    print("  桥总共推给屏的事件:", [p["event"] for p in sink.pushed])
    print("  网关调用:", [(c["tool"], c["ok"]) for c in gw.calls])
    print("  守卫拦截:", [b["tool"] for b in gw.blocked])
    live.close()


if __name__ == "__main__":
    main()
