"""离线 mock 联调跑：protocol 造命令 → RobotAdapter 提交 → 轮询到终态 → 健康快照。

不连机器人、不发运动指令，也不联网；用来证明 txc 的 protocol 骨架和 la 的执行层接口对得上。
`--source fixture` 直接提交 la 自带的联调样例，用来对比两种来源的命令是否等价。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from zhike import protocol
from zhike.execution import RobotAdapter
from zhike.execution.clock import ManualClock

REPO = Path(__file__).resolve().parents[2]
TERMINAL = ("completed", "failed", "cancelled", "unknown", "rejected")
FIXTURES = REPO / "zhike" / "execution" / "examples" / "integration"


def load_config(journal_path=None) -> dict:
    config = json.loads((REPO / "zhike/execution/examples/config.mock.json")
                        .read_text(encoding="utf-8"))
    # 同一路径重复提交会被 la 的 journal 判为幂等重发（直接返回终态），默认按次分开
    target = Path(journal_path or REPO / f"runtime/execution/mock_journal-{os.getpid()}.jsonl")
    target.parent.mkdir(parents=True, exist_ok=True)
    config["journal"] = {"path": str(target), "fsync": False, "recover_on_startup": False}
    return config


def build_command() -> dict:
    """与 la 的 cmd_red_green_1_1.json 同义：红杯左臂、绿杯右臂，两条就绪任务。"""
    tasks = [
        protocol.task_step(task_id="task_red", action="transfer_one", arm="left",
                           source_id="S1", drop_id="D_LEFT",
                           skill_profile="transfer_one.isolated.mock",
                           item_id="cup", target_id="cup_red_01", request_id="req_red",
                           expected_scene_id="scene_fixture_001"),
        protocol.task_step(task_id="task_green", action="transfer_one", arm="right",
                           source_id="S2", drop_id="D_RIGHT",
                           skill_profile="transfer_one.isolated.mock",
                           item_id="cup", target_id="cup_green_01", request_id="req_green",
                           expected_scene_id="scene_fixture_001"),
    ]
    return protocol.command(action="execute_batch", command_id="cmd_orch_mock_batch",
                            session_id="s_orch_mock", order_version=1, created_at_ms=1000,
                            plan_id="plan_orch_mock", tasks=tasks, arm="both",
                            expected_scene_id="scene_fixture_001",
                            confirmation_id="confirm_orch_mock")


def drive(adapter, clock, command_id, step_ms=50, max_steps=4000):
    feedback = adapter.poll(command_id)
    trace = [{"state": feedback.get("state"), "ts_ms": feedback.get("ts_ms")}]
    for _ in range(max_steps):
        if feedback.get("state") in TERMINAL:
            break
        clock.advance(step_ms)
        # Give the executor thread time to consume each virtual-time update.
        # Busy-spinning can exhaust max_steps before the first disk write finishes.
        time.sleep(0.001)
        feedback = adapter.poll(command_id)
        if not trace or trace[-1]["state"] != feedback.get("state"):
            trace.append({"state": feedback.get("state"), "ts_ms": feedback.get("ts_ms")})
    return feedback, trace


def run(source="protocol", journal_path=None, as_json=False, show=True):
    command = (build_command() if source == "protocol"
               else json.loads((FIXTURES / "cmd_red_green_1_1.json")
                               .read_text(encoding="utf-8")))
    checked = protocol.validate_message(command)
    if not checked["ok"]:
        raise SystemExit("协议校验未过: " + "; ".join(checked["errors"]))

    clock = ManualClock()
    config = load_config(journal_path)
    config["clock"] = clock
    adapter = RobotAdapter(config)
    try:
        probe = adapter.probe_readonly()
        accepted = adapter.submit(command, 1000)
        final, trace = drive(adapter, clock, command["command_id"])
        snapshot = protocol.health_snapshot(adapter.health(clock.now_ms()),
                                           ts_ms=clock.now_ms(),
                                           mode=config.get("mode"),
                                           state=final.get("state"))
    finally:
        adapter.close()

    report = {
        "source": source,
        "command_id": command["command_id"],
        "protocol": "ok",
        "mode": config.get("mode"),
        "probe": probe_summary(probe),
        "submitted_state": accepted.get("state"),
        "final_state": final.get("state"),
        "error_code": final.get("error_code"),
        "task_results": [{"task_id": item.get("task_id"), "state": item.get("state"),
                          "elapsed_ms": item.get("elapsed_ms")}
                         for item in final.get("task_results") or []],
        "state_trace": trace,
        "virtual_duration_ms": trace[-1]["ts_ms"] - trace[0]["ts_ms"] if len(trace) > 1 else 0,
        "health": snapshot,
        "note": "mock 结果不代表真机验证；未连接机器人，未下发运动指令",
    }
    if not show:
        return report
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        probe_report = report["probe"]
        print(f"命令 {report['command_id']} 提交={report['submitted_state']} "
              f"终态={report['final_state']}（mode={report['mode']}）")
        for item in report["task_results"]:
            print(f"  任务 {item['task_id']}: {item['state']}")
        print("  状态轨迹: " + " → ".join(step["state"] for step in trace))
        print(f"  虚拟时长: {report['virtual_duration_ms']} ms；只读探测 "
              f"pass={probe_report['summary'].get('pass')} "
              f"degraded={probe_report['summary'].get('degraded')} "
              f"block={probe_report['summary'].get('block')}")
        for item in probe_report["gaps"]:
            print(f"    [{item['status']}] {item['id']}: {item['detail']}")
        print("  " + report["note"])
    return report


def probe_summary(probe: dict) -> dict:
    """只读探测里非 pass 的项要如实带出来，尤其是深度 block。"""
    items = list((probe or {}).get("items") or [])
    return {
        "ok": bool((probe or {}).get("ok")),
        "summary": dict((probe or {}).get("summary") or {}),
        "gaps": [{"id": item.get("id"), "status": item.get("status"),
                  "detail": str(item.get("detail") or "")}
                 for item in items if item.get("status") != "pass"],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="离线 mock 联调跑（不连机器人）")
    parser.add_argument("--source", choices=("protocol", "fixture"), default="protocol")
    parser.add_argument("--journal", default=None, help="账本路径，默认 runtime/execution/")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 报告")
    args = parser.parse_args(argv)
    run(source=args.source, journal_path=args.journal, as_json=args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
