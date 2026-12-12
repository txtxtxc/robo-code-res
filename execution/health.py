"""健康快照与看门狗规则。

用途：给调度层（txc）一个低成本、可轮询的观测面，用于"安全监督器"这类应用。
边界：
- 只读、只给建议（alerts），**不自动调用 hold/stop/arm**，也不自动重发命令；
- 不改变任何能力字段，不依赖协议新增字段（协议仍是 txc 的 protocol.py）；
- 每条建议都注明需要人来确认，避免把"监控"写成"自动急停"。
"""

from __future__ import annotations

DEFAULT_HEALTH = {
    "planning_stuck_s": 10.0,
    "progress_stall_s": 8.0,
    "in_flight_warn_s": 120.0,
    "timeout_s": 2.0,
    "include_gripper": True,
}

SEVERITY_ORDER = {"critical": 0, "warn": 1, "info": 2}

STALE_GRIPPER_PHASES = ("no_feedback", "stale_feedback")


def _alert(code: str, severity: str, detail: str, suggested_action: str) -> dict:
    return {
        "code": code,
        "severity": severity,
        "detail": detail,
        "suggested_action": suggested_action,
        "advisory_only": True,
    }


def evaluate_alerts(*, status: dict | None, grippers: dict | None, in_flight: list[dict],
                    unknown_commands: int, progress_stalled_s: float | None,
                    config: dict | None, now_ms: int) -> list[dict]:
    """按固定规则给出告警；不产生任何动作。

    规则表（也写在 SKILL_CATALOG.md / README）：
      DRIVER_UNREACHABLE   status 取不到            critical  人工核对，勿盲发
      PLAN_ERROR           last_plan_error 非空     critical  查规划后端，勿重试循环
      NOT_ARMED_WITH_RUN   有在途任务但未 arm       critical  人工核对（stop 后不会自动 arm）
      GRIPPER_ABORTED      夹爪护栏触发             critical  人工复核，勿循环重用
      PLANNING_STUCK       planning 超过阈值        warn      建议 hold/stop，由人决定
      PROGRESS_STALLED     progress 长时间不变      warn      建议 hold/stop，由人决定
      GRIPPER_STALE        夹爪反馈异常             warn      查反馈链路，禁止重试闭合
      UNKNOWN_IN_FLIGHT    存在状态未知命令         warn      待核对，禁止自动重放
      STOPPED              服务端已停止             info      需现场人员重新 arm
    """

    cfg = dict(DEFAULT_HEALTH)
    cfg.update(config or {})
    alerts: list[dict] = []

    if status is None:
        alerts.append(_alert("DRIVER_UNREACHABLE", "critical",
                             "取不到 get_status：链路或服务不可用",
                             "manual_review"))
        return alerts

    in_flight = list(in_flight or [])
    active = [item for item in in_flight
              if item.get("state") in ("accepted", "running")]
    armed = status.get("armed")
    stopped = bool(status.get("stopped"))

    if stopped:
        alerts.append(_alert("STOPPED", "info",
                             "服务端已停止并解除 arm（停止≠立即机械停住）",
                             "manual_rearm"))
    if armed is False and active:
        alerts.append(_alert("NOT_ARMED_WITH_RUN", "critical",
                             f"有 {len(active)} 个在途任务，但服务端未 arm",
                             "manual_review"))

    plan_error = status.get("last_plan_error")
    if plan_error:
        alerts.append(_alert("PLAN_ERROR", "critical",
                             f"last_plan_error={plan_error}",
                             "check_planner_no_retry_loop"))

    planning = status.get("planning") or {}
    if isinstance(planning, dict) and planning:
        elapsed = planning.get("elapsed_s")
        try:
            elapsed_value = float(elapsed or 0.0)
        except (TypeError, ValueError):
            elapsed_value = 0.0
        if elapsed_value > float(cfg["planning_stuck_s"]):
            alerts.append(_alert("PLANNING_STUCK", "warn",
                                 f"规划已持续 {elapsed_value:.1f}s（阈值 {cfg['planning_stuck_s']}s）",
                                 "hold_or_stop_manual"))

    if progress_stalled_s is not None and active:
        if progress_stalled_s > float(cfg["progress_stall_s"]):
            alerts.append(_alert("PROGRESS_STALLED", "warn",
                                 f"plan.progress 已有 {progress_stalled_s:.1f}s 未变化",
                                 "hold_or_stop_manual"))

    long_running = [item for item in active
                    if int(item.get("age_ms") or 0) > float(cfg["in_flight_warn_s"]) * 1000]
    if long_running:
        alerts.append(_alert("LONG_RUNNING", "info",
                             f"{len(long_running)} 个任务运行超过 {cfg['in_flight_warn_s']}s",
                             "manual_review"))

    arms = (grippers or {}).get("arms") or {}
    for arm, entry in arms.items():
        phase = str(entry.get("phase") or "")
        if phase in STALE_GRIPPER_PHASES:
            alerts.append(_alert("GRIPPER_STALE", "warn",
                                 f"{arm} 夹爪反馈异常（{phase}）",
                                 "check_feedback_link_no_retry"))
        if entry.get("aborted"):
            alerts.append(_alert("GRIPPER_ABORTED", "critical",
                                 f"{arm} 夹爪护栏触发：{entry.get('aborted')}",
                                 "manual_review"))

    if unknown_commands > 0:
        alerts.append(_alert("UNKNOWN_IN_FLIGHT", "warn",
                             f"账本里有 {unknown_commands} 条状态未知命令",
                             "manual_review_no_replay"))

    alerts.sort(key=lambda item: SEVERITY_ORDER.get(item["severity"], 9))
    return alerts


def build_snapshot(*, status_probe: dict, grippers: dict, in_flight: list[dict],
                   unknown_commands: int, progress_stalled_s: float | None,
                   mode: str, config: dict | None, now_ms: int) -> dict:
    """组装一份可 JSON 序列化的健康快照。"""

    available = bool((status_probe or {}).get("available"))
    detail = (status_probe or {}).get("detail") or ""
    status = (status_probe or {}).get("status") if available else None
    if isinstance(status, dict) and isinstance(status.get("status"), dict):
        status = status["status"]  # 兼容 {"ok":true,"status":{...}} 形状

    alerts = evaluate_alerts(
        status=status,
        grippers=grippers,
        in_flight=in_flight,
        unknown_commands=unknown_commands,
        progress_stalled_s=progress_stalled_s,
        config=config,
        now_ms=now_ms,
    )

    plan = (status or {}).get("plan") or {}
    progress = plan.get("progress") if isinstance(plan, dict) else None
    try:
        progress_value = float(progress) if progress is not None else None
    except (TypeError, ValueError):
        progress_value = None

    return {
        "checked_at_ms": int(now_ms),
        "mode": mode,
        "available": available,
        "detail": detail,
        "armed": (status or {}).get("armed"),
        "stopped": (status or {}).get("stopped"),
        "planning": (status or {}).get("planning") or {},
        "plan_progress": progress_value,
        "last_plan_error": (status or {}).get("last_plan_error"),
        "downstream": (status or {}).get("downstream"),
        "grippers": dict((grippers or {}).get("arms") or {}),
        "in_flight": list(in_flight or []),
        "unknown_commands": int(unknown_commands),
        "progress_stalled_s": progress_stalled_s,
        "alerts": alerts,
        "advisory_only": True,
    }
