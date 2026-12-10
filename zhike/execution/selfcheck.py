"""一键巡检：能力 + 只读探测 + health + 一条样例任务，输出可交付报告。

用途：开赛前/换机器/改配置后跑一次，确认"离线能力链"没被改坏；
输出 JSON 与 Markdown，直接贴进交接或现场记录。

边界：
- CLI 只在 mock 下运行（不需要网关/真机）；真机请用注入 gateway 的 adapter 分别调用
  `probe_readonly()` / `health()`，不要用 mock 结果冒充真机结论；
- 巡检会提交一条样例命令（mock 驱动、注入时钟），这是为了验证"受理→执行→反馈→账本"整条链，
  不是真机动作。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time

from .adapter import RobotAdapter
from .clock import ManualClock
from .probe import render_markdown as render_probe_markdown

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE_CONFIG = os.path.join(HERE, "examples", "config.mock.json")
TERMINAL = ("completed", "failed", "cancelled", "unknown", "rejected")


def _sample_tasks(capabilities: dict) -> tuple[str, list[dict]]:
    """按能力清单挑样例：能并行就两条（不同臂/不同路线），否则一条。"""

    if capabilities.get("supports_dual_transfer"):
        action = "execute_batch"
        tasks = [
            {"task_id": "selfcheck_red", "action": "transfer_one",
             "target_id": "cup_red_01", "source_id": "S1", "drop_id": "D_LEFT",
             "arm": "left", "skill_profile": "transfer_one.isolated.mock",
             "resources": [], "depends_on": [], "expected_scene_id": "scene_selfcheck",
             "request_id": "req_selfcheck_red"},
            {"task_id": "selfcheck_green", "action": "transfer_one",
             "target_id": "cup_green_01", "source_id": "S2", "drop_id": "D_RIGHT",
             "arm": "right", "skill_profile": "transfer_one.isolated.mock",
             "resources": [], "depends_on": [], "expected_scene_id": "scene_selfcheck",
             "request_id": "req_selfcheck_green"},
        ]
    else:
        action = "execute_task"
        tasks = [
            {"task_id": "selfcheck_single", "action": "transfer_one",
             "target_id": "cup_red_01", "source_id": "S1", "drop_id": "D_LEFT",
             "arm": "left", "skill_profile": "transfer_one.isolated.mock",
             "resources": [], "depends_on": [], "expected_scene_id": "scene_selfcheck",
             "request_id": "req_selfcheck_single"},
        ]
    return action, tasks


def _sample_command(capabilities: dict, command_id: str) -> dict:
    version = capabilities.get("schema_version") or "1.1"
    action, tasks = _sample_tasks(capabilities)
    command = {
        "schema_version": version,
        "command_id": command_id,
        "session_id": "s_selfcheck",
        "order_version": 1,
        "created_at_ms": 1000,
        "action": action,
        "targets": [],
        "arm": "both" if len(tasks) > 1 else "left",
        "grasp_profile": None,
        "expected_scene_id": "scene_selfcheck",
        "confirmation_id": "confirm_selfcheck",
    }
    if version == "1.1":
        command["plan_id"] = "plan_selfcheck"
        command["tasks"] = tasks
    else:  # 1.0 只支持旧形状
        command["action"] = "transfer_one" if len(tasks) == 1 else "dual_transfer"
        command["targets"] = [
            {"item_id": "cup", "source_id": task["source_id"],
             "drop_id": task["drop_id"], "quantity": 1}
            for task in tasks
        ]
        command["grasp_profile"] = "cup_iso_demo"
    return command


def _drive(adapter: RobotAdapter, clock: ManualClock, command_id: str,
           step_ms: int = 100, max_steps: int = 4000) -> dict:
    """推进注入时钟并轮询；每次推进让出一点真实时间，避免主线程把虚拟时间抢跑。"""

    feedback = adapter.poll(command_id)
    for _ in range(max_steps):
        if feedback["state"] in TERMINAL:
            return feedback
        clock.advance(step_ms)
        time.sleep(0.001)
        feedback = adapter.poll(command_id)
    return feedback


def run_selfcheck(config: dict | None = None, *, journal_path: str | None = None,
                  step_ms: int = 50, max_steps: int = 4000) -> dict:
    """跑一遍离线巡检；返回结构化报告，不抛异常（错误进报告）。"""

    source = dict(config or {})
    if not source:
        with open(EXAMPLE_CONFIG, "r", encoding="utf-8") as handle:
            source = json.load(handle)
    source.pop("gateway", None)   # 巡检只跑 mock；gateway 对象不可 JSON 序列化
    source.pop("clock", None)
    clock = ManualClock()
    cfg = json.loads(json.dumps(source))  # 深拷贝，避免改调用方配置
    cfg["clock"] = clock
    cfg["clock_kind"] = "manual"
    cfg.setdefault("mock", {})
    cfg["mock"] = dict(cfg.get("mock") or {})
    if journal_path is None:
        journal_dir = tempfile.mkdtemp(prefix="zhike-selfcheck-")
        journal_path = os.path.join(journal_dir, "journal.jsonl")
    cfg["journal"] = {"path": journal_path, "fsync": False, "recover_on_startup": False}

    mode = str(cfg.get("mode") or cfg.get("driver") or "").lower()
    if mode != "mock":
        raise ValueError(
            "selfcheck 只做离线 mock 巡检；真机请分别调用 probe_readonly() 与 health()，"
            "不要用 mock 样例命令代替现场动作"
        )

    steps: list[dict] = []
    blockers: list[str] = []
    report: dict = {"checked_at_ms": clock.now_ms(), "mode": cfg.get("mode"),
                    "steps": steps, "blockers": blockers, "ok": False}

    adapter = RobotAdapter(cfg)
    try:
        caps = adapter.capabilities()
        steps.append({
            "step": "capabilities",
            "status": "ok",
            "detail": f"mode={caps['mode']} dual={caps['supports_dual_transfer']} "
                      f"max_parallel={caps.get('max_parallel_tasks')} "
                      f"cap_bottle={caps.get('supports_cap_bottle')}",
        })
        report["capabilities"] = caps

        probe_report = adapter.probe_readonly(clock.now_ms())
        steps.append({
            "step": "probe",
            "status": "ok" if probe_report["ok"] else "blocked",
            "detail": f"pass={probe_report['summary']['pass']} "
                      f"degraded={probe_report['summary']['degraded']} "
                      f"block={probe_report['summary']['block']}",
        })
        report["probe"] = probe_report
        if not probe_report["ok"]:
            blockers.append("只读探测存在阻塞项（见 probe.items）")
            blockers.extend(probe_report.get("recommendations") or [])

        command = _sample_command(caps, "cmd_selfcheck")
        if cfg.get("mode") == "mock":
            # 仅 mock：离线巡检需要一个"已 arm"的模拟环境才能验证执行链。
            # 真机绝不会自动 arm；真机巡检只做 probe/health，不提交样例任务。
            adapter.arm(True)
        accepted = adapter.submit(command, clock.now_ms())
        steps.append({
            "step": "submit",
            "status": "ok" if accepted["state"] != "rejected" else "blocked",
            "detail": f"state={accepted['state']} error={accepted.get('error_code')} "
                      f"| {accepted.get('detail')}",
        })
        if accepted["state"] == "rejected":
            blockers.append(f"样例命令被拒绝：{accepted.get('error_code')} "
                            f"{accepted.get('detail')}")
            report["command"] = {"command_id": command["command_id"], "accepted": accepted,
                                 "feedback": None}
        else:
            feedback = _drive(adapter, clock, command["command_id"], step_ms, max_steps)
            steps.append({
                "step": "execute",
                "status": "ok" if feedback["state"] == "completed" else "blocked",
                "detail": f"state={feedback['state']} error={feedback.get('error_code')} "
                          f"| {feedback.get('detail')}",
            })
            if feedback["state"] != "completed":
                blockers.append(f"样例任务未完成（{feedback['state']}）："
                                f"{feedback.get('detail')}")
            report["command"] = {"command_id": command["command_id"],
                                 "accepted": accepted, "feedback": feedback}

        health = adapter.health(clock.now_ms())
        critical = [alert for alert in health.get("alerts") or []
                    if alert.get("severity") == "critical"]
        steps.append({
            "step": "health",
            "status": "ok" if not critical else "blocked",
            "detail": f"alerts={len(health.get('alerts') or [])} critical={len(critical)} "
                      f"in_flight={len(health.get('in_flight') or [])}",
        })
        report["health"] = health
        if critical:
            blockers.append(f"健康快照有 {len(critical)} 条 critical 告警")

        records = adapter.journal.all_records()
        unknown = [record for record in records.values()
                   if record.get("state") == "unknown"]
        report["journal"] = {"path": journal_path, "commands": len(records),
                             "unknown": len(unknown)}
        steps.append({
            "step": "journal",
            "status": "ok" if not unknown else "blocked",
            "detail": f"commands={len(records)} unknown={len(unknown)}",
        })
        if unknown:
            blockers.append("账本里存在 unknown 命令：需人工核对，禁止自动重放")

        report["ok"] = (not blockers)
    finally:
        adapter.close()
    report["checked_at_ms"] = clock.now_ms()
    return report


def render_markdown(report: dict, probe_markdown: str | None = None) -> str:
    if probe_markdown is None and report.get("probe"):
        probe_markdown = render_probe_markdown(report["probe"])
    lines = ["# 执行版块离线巡检报告", ""]
    lines.append(f"- 模式：{report.get('mode')}　结论："
                 f"{'通过' if report.get('ok') else '存在阻塞项'}")
    lines.append("")
    lines.append("## 步骤")
    lines.append("")
    lines.append("| 步骤 | 状态 | 说明 |")
    lines.append("|---|---|---|")
    for step in report.get("steps", []):
        lines.append(f"| {step['step']} | {step['status']} | {step['detail']} |")
    caps = report.get("capabilities") or {}
    if caps:
        lines.extend(["", "## 能力清单（未验证项保持 false）", ""])
        lines.append(f"- mode={caps.get('mode')} schema={caps.get('schema_version')}")
        lines.append(f"- supported_actions={caps.get('supported_actions')}")
        lines.append(f"- supports_stop={caps.get('supports_stop')} "
                     f"supports_bimanual_hold={caps.get('supports_bimanual_hold')}")
        lines.append(f"- supports_dual_transfer={caps.get('supports_dual_transfer')} "
                     f"max_parallel_tasks={caps.get('max_parallel_tasks')}")
        lines.append(f"- supports_cap_bottle={caps.get('supports_cap_bottle')} "
                     f"validated_profiles={caps.get('validated_skill_profiles')}")
        lines.append(f"- motion_submission_mode={caps.get('motion_submission_mode')} "
                     f"dual_arm_mode={caps.get('dual_arm_mode')}")
        for note in caps.get("notes") or []:
            lines.append(f"- note: {note}")
    if report.get("blockers"):
        lines.extend(["", "## 阻塞项", ""])
        for text in report["blockers"]:
            lines.append(f"- {text}")
    if report.get("command"):
        feedback = report["command"].get("feedback") or {}
        lines.extend(["", "## 样例命令", ""])
        lines.append(f"- command_id={report['command']['command_id']} "
                     f"state={feedback.get('state')} error={feedback.get('error_code')}")
        for item in feedback.get("task_results") or []:
            lines.append(f"  - {item.get('task_id')}: {item.get('state')} "
                         f"{item.get('error_code') or ''}")
    if probe_markdown:
        lines.extend(["", "## 只读探测明细", "", probe_markdown.strip()])
    lines.extend(["", "> mock 巡检通过不代表真机可用；真机结论必须来自现场记录。"])
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="执行版块离线巡检（mock，一键）")
    parser.add_argument("--config", default=None, help="配置文件；默认 examples/config.mock.json")
    parser.add_argument("--json", default=None, help="把报告写成 JSON")
    parser.add_argument("--out", default=None, help="把 Markdown 报告写成文件")
    args = parser.parse_args(argv)

    config = None
    if args.config:
        with open(args.config, "r", encoding="utf-8") as handle:
            config = json.load(handle)
    try:
        report = run_selfcheck(config)
    except ValueError as exc:
        print(f"巡检未运行：{exc}")
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI 不抛堆栈，给人看清原因
        print(f"巡检失败：{type(exc).__name__}: {exc}")
        return 2
    probe_markdown = render_probe_markdown(report["probe"]) if report.get("probe") else None
    markdown = render_markdown(report, probe_markdown)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, default=str)
        print(f"JSON 报告已写入 {args.json}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(markdown)
        print(f"Markdown 报告已写入 {args.out}")
    if not args.json and not args.out:
        print(markdown)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
