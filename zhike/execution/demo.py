"""执行版块自检入口：python -m zhike.execution.demo --mode mock。

只做离线演示：mock 驱动 + 注入时钟，不连接真机、不需要 ROS2、不发送任何真实运动命令。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from .adapter import RobotAdapter
from .clock import ManualClock

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(HERE, "examples")
DEFAULT_CONFIG = os.path.join(EXAMPLES, "config.mock.json")
TERMINAL = ("completed", "failed", "cancelled", "unknown", "rejected")


def load_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def make_command(config: dict, scenario: str) -> dict:
    version = config["protocol_version"]
    if scenario == "dual":
        return {
            "schema_version": version,
            "command_id": "cmd_demo_dual",
            "session_id": "s_demo",
            "order_version": 1,
            "created_at_ms": 1000,
            "action": "execute_batch",
            "plan_id": "plan_demo",
            "tasks": [
                {
                    "task_id": "task_red", "request_id": "req_red", "action": "transfer_one",
                    "target_id": "cup_red_01", "partner_target_id": None,
                    "source_id": "S1", "drop_id": "D_LEFT", "arm": "left",
                    "depends_on": [], "resources": ["arm:left", "source:S1", "drop:D_LEFT"],
                    "skill_profile": "transfer_one.isolated.mock", "expected_scene_id": "scene_1",
                },
                {
                    "task_id": "task_green", "request_id": "req_green", "action": "transfer_one",
                    "target_id": "cup_green_01", "partner_target_id": None,
                    "source_id": "S2", "drop_id": "D_RIGHT", "arm": "right",
                    "depends_on": [], "resources": ["arm:right", "source:S2", "drop:D_RIGHT"],
                    "skill_profile": "transfer_one.isolated.mock", "expected_scene_id": "scene_1",
                },
            ],
            "targets": [],
            "arm": "both",
            "grasp_profile": None,
            "expected_scene_id": "scene_1",
            "confirmation_id": "confirm_demo",
        }
    if scenario == "shared":
        return {
            "schema_version": version,
            "command_id": "cmd_demo_shared",
            "session_id": "s_demo",
            "order_version": 2,
            "created_at_ms": 2000,
            "action": "execute_batch",
            "plan_id": "plan_demo_shared",
            "tasks": [
                {
                    "task_id": "task_water_a", "request_id": "req_water", "action": "transfer_one",
                    "target_id": "water_01", "partner_target_id": None,
                    "source_id": "S3", "drop_id": "D_CENTER", "arm": "left",
                    "depends_on": [], "resources": ["arm:left", "source:S3"],
                    "skill_profile": "transfer_one.mock", "expected_scene_id": "scene_2",
                },
                {
                    "task_id": "task_water_b", "request_id": "req_water", "action": "transfer_one",
                    "target_id": "water_02", "partner_target_id": None,
                    "source_id": "S3", "drop_id": "D_CENTER", "arm": "right",
                    "depends_on": [], "resources": ["arm:right", "source:S3"],
                    "skill_profile": "transfer_one.mock", "expected_scene_id": "scene_2",
                },
            ],
            "targets": [],
            "arm": "both",
            "grasp_profile": None,
            "expected_scene_id": "scene_2",
            "confirmation_id": "confirm_demo",
        }
    if scenario == "cap":
        return {
            "schema_version": version,
            "command_id": "cmd_demo_cap",
            "session_id": "s_demo",
            "order_version": 3,
            "created_at_ms": 3000,
            "action": "execute_task",
            "plan_id": "plan_demo_cap",
            "tasks": [
                {
                    "task_id": "task_cap_bottle", "request_id": "req_bottle", "action": "cap_bottle",
                    "target_id": "bottle_01", "partner_target_id": "cap_01",
                    "source_id": "S1", "drop_id": None, "arm": "left",
                    "depends_on": [], "resources": ["arm:left", "fixture:F_CAP"],
                    "skill_profile": "cap_bottle.mock", "expected_scene_id": "scene_3",
                },
            ],
            "targets": [],
            "arm": "left",
            "grasp_profile": None,
            "expected_scene_id": "scene_3",
            "confirmation_id": None,
        }
    if scenario == "legacy":
        return {
            "schema_version": version,
            "command_id": "cmd_demo_legacy",
            "session_id": "s_demo",
            "order_version": 1,
            "created_at_ms": 4000,
            "action": "transfer_one",
            "targets": [{"item_id": "water", "source_id": "S3", "drop_id": "D_CENTER",
                         "quantity": 1}],
            "arm": "auto",
            "grasp_profile": "water_demo",
            "expected_scene_id": "scene_4",
            "confirmation_id": "confirm_demo",
        }
    raise SystemExit(f"未知 scenario: {scenario}")


def drive(adapter: RobotAdapter, clock: ManualClock, command_id: str, step_ms: int,
          max_steps: int, stop_after: int | None = None) -> dict:
    shown = None
    feedback = adapter.poll(command_id)
    for step in range(max_steps):
        if stop_after is not None and step == stop_after:
            stop_feedback = adapter.request_stop(command_id)
            print(f"  停止请求 -> state={stop_feedback['state']} "
                  f"error={stop_feedback.get('error_code')} | {stop_feedback['detail']}")
        feedback = adapter.poll(command_id)
        if feedback["state"] != shown:
            shown = feedback["state"]
            print(f"  [{clock.now_ms():>6} ms] state={shown} error={feedback.get('error_code')}"
                  f" | {feedback.get('detail')}")
            for item in feedback.get("task_results") or []:
                print(f"      - {item['task_id']}: {item['state']}"
                      f" {item.get('error_code') or ''} {item.get('detail') or ''}")
        if shown in TERMINAL:
            return feedback
        clock.advance(step_ms)
        time.sleep(0.002)
    print(f"  超过 {max_steps} 步仍未到终态：按未知处理（禁止假装完成）")
    return feedback


def _print_health(adapter: RobotAdapter, clock: ManualClock, label: str) -> None:
    snapshot = adapter.health(clock.now_ms())
    keys = ("available", "armed", "stopped", "plan_progress", "in_flight", "alerts")
    print(f"\n-- health（{label}，只读、只建议，不自动 hold/stop）--")
    print(json.dumps({key: snapshot.get(key) for key in keys}, ensure_ascii=False, indent=2))


def scenario_artifact(config: dict) -> None:
    import hashlib
    import tempfile

    adapter = RobotAdapter(config)
    outdir = os.path.join(HERE, "..", "..", "runtime", "execution", "demo_artifacts")
    outdir = os.path.abspath(outdir)
    os.makedirs(outdir, exist_ok=True)
    samples = {
        "pose_world.json": {
            "coordinate_frame": "world_root", "coordinate_convention": "world_root",
            "unit": "m", "position_m": [0.31, 0.02, 0.18],
            "orientation_xyzw": [0.0, 0.0, 0.0, 1.0],
            "calibration_revision": "cal_demo_v1",
        },
        "trace_2d.json": {
            "coordinate_convention": "image_uv", "unit": "px",
            "points": [[320, 240], [330, 250]],
        },
    }
    cfg = dict(config)
    cfg["hardware_profile"] = dict(cfg.get("hardware_profile") or {},
                                   calibration_revision="cal_demo_v1")
    for name, payload in samples.items():
        path = os.path.join(outdir, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        blob = open(path, "rb").read()
        artifact = {
            "schema_version": cfg["protocol_version"],
            "request_id": f"req_{name}", "session_id": "s_demo", "turn_id": "t_1",
            "order_version": 1, "scene_id": "scene_demo", "frame_ids": ["f1"],
            "task_type": "pose_target", "raw_path": path,
            "content_sha256": hashlib.sha256(blob).hexdigest(),
            "media_type": "application/json", "format_version": "physbrain.pose.v1",
            "coordinate_convention": payload["coordinate_convention"],
            "status": "validated",
        }
        fresh = RobotAdapter(cfg)
        result = fresh.inspect_artifact(artifact, {"calibration_revision": "cal_demo_v1"})
        print(f"{name}: status={result['status']} profile={result['profile_id']}")
        print(f"    reason={result['reason']}")
        fresh.close()
    adapter.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="知客执行版块 mock 自检")
    parser.add_argument("--mode", default="mock", choices=["mock"])
    parser.add_argument("--scenario", default="dual",
                        choices=["dual", "shared", "cap", "legacy", "stop", "artifact",
                                 "health"])
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--journal", default=None,
                        help="账本路径；默认按包位置放在 <repo>/runtime/execution/journal.jsonl")
    parser.add_argument("--step-ms", type=int, default=100)
    parser.add_argument("--max-steps", type=int, default=600)
    args = parser.parse_args(argv)

    config = load_json(args.config)
    config["clock_kind"] = "manual"
    config["clock_start_ms"] = 0
    journal_cfg = dict(config.get("journal") or {})
    if args.journal:
        journal_cfg["path"] = args.journal
    else:
        runtime_dir = os.path.abspath(os.path.join(HERE, "..", "..", "runtime", "execution"))
        journal_cfg["path"] = os.path.join(runtime_dir, f"demo_journal_{os.getpid()}.jsonl")
    journal_cfg["recover_on_startup"] = False
    config["journal"] = journal_cfg
    if args.scenario == "legacy":
        config["protocol_version"] = "1.0"

    print(f"== 知客执行版块 demo（mode={args.mode}, scenario={args.scenario}）==")
    if args.scenario == "artifact":
        scenario_artifact(config)
        return 0

    clock = ManualClock()
    config["clock"] = clock
    adapter = RobotAdapter(config)
    caps = adapter.capabilities()
    print(f"协议版本={caps.get('schema_version')} mode={caps['mode']} "
          f"max_parallel_tasks={caps.get('max_parallel_tasks')} "
          f"dual={caps['supports_dual_transfer']} cap={caps.get('supports_cap_bottle')}")
    print(f"motion_submission_mode={caps.get('motion_submission_mode')} "
          f"dual_arm_mode={caps.get('dual_arm_mode')}")
    print(f"validated_skill_profiles={caps.get('validated_skill_profiles')}")
    for note in caps.get("notes") or []:
        print(f"  note: {note}")

    command_scenario = "dual" if args.scenario in ("stop", "health") else args.scenario
    command = make_command(config, command_scenario)
    if args.scenario == "health":
        feedback = adapter.submit(command, 1000)
        print(f"\nsubmit -> state={feedback['state']}")
        clock.advance(200)
        clock.advance(200)
        _print_health(adapter, clock, "运行中")
        feedback = drive(adapter, clock, command["command_id"], args.step_ms, args.max_steps)
        _print_health(adapter, clock, "结束后")
        adapter.close()
        return 0 if feedback["state"] in ("completed", "cancelled") else 1
    feedback = adapter.submit(command, 1000)
    print(f"\nsubmit -> state={feedback['state']} error={feedback.get('error_code')}")
    print(f"  {feedback['detail']}")
    if feedback["state"] not in TERMINAL:
        feedback = drive(adapter, clock, command["command_id"], args.step_ms, args.max_steps,
                         stop_after=2 if args.scenario == "stop" else None)
    if args.scenario == "dual":
        submissions = adapter.driver.transport().submissions
        merged = [item for item in submissions
                  if len({arm for arm in item["arms"] if arm}) == 2]
        print(f"\n联合关节目标（同一 named 含两臂）出现 {len(merged)} 次：")
        for item in merged[:3]:
            print(f"  {item['stage']}: joints={sorted(item['named'])}")
    print("\n账本：" + config["journal"]["path"])
    adapter.close()
    if args.scenario == "shared":
        # 共享交付位被拒绝正是本场景要演示的结果
        return 0 if feedback["state"] == "rejected" else 1
    return 0 if feedback["state"] in ("completed", "cancelled") else 1


if __name__ == "__main__":
    sys.exit(main())
