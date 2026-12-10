"""测试共用工具：加载示例配置、构造命令、推进注入时钟。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from zhike.execution.clock import ManualClock  # noqa: E402

EXAMPLE_CONFIG = os.path.join(REPO, "zhike", "execution", "examples", "config.mock.json")
TERMINAL = ("completed", "failed", "cancelled", "unknown", "rejected")


def example_config() -> dict:
    with open(EXAMPLE_CONFIG, "r", encoding="utf-8") as handle:
        return json.load(handle)


def make_adapter(tmpdir: str | None = None, **overrides):
    """构造 mock adapter；账本写到临时目录，避免污染 runtime/。"""

    from zhike.execution import RobotAdapter

    tmpdir = tmpdir or tempfile.mkdtemp(prefix="zhike-exec-")
    config = example_config()
    clock = ManualClock()
    config["clock"] = clock
    config["journal"] = {
        "path": os.path.join(tmpdir, "journal.jsonl"),
        "fsync": False,
        "recover_on_startup": bool(overrides.pop("recover_on_startup", False)),
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(config.get(key), dict):
            merged = dict(config[key])
            merged.update(value)
            config[key] = merged
        else:
            config[key] = value
    adapter = RobotAdapter(config)
    return adapter, clock, config


def run_until_terminal(adapter, clock, command_id: str, step_ms: int = 50,
                       max_steps: int = 4000) -> dict:
    feedback = adapter.poll(command_id)
    for _ in range(max_steps):
        if feedback["state"] in TERMINAL:
            return feedback
        clock.advance(step_ms)
        time.sleep(0.001)
        feedback = adapter.poll(command_id)
    return feedback


def task(task_id: str, source_id: str, drop_id: str | None, arm: str,
         profile: str = "transfer_one.isolated.mock", action: str = "transfer_one",
         item_id: str | None = None, target_id: str | None = None,
         partner_target_id: str | None = None) -> dict:
    return {
        "task_id": task_id,
        "request_id": f"req_{task_id}",
        "action": action,
        "target_id": target_id or f"obj_{task_id}",
        "partner_target_id": partner_target_id,
        "source_id": source_id,
        "drop_id": drop_id,
        "arm": arm,
        "depends_on": [],
        "resources": [],
        "skill_profile": profile,
        "expected_scene_id": "scene_1",
        "item_id": item_id,
    }


def batch_command(command_id: str, tasks: list[dict], version: str = "1.1",
                  plan_id: str = "plan_1") -> dict:
    return {
        "schema_version": version,
        "command_id": command_id,
        "session_id": "s_test",
        "order_version": 1,
        "created_at_ms": 1000,
        "action": "execute_batch" if len(tasks) > 1 else "execute_task",
        "plan_id": plan_id,
        "tasks": tasks,
        "targets": [],
        "arm": "both",
        "grasp_profile": None,
        "expected_scene_id": "scene_1",
        "confirmation_id": "confirm_1",
    }


def legacy_command(command_id: str, action: str = "transfer_one", version: str = "1.0",
                   grasp_profile: str = "cup_iso_demo", targets: list | None = None,
                   arm: str = "auto") -> dict:
    return {
        "schema_version": version,
        "command_id": command_id,
        "session_id": "s_test",
        "order_version": 1,
        "created_at_ms": 5000,
        "action": action,
        "targets": targets or [{"item_id": "cup", "source_id": "S1", "drop_id": "D_LEFT",
                               "quantity": 1}],
        "arm": arm,
        "grasp_profile": grasp_profile,
        "expected_scene_id": "scene_1",
        "confirmation_id": "confirm_1",
    }
