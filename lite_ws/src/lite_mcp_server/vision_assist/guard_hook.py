"""guard 预留接入（只读）：guard 目前不随本服务安装。

为什么不装：guard 的判定依赖"手在不在走廊带里"的稳定输出，现场还不稳定；
但它将来要接的东西（MCP get_status、hand/1、相机帧）本服务全都有，所以现在
只把**接口**留好——外部的 guard 进程按自己的节奏跑，把每帧 ``guard/1`` 决策
原子写进一个 JSON 文件；本服务只读这个文件，回报新鲜度与动作建议。

文件契约（与 zhike vision/guard.py 的 stdout 输出同构）：

    {"ok": true, "schema": "guard/1", "ts": <epoch 秒>,
     "phase": "IDLE|PREFLIGHT|MOVING|HOLD|HANDOVER|FAULT",
     "phase_source": "mcp|override|default",
     "gate": "CLEAR|CAUTION|BLOCK",
     "action": "none|slow|hold|disarm",
     "speed_scale": 1.0,
     "reason": "...", "evidence": {...}, "counters": {...}, "warnings": [...]}

安全边界：本模块**只读文件，从不发指令**，不调 hold/disarm，不写决策文件。
将来接入时，控制侧按这里的 gate/action 自行执行（例如 BLOCK+hold → hold()）。
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from .config import GuardConfig

GUARD_SCHEMA = "guard/1"
GATES = ("CLEAR", "CAUTION", "BLOCK")
ACTIONS = ("none", "slow", "hold", "disarm")
PHASES = ("IDLE", "PREFLIGHT", "MOVING", "HOLD", "HANDOVER", "FAULT")


def status(cfg: GuardConfig) -> dict:
    """读 guard 决策文件并给出新鲜度/合法性判断。文件不存在=未接入（正常态）。"""
    path = os.path.abspath(os.path.expanduser(cfg.decision_file or ""))
    out: dict[str, Any] = {
        "installed": False,
        "decision_file": path,
        "schema_expected": GUARD_SCHEMA,
        "note": ("guard is not installed by this service; it is a reserved, read-only hook. "
                 "Run guard separately with its --decision-file pointed at decision_file."),
    }
    if not path or not os.path.isfile(path):
        return out

    out["installed"] = True
    try:
        with open(path, "r", encoding="utf-8") as f:
            decision = json.load(f)
    except Exception as exc:
        out.update({"fresh": False, "error": f"{type(exc).__name__}: {exc}",
                    "warnings": ["decision file exists but is unreadable or not valid JSON"]})
        return out
    if not isinstance(decision, dict):
        out.update({"fresh": False, "error": "decision file is not a JSON object",
                    "warnings": ["unexpected decision file content"]})
        return out

    warnings: list[str] = []
    if str(decision.get("schema", "")) != GUARD_SCHEMA:
        warnings.append(f"schema mismatch: expected {GUARD_SCHEMA!r}, "
                        f"got {decision.get('schema')!r}")
    gate = str(decision.get("gate", "")).upper()
    action = str(decision.get("action", "")).lower()
    phase = str(decision.get("phase", "")).upper()
    if gate and gate not in GATES:
        warnings.append(f"unknown gate {gate!r}")
    if action and action not in ACTIONS:
        warnings.append(f"unknown action {action!r}")
    if phase and phase not in PHASES:
        warnings.append(f"unknown phase {phase!r}")

    # 新鲜度：优先用决策里的 ts，缺失时退回文件 mtime；两者都按"落后于现在"处理
    age_s: float | None = None
    try:
        ts = float(decision.get("ts"))
        age_s = max(0.0, time.time() - ts)
    except Exception:
        try:
            age_s = max(0.0, time.time() - os.path.getmtime(path))
            warnings.append("decision has no numeric ts; freshness uses file mtime")
        except OSError:
            warnings.append("cannot determine decision freshness")

    fresh = age_s is not None and age_s <= float(cfg.stale_after_s)
    if age_s is not None and not fresh:
        warnings.append(f"decision is stale: age {age_s:.1f}s > "
                        f"stale_after_s {cfg.stale_after_s:.1f}s")

    out.update({
        "fresh": fresh,
        "age_s": None if age_s is None else round(age_s, 1),
        "gate": gate or None,
        "action": action or None,
        "phase": phase or None,
        "speed_scale": decision.get("speed_scale"),
        "reason": decision.get("reason"),
        "decision": decision,
        "warnings": warnings,
    })
    return out
