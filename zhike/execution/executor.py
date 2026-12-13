"""执行器：批处理静态校验、资源复核、单写入队列与逐任务反馈。

- 一个驱动线程只串行发目标；批内各逻辑任务合成单一联合目标流（coordinated_motion）。
- 受理前完成全部静态校验并先把意图写进账本，再调用驱动。
- 事实分层：控制程序完成 != 物品已放置 != 访客已领取；本层最多证明“控制阶段完成”。
"""

from __future__ import annotations

import queue
import threading

from . import coordinated_motion as cm
from . import skills as skill_mod
from .errors import (
    INVALID_COMMAND,
    NOT_ARMED,
    NOT_CONNECTED,
    SKILL_PROFILE_UNKNOWN,
    STOP_UNSUPPORTED,
    CapabilityUnsupported,
    ExecutionError,
    InvalidCommand,
    ResourceConflict,
    UnsupportedAction,
)
from .resources import check_batch_conflicts, normalize_resources

LEGACY_ACTIONS = ("point", "transfer_one", "return_ready", "dual_transfer")
V11_ACTIONS = ("execute_task", "execute_batch")
EXECUTABLE_ACTIONS = ("transfer_one", "dual_transfer", "execute_task", "execute_batch")
FEEDBACK_STATES = ("accepted", "running", "completed", "failed", "cancelled", "unknown", "rejected")


class ExecutionExecutor:
    """单驱动线程 + 账本 + 能力门控。"""

    def __init__(self, config: dict, driver, journal: Journal, clock, owner_lease=None):
        self._owner_lease = owner_lease
        self._cfg = dict(config or {})
        self._driver = driver
        self._journal = journal
        self._clock = clock
        self._protocol_version = str(self._cfg.get("protocol_version") or "1.1")
        self._mode = str(getattr(driver, "mode", self._cfg.get("mode") or "mock"))
        self._lock = threading.RLock()
        self._submit_lock = threading.RLock()
        self._live: dict[str, dict] = {}
        self._queue: queue.Queue = queue.Queue()
        self._worker = None
        self._closed = False
        self._channel_blocked = any(record.get("state") == "unknown" and not record.get("dispatch_review")
                                    for record in journal.all_records().values())
        self._has_dispatched = False
        self._stop_requested: set[str] = set()
        self._stop_pending = 0
        self._capabilities = self._build_capabilities()
        self._start_worker()

    # ---- 能力清单 -------------------------------------------------------
    def _build_capabilities(self) -> dict:
        evidence = {}
        try:
            evidence = self._driver.get_capabilities() or {}
        except Exception as exc:  # noqa: BLE001 - 能力查询失败要显示降级，不是崩溃
            evidence = {"available": False, "detail": f"能力查询失败: {type(exc).__name__}: {exc}"}
        caps_cfg = dict(self._cfg.get("capabilities") or {})
        supports_dual = bool(caps_cfg.get("supports_dual_transfer", False))
        supports_exec = bool(caps_cfg.get("supports_execute_batch", True))
        supports_cap = bool(caps_cfg.get("supports_cap_bottle", False))
        supports_bimanual_grasp = bool(caps_cfg.get("supports_bimanual_grasp", False))
        try:
            max_parallel = int(caps_cfg.get("max_parallel_tasks", 1))
        except (TypeError, ValueError):
            max_parallel = 1
        if not supports_dual:
            max_parallel = 1  # 未验证双臂时强制串行降级
        supported = ["transfer_one"]
        if supports_dual:
            supported.append("dual_transfer")
        if supports_exec:
            supported.extend(["execute_task", "execute_batch"])
        if supports_cap:
            supported.append("cap_bottle")
        validated = list(self._cfg.get("validated_skill_profiles") or [])
        notes = []
        if not supports_dual:
            notes.append("双臂并行未验证：max_parallel_tasks=1，按串行降级执行")
        if evidence.get("available") is False:
            notes.append(str(evidence.get("detail") or "驱动能力不可用"))
        caps = {
            "mode": self._mode,
            "supported_actions": supported,
            "supports_stop": bool(evidence.get("supports_stop", False)),
            "supports_bimanual_hold": bool(evidence.get("supports_bimanual_hold", False)),
            "supports_dual_transfer": supports_dual,
            "supports_bimanual_grasp": supports_bimanual_grasp,
            "routes": list(self._cfg.get("routes") or []),
            "supports_execute_batch": supports_exec,
            "supports_cap_bottle": supports_cap,
            "max_parallel_tasks": max_parallel,
            "validated_skill_profiles": validated,
            "driver_version": evidence.get("driver_version"),
            "motion_submission_mode": "single_global_target",
            "dual_arm_mode": "coordinated_joint_target",
            "planner_available": bool(evidence.get("planner_available", False)),
            "tools": list(evidence.get("tools") or []),
            "notes": notes,
        }
        if self._protocol_version == "1.0":
            return {
                "mode": caps["mode"],
                "supported_actions": caps["supported_actions"],
                "supports_stop": caps["supports_stop"],
                "supports_bimanual_hold": caps["supports_bimanual_hold"],
                "supports_dual_transfer": caps["supports_dual_transfer"],
                "routes": caps["routes"],
            }
        return caps

    def capabilities(self) -> dict:
        return _deep_copy(self._capabilities)

    def confirm_dispatch_recovery(self, *, confirm: bool, command_ids: list[str],
                                  review_note: str) -> dict:
        """仅限全新实例：追加人工复核证据，解除本地后续派发隔离，不改未知结果。"""
        with self._lock:
            if (confirm is not True or not isinstance(review_note, str) or not review_note.strip()
                    or self._closed or self._has_dispatched or self.in_flight()):
                return {"ok": False, "error_code": "RECOVERY_REJECTED",
                        "detail": "须现场明确确认、提供复核记录，并在未执行动作的全新实例中恢复"}
            records = self._journal.all_records()
            pending = {key for key, record in records.items()
                       if record.get("state") == "unknown" and not record.get("dispatch_review")}
            if not isinstance(command_ids, list) or set(command_ids) != pending or not pending:
                return {"ok": False, "error_code": "RECOVERY_REJECTED",
                        "detail": "须逐个列出全部尚未人工复核的 unknown command_id"}
            try:
                current = self._driver.status()
                status = current.get("status") or {}
                if (current.get("available") is not True or status.get("armed") is not False
                        or status.get("stopped") is not True):
                    raise ValueError("只读状态未确认 stopped=true 且 armed=false")
                result = self._driver.transport().call("get_joint_state", {}, timeout_s=5.0)
                ok, data, message = cm.unwrap_tool_result(result)
                lim = cm._completion_limits(self._cfg.get("limits"))
                if not ok or not cm._fresh_feedback(data, data, lim["motion_feedback_max_age_s"]):
                    raise ValueError(message or "关节反馈新鲜度不可证实")
                evidence = {"armed": False, "stopped": True, "joint_age_s": data["age_s"],
                            "scope": "local_dispatch_only; unknown outcomes retained"}
                for command_id in sorted(pending):
                    self._journal.record_dispatch_review(command_id, review_note.strip(), evidence,
                                                         self._now())
            except Exception as exc:  # noqa: BLE001 - 核验或账本写入失败均保持冻结
                return {"ok": False, "error_code": "RECOVERY_REJECTED", "detail": str(exc)}
            self._channel_blocked = False
            return {"ok": True, "error_code": None,
                    "detail": "仅恢复后续新命令的本地派发；旧动作仍 unknown，未 arm、未重放"}

    # ---- 线程与状态 -----------------------------------------------------
    def _start_worker(self) -> None:
        if self._worker is not None:
            return
        self._worker = threading.Thread(target=self._worker_loop, name="zhike-executor",
                                        daemon=True)
        self._worker.start()

    def _now(self) -> int:
        return int(self._clock.now_ms())

    def _live_record(self, command_id: str) -> dict | None:
        with self._lock:
            record = self._live.get(command_id)
            return _deep_copy(record) if record else None

    def _update_live(self, command_id: str, **fields) -> dict:
        with self._lock:
            record = self._live.setdefault(
                command_id,
                {"command_id": command_id, "session_id": None, "seq": 0, "state": "unknown",
                 "detail": "", "error_code": None, "task_results": [], "stages": [],
                 "created_at_ms": self._now()},
            )
            record.update(fields)
            return _deep_copy(record)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._queue.put(None)
        worker = self._worker
        if worker is not None:
            worker.join(timeout=5.0)
        # 尚未退出时不能关闭仍在执行只读回查的网关；工作线程在 finally 中关闭。


    # ---- 提交入口 -------------------------------------------------------
    def submit(self, command: dict, now_ms: int) -> dict:
        with self._submit_lock:
            return self._submit(command, now_ms)

    def _submit(self, command: dict, now_ms: int) -> dict:
        """受理或拒绝一条命令；受理后立即返回 accepted，动作在工作线程执行。"""

        command = dict(command) if isinstance(command, dict) else {}
        command_id = str(command.get("command_id") or "")
        session_id = str(command.get("session_id") or "")
        with self._lock:
            if self._closed:
                return self._feedback(command_id, session_id, 1, "rejected", "EXECUTOR_CLOSED",
                                      "执行器已关闭，不再受理或提交动作")
        checked_journal = False
        existing = None
        try:
            import json
            command = json.loads(json.dumps(command, allow_nan=False))
            existing = self._journal.get(command_id) if command_id else None
            checked_journal = True
            if existing:
                from .journal import content_sha256
                if content_sha256(command) != existing.get("content_sha256"):
                    from .errors import CommandConflict
                    return self._reject_existing(command_id, session_id, CommandConflict("COMMAND_CONFLICT: 同ID已绑定不同内容，原命令状态保持不变"))
                return self._duplicate_feedback(command_id, session_id, existing)
            self._check_required(command)
            self._check_version(command)
            action = self._check_action(command)
            self._check_arming()
            tasks, programs, stages, policy_note = self._prepare(command, action)
        except (ExecutionError, ValueError, TypeError) as exc:
            # 配置/技能数据里的 ValueError 也必须变成结构化拒绝，不能把异常抛给调用方
            if isinstance(exc, ExecutionError):
                code = getattr(exc, "code", INVALID_COMMAND)
                detail = str(exc)
            else:
                code = INVALID_COMMAND
                detail = f"配置/技能数据非法：{exc}"
            feedback = self._feedback(command_id, session_id, 1, "rejected",
                                      code, detail)
            if command_id and checked_journal and existing is None:
                self._update_live(command_id, session_id=session_id, seq=1, state="rejected",
                                  detail=detail, error_code=code,
                                  task_results=[], stages=[], created_at_ms=now_ms)
            return feedback

        try:
            reserve = self._journal.reserve_command(command_id, command, now_ms,
                                                    session_id or None)
        except ExecutionError as exc:
            return self._reject_existing(command_id, session_id, exc)
        if reserve["status"] == "duplicate":
            return self._duplicate_feedback(command_id, session_id, reserve["record"])

        task_results = [
            {"task_id": task["task_id"], "state": "accepted", "error_code": None,
             "detail": "已受理，等待执行"}
            for task in tasks
        ]
        detail = f"已受理 {len(tasks)} 个任务；{policy_note}"
        feedback = self._feedback(command_id, session_id, 1, "accepted", None, detail,
                                  task_results)
        self._update_live(command_id, session_id=session_id, seq=1, state="accepted",
                          detail=detail, error_code=None, task_results=task_results,
                          stages=[], created_at_ms=now_ms, programs=programs)
        self._journal.record_feedback(command_id, feedback)
        with self._lock:
            if self._closed or self._channel_blocked or self._stop_pending:
                return self._finish(command_id, "rejected", "MOTION_CHANNEL_BLOCKED",
                                    "执行器已关闭或前序运动结果未知，禁止提交新目标", [], 2)
            self._queue.put({"command_id": command_id, "session_id": session_id,
                             "tasks": tasks, "programs": programs, "stages": stages})
        return feedback

    def _reject_existing(self, command_id: str, session_id: str, exc: ExecutionError) -> dict:
        code = getattr(exc, "code", INVALID_COMMAND)
        existing = self._journal.get(command_id) or {}
        seq = int(existing.get("seq") or 0) + 1
        feedback = self._feedback(command_id, session_id, seq, "rejected", code, str(exc))
        return feedback

    def _duplicate_feedback(self, command_id: str, session_id: str, record: dict) -> dict:
        stored = record.get("feedback")
        record_state = record.get("state")
        if (isinstance(stored, dict) and stored.get("state") in FEEDBACK_STATES
                and stored.get("state") == record_state):
            feedback = _deep_copy(stored)
            feedback["detail"] = (
                f"重复命令（同 command_id 同内容）：返回已有记录，不产生第二次执行。原状态: "
                f"{feedback.get('state')}"
            )
            return feedback
        seq = int(record.get("seq") or 0) + 1
        state = record_state if record_state in FEEDBACK_STATES else "unknown"
        detail = f"重复命令（同 command_id 同内容）：不重复执行；账本状态 {state}"
        feedback = self._feedback(command_id, session_id, seq, state,
                                  record.get("error_code"), detail,
                                  list(record.get("task_results") or []))
        return feedback

    # ---- 静态校验 -------------------------------------------------------
    def _check_required(self, command: dict) -> None:
        if not isinstance(command.get("command_id"), str) or not command["command_id"]:
            raise InvalidCommand("command_id 必须是非空字符串")
        if not isinstance(command.get("session_id"), str) or not command["session_id"]:
            raise InvalidCommand("session_id 必须是非空字符串")
        if not isinstance(command.get("order_version"), int) or isinstance(
            command.get("order_version"), bool
        ) or command["order_version"] < 0:
            raise InvalidCommand("order_version 必须是非负整数")
        if command.get("schema_version") is None:
            raise InvalidCommand("缺少 schema_version（所有顶层消息必填）")

    def _check_version(self, command: dict) -> None:
        version = str(command.get("schema_version"))
        if version != self._protocol_version:
            raise InvalidCommand(
                f"协议版本不一致：配置 protocol_version={self._protocol_version}，"
                f"命令 schema_version={version}。同一轮不得混用 1.0/1.1",
                code="PROTOCOL_VERSION_MISMATCH",
            )
        if version == "1.0":
            if command.get("plan_id") not in (None, ) or command.get("tasks"):
                raise InvalidCommand(
                    "1.0 命令里不能携带 1.1 的 plan_id/tasks 语义",
                    code="PROTOCOL_VERSION_MISMATCH",
                )
            for target in command.get("targets") or []:
                if isinstance(target, dict) and any(
                    key in target for key in ("skill", "skill_profile", "partner_target_id",
                                              "attributes", "reference_id")
                ):
                    raise InvalidCommand(
                        "1.0 命令的 targets 里不能塞入 1.1 语义字段",
                        code="PROTOCOL_VERSION_MISMATCH",
                    )
            return
        action = command.get("action")
        if action in V11_ACTIONS:
            if not command.get("tasks"):
                raise InvalidCommand(f"action={action} 必须携带非空 tasks")
            if command.get("targets"):
                raise InvalidCommand(f"action={action} 的旧 targets 必须为空列表")
        elif action in LEGACY_ACTIONS:
            if command.get("tasks"):
                raise InvalidCommand("旧 action 在 1.1 下 tasks 必须为空列表")
            if command.get("plan_id") is not None:
                raise InvalidCommand("旧 action 在 1.1 下 plan_id 必须为 null")

    def _check_action(self, command: dict) -> str:
        action = command.get("action")
        if action not in LEGACY_ACTIONS + V11_ACTIONS:
            raise UnsupportedAction(f"未知动作 {action!r}")
        if action in ("point", "return_ready"):
            raise UnsupportedAction(
                f"action={action} 目前没有通过验证的技能 profile，明确返回不支持，不用近似动作冒充"
            )
        caps = self._capabilities
        supported = caps.get("supported_actions") or []
        if action not in supported:
            raise CapabilityUnsupported(
                f"能力清单不支持 {action}（supported_actions={supported}）；"
                "未验证的能力保持 false，不为了界面显示而设 true"
            )
        return action

    def _check_arming(self) -> None:
        if not getattr(self._driver, "requires_arming", False):
            return
        armed = getattr(self._driver, "armed", None)
        if armed is True:
            return
        probe = self._driver_status_quietly()
        if probe is not None and probe.get("available") is False:
            raise InvalidCommand(
                f"无法确认 arm 状态（链路不可用）：{probe.get('detail')}",
                code=NOT_CONNECTED,
            )
        raise InvalidCommand(
            "真机未 arm：先由现场人员确认工作区、速度与周围人员后 arm(confirm=true)。"
            "网络重连或 stop 之后都不能自动重新 arm",
            code=NOT_ARMED,
        )

    def _driver_status_quietly(self) -> dict | None:
        probe = getattr(self._driver, "status", None)
        if not callable(probe):
            return None
        try:
            result = probe()
        except Exception:  # noqa: BLE001 - 探针失败不掩盖主判断
            return None
        return result if isinstance(result, dict) else None

    def _feedback(self, command_id: str, session_id: str, seq: int, state: str,
                  error_code: str | None, detail: str,
                  task_results: list | None = None, now_ms: int | None = None) -> dict:
        ts = int(now_ms if now_ms is not None else self._now())
        feedback = {
            "schema_version": self._protocol_version,
            "command_id": command_id,
            "session_id": session_id,
            "seq": int(seq),
            "ts_ms": ts,
            "state": state,
            "error_code": error_code,
            "detail": detail,
            "mode": self._mode,
            "safe_for_pickup": None,
        }
        if self._protocol_version == "1.1":
            feedback["task_results"] = list(task_results or [])
        return feedback


    def _max_parallel(self, caps: dict) -> int:
        """读取并行上限；1.0 能力清单不含该字段时回退到配置，未验证双臂则强制 1。"""

        caps_cfg = dict(self._cfg.get("capabilities") or {})
        raw = caps.get("max_parallel_tasks", caps_cfg.get("max_parallel_tasks", 1))
        try:
            value = int(raw)
        except (TypeError, ValueError):
            value = 1
        if not caps.get("supports_dual_transfer"):
            value = 1
        return max(1, value)

    # ---- 任务展开 -------------------------------------------------------
    def _prepare(self, command: dict, action: str) -> tuple[list, list, list, str]:
        caps = self._capabilities
        if action in ("transfer_one", "dual_transfer"):
            tasks = self._legacy_tasks(command, action, caps)
        else:
            tasks = self._v11_tasks(command, action, caps)
        if not tasks:
            raise InvalidCommand("命令没有可执行任务")
        ids = [task["task_id"] for task in tasks]
        if len(ids) != len(set(ids)):
            raise InvalidCommand("同批任务的 task_id 必须唯一")

        limits = dict(self._cfg.get("limits") or {})
        profiles: dict[str, dict] = {}
        programs = []
        for task in tasks:
            profile_id = task["skill_profile"]
            profile = profiles.get(profile_id)
            if profile is None:
                profile = skill_mod.load_skill_profile(profile_id, self._cfg)
                profiles[profile_id] = profile
            programs.append(
                skill_mod.build_execution_request(task, profile, caps, self._cfg,
                                                  self._mode, limits)
            )

        batch_cfg = dict(self._cfg.get("batch") or {})
        policy = str(batch_cfg.get("conflict_policy") or "reject")
        note = ""
        if len(tasks) > 1:
            max_parallel = self._max_parallel(caps)
            # 1.0 的 dual_transfer 本身就是“已验证的双臂入口”；能力清单裁剪掉
            # max_parallel_tasks 时不能因此把两个任务误判为超限。
            if action == "dual_transfer" and caps.get("supports_dual_transfer"):
                max_parallel = max(max_parallel, 2)
            if len(tasks) > max_parallel:
                if policy != "serialize":
                    raise CapabilityUnsupported(
                        f"本批 {len(tasks)} 个任务超过已验证的 max_parallel_tasks={max_parallel}；"
                        "未验证的并行不执行"
                    )
                note = f"任务数 {len(tasks)} 超过 max_parallel_tasks，按串行降级"
            conflicts = check_batch_conflicts([program["resources"] for program in programs])
            if conflicts:
                shared = normalize_resources(
                    [name for item in conflicts for name in item["resources"]]
                )
                if policy != "serialize":
                    raise ResourceConflict(
                        f"批内资源冲突 {shared}：拒绝冲突批次，交由调度层重新排队"
                    )
                note = (note + "；" if note else "") + f"资源冲突 {shared} 按串行执行"
                return tasks, programs, cm.prepare_stage_list(programs, "serial"), note

        stage_mode = "coordinated" if len(tasks) > 1 else "serial"
        if len(tasks) > 1 and not caps.get("supports_dual_transfer"):
            stage_mode = "serial"
            note = (note + "；" if note else "") + "双臂并行未验证，串行降级执行"
        stages = cm.prepare_stage_list(programs, stage_mode)
        if not note:
            note = ("各任务按阶段合并为单一联合关节目标流" if stage_mode == "coordinated"
                    else "单一目标流，逐阶段等待完成")
        return tasks, programs, stages, note

    def _profile_for(self, command: dict, action: str) -> str:
        grasp_profile = command.get("grasp_profile")
        mapping = dict((self._cfg.get("skills") or {}).get("grasp_profile_map")
                       or self._cfg.get("grasp_profile_map") or {})
        if grasp_profile:
            profile_id = mapping.get(grasp_profile)
            if not profile_id:
                raise InvalidCommand(
                    f"grasp_profile {grasp_profile!r} 未映射到白名单 skill profile",
                    code=SKILL_PROFILE_UNKNOWN,
                )
            return profile_id
        skills_cfg = dict(self._cfg.get("skills") or {})
        default_key = ("default_transfer_profile" if action in ("transfer_one", "dual_transfer")
                       else "default_cap_profile")
        profile_id = skills_cfg.get(default_key) or self._cfg.get(default_key)
        if not profile_id:
            raise InvalidCommand(
                f"没有 grasp_profile 且未配置 {default_key}，无法确定白名单技能",
                code=SKILL_PROFILE_UNKNOWN,
            )
        return profile_id

    def _legacy_tasks(self, command: dict, action: str, caps: dict) -> list[dict]:
        targets = command.get("targets")
        if not isinstance(targets, list) or not targets:
            raise InvalidCommand("targets 必须是非空列表")
        need = 1 if action == "transfer_one" else 2
        if len(targets) != need:
            raise InvalidCommand(f"action={action} 需要 {need} 个 target，收到 {len(targets)}")
        if action == "dual_transfer" and not caps.get("supports_dual_transfer"):
            raise CapabilityUnsupported("supports_dual_transfer=false：不执行双臂并行批")
        arm = command.get("arm") or "auto"
        if arm not in ("auto", "left", "right", "both"):
            raise InvalidCommand(f"未知 arm: {arm!r}")
        profile_id = self._profile_for(command, action)
        arms = list((self._cfg.get("batch") or {}).get("dual_arms") or ["left", "right"])
        tasks = []
        for index, target in enumerate(targets):
            if not isinstance(target, dict):
                raise InvalidCommand("targets 的每一项必须是对象")
            if target.get("quantity") != 1:
                raise InvalidCommand("本层一次只执行一份物料：target.quantity 必须为 1")
            if action == "transfer_one":
                if not target.get("drop_id"):
                    raise InvalidCommand("transfer_one 的 drop_id 必填")
                task_arm = arm
                if task_arm == "auto":
                    task_arm = "auto"
                if task_arm == "both" and not caps.get("supports_bimanual_grasp"):
                    raise CapabilityUnsupported(
                        "两臂共同搬一件需要已验证的抓取配置（supports_bimanual_grasp=false）"
                    )
            else:
                task_arm = arms[index % len(arms)]
            tasks.append(
                {
                    "task_id": f"{command['command_id']}:task_{index + 1}",
                    "request_id": None,
                    "reference_id": None,
                    # dual_transfer 是“两次 transfer_one”的旧命令外壳；每个任务的动作仍是 transfer_one，
                    # 否则白名单 profile（applies_to=["transfer_one"]）会被错误拒绝。
                    "action": "transfer_one" if action == "dual_transfer" else action,
                    "item_id": target.get("item_id"),
                    "source_id": target.get("source_id"),
                    "drop_id": target.get("drop_id"),
                    "target_id": None,
                    "quantity": 1,
                    "arm": task_arm,
                    "skill_profile": profile_id,
                    "expected_scene_id": command.get("expected_scene_id"),
                    "command_id": command["command_id"],
                }
            )
        return tasks

    def _v11_tasks(self, command: dict, action: str, caps: dict) -> list[dict]:
        steps = command.get("tasks")
        if not isinstance(steps, list) or not steps:
            raise InvalidCommand("tasks 必须是非空列表")
        if action == "execute_task" and len(steps) != 1:
            raise InvalidCommand("execute_task 必须恰好一个 task")
        if action == "execute_batch" and len(steps) < 2:
            raise InvalidCommand("execute_batch 至少两个 task")
        tasks = []
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                raise InvalidCommand(f"tasks[{index}] 必须是对象")
            task_id = step.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                raise InvalidCommand(f"tasks[{index}].task_id 必须是非空字符串")
            step_action = step.get("action")
            if step_action not in ("transfer_one", "cap_bottle"):
                raise UnsupportedAction(f"tasks[{index}].action={step_action!r} 不支持")
            if step.get("depends_on"):
                raise InvalidCommand(
                    "tasks 必须是依赖已在外部完成的就绪任务；批内不隐含顺序依赖"
                )
            arm = step.get("arm")
            if arm not in ("left", "right", "both", "auto"):
                raise InvalidCommand(f"tasks[{index}].arm 非法: {arm!r}")
            if step_action == "cap_bottle" and not caps.get("supports_cap_bottle"):
                raise CapabilityUnsupported(
                    "supports_cap_bottle=false：拧盖技能尚未验证，明确不执行"
                )
            if step_action == "transfer_one" and not step.get("drop_id"):
                raise InvalidCommand("transfer_one 步骤的 drop_id 必填")
            if not step.get("source_id"):
                raise InvalidCommand("任务缺少 source_id（料位由现场配置与观察决定，不写死）")
            raw_resources = step.get("resources") or []
            try:
                normalize_resources(raw_resources)
            except ValueError as exc:
                raise InvalidCommand(f"tasks[{index}].resources 非法: {exc}") from exc
            profile_id = step.get("skill_profile")
            if not isinstance(profile_id, str) or not profile_id:
                raise InvalidCommand(f"tasks[{index}].skill_profile 必须是非空字符串")
            tasks.append(
                {
                    "task_id": task_id,
                    "request_id": step.get("request_id"),
                    "reference_id": step.get("reference_id"),
                    "action": step_action,
                    "item_id": step.get("item_id"),
                    "source_id": step.get("source_id"),
                    "drop_id": step.get("drop_id"),
                    "target_id": step.get("target_id"),
                    "partner_target_id": step.get("partner_target_id"),
                    "quantity": 1,
                    "arm": arm,
                    "skill_profile": profile_id,
                    "expected_scene_id": step.get("expected_scene_id"),
                    "command_id": command["command_id"],
                }
            )
        return tasks


    # ---- 工作线程（唯一运动写入方） --------------------------------------
    def _worker_loop(self) -> None:
        try:
            while True:
                job = self._queue.get()
                if job is None:
                    return
                try:
                    self._run_job(job)
                except Exception as exc:  # noqa: BLE001 - 写入后异常不能证明机械动作未发生
                    with self._lock:
                        self._channel_blocked = True
                    try:
                        self._finish(job["command_id"], "unknown", "EXECUTION_FAILED",
                                     f"执行器内部错误: {type(exc).__name__}: {exc}", [], None)
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            try:
                self._driver.close()
            except Exception:  # noqa: BLE001 - 关闭失败不应导致守护线程未处理异常
                pass
            finally:
                if self._owner_lease is not None:
                    self._owner_lease.release()

    def _stop_flag(self, command_id: str) -> bool:
        with self._lock:
            return (self._closed or self._channel_blocked or self._stop_pending > 0
                    or command_id in self._stop_requested)

    def _on_stage(self, command_id: str, event: dict) -> None:
        with self._lock:
            record = self._live.get(command_id)
            if record is None:
                return
            record["stages"].append(dict(event))
            record["detail"] = f"阶段 {event.get('name')} → {event.get('state')}"

    def _run_job(self, job: dict) -> None:
        command_id = job["command_id"]
        task_ids = [task["task_id"] for task in job["tasks"]]
        with self._lock:
            seq = int((self._live.get(command_id) or {}).get("seq") or 1)
            blocked = self._channel_blocked
        if blocked:
            outcomes = [{"task_id": task_id, "state": "unknown",
                         "error_code": "MOTION_CHANNEL_BLOCKED",
                         "detail": "前序动作未知，排队任务未提交任何目标"} for task_id in task_ids]
            self._finish(command_id, "unknown", "MOTION_CHANNEL_BLOCKED",
                         "唯一目标流已冻结，需现场核对与显式恢复", outcomes, seq + 1)
            return
        if self._stop_flag(command_id):
            outcomes = [{"task_id": task_id, "state": "cancelled", "error_code": "STOPPED",
                         "detail": "关闭或停止请求已锁定，未提交任何目标"} for task_id in task_ids]
            self._finish(command_id, "cancelled", "STOPPED", "排队任务未执行", outcomes, seq + 1)
            return
        if getattr(self._driver, "requires_arming", False) and getattr(
            self._driver, "armed", None
        ) is not True:
            rejected = [
                {"task_id": task_id, "state": "rejected", "error_code": NOT_ARMED,
                 "detail": "未 arm：未提交任何运动目标"}
                for task_id in task_ids
            ]
            self._finish(command_id, "failed", NOT_ARMED,
                         "执行前复核：真机未 arm，未提交任何运动目标", rejected, seq)
            return
        if self._stop_flag(command_id):
            cancelled = [
                {"task_id": task_id, "state": "cancelled", "detail": "停止请求先于执行到达"}
                for task_id in task_ids
            ]
            self._finish(command_id, "cancelled", "STOPPED", "停止请求先于执行到达",
                         cancelled, seq)
            return
        running = [
            {"task_id": task_id, "state": "running", "error_code": None, "detail": "执行中"}
            for task_id in task_ids
        ]
        self._journal.record_state(command_id, "running", "开始执行阶段流", None, running, seq + 1)
        self._update_live(command_id, seq=seq + 1, state="running", error_code=None,
                          detail="开始执行阶段流", task_results=running)
        with self._lock:
            self._has_dispatched = True
        result = self._driver.submit_skill(
            job["programs"], job["stages"], task_ids, self._now(),
            should_stop=lambda: self._stop_flag(command_id),
            on_event=lambda event: self._on_stage(command_id, event),
            command_id=command_id,
        )
        outcomes = result.get("task_results") or {}
        with self._lock:
            uncertain_stop = self._channel_blocked and result.get("state") == "cancelled"
        if uncertain_stop:
            result = dict(result, state="unknown")
            outcomes = {task_id: dict(outcome, state="unknown",
                        error_code="MOTION_CHANNEL_BLOCKED",
                        detail="停止未获确认；后续派发已冻结，机械状态未知")
                        for task_id, outcome in outcomes.items()}
        task_results = []
        for task_id in task_ids:
            entry = outcomes.get(task_id)
            if not isinstance(entry, dict):
                entry = {"task_id": task_id, "state": "unknown",
                         "error_code": "TASK_RESULT_MISSING",
                         "detail": "驱动未返回该任务状态，按未知处理"}
            task_results.append(dict(entry))
        state = str(result.get("state") or "unknown")
        if state not in FEEDBACK_STATES:
            state = "unknown"
        code = next((item.get("error_code") for item in task_results
                     if item.get("error_code")), None)
        self._finish(command_id, state, code, self._summarize(state, task_results),
                     task_results, seq + 2)

    def _finish(self, command_id: str, state: str, error_code: str | None, detail: str,
                task_results: list, seq: int | None) -> dict:
        with self._lock:
            if state == "unknown":
                self._channel_blocked = True
            live = self._live.get(command_id) or {}
            base = int(live.get("seq") or 0)
            session_id = live.get("session_id") or ""
        final_seq = max(int(seq or 0), base + 1)
        feedback = self._feedback(command_id, session_id, final_seq, state, error_code,
                                 detail, task_results)
        self._journal.record_feedback(command_id, feedback)
        self._update_live(command_id, seq=final_seq, state=state, detail=detail,
                          error_code=error_code, task_results=task_results)
        return feedback

    def _summarize(self, state: str, task_results: list[dict]) -> str:
        if state == "completed":
            return ("全部控制阶段完成；物品是否放置、访客是否领取需视觉与调度核验，"
                    "本层不声称交付完成")
        if state == "unknown":
            return "结果未知：不能证实完成，相关任务锁定待核对，禁止自动重发物理动作"
        if state == "cancelled":
            return "已取消：停止请求后剩余阶段未提交；停止请求成功不等于已机械停稳"
        failed = [item for item in task_results
                  if item.get("state") in ("failed", "unknown", "rejected")]
        if not failed:
            return "执行失败"
        return "失败：" + "；".join(
            f"{item.get('task_id')}={item.get('error_code') or item.get('state')}"
            f"（{item.get('detail') or ''}）"
            for item in failed
        )

    def in_flight(self) -> list[dict]:
        """当前在途（accepted/running）的命令摘要，供健康快照使用；不触发任何动作。"""

        with self._lock:
            items = []
            for command_id, record in self._live.items():
                if record.get("state") in ("accepted", "running"):
                    items.append(
                        {
                            "command_id": command_id,
                            "state": record.get("state"),
                            "created_at_ms": record.get("created_at_ms"),
                            "detail": record.get("detail") or "",
                        }
                    )
            return items

    # ---- 轮询 -----------------------------------------------------------
    def poll(self, command_id: str, now_ms: int) -> dict:
        live = self._live_record(command_id)
        if live:
            return self._feedback(command_id, live.get("session_id") or "",
                                  int(live.get("seq") or 0), live.get("state") or "unknown",
                                  live.get("error_code"), live.get("detail") or "",
                                  live.get("task_results") or [], now_ms)
        record = self._journal.get(command_id)
        if record:
            detail = record.get("detail") or ""
            if record.get("state") == "unknown" and "重启" not in detail:
                detail = "账本恢复：在途状态未知，需人工或驱动核对，禁止自动重放"
            return self._feedback(command_id, record.get("session_id") or "",
                                  int(record.get("seq") or 0), record.get("state") or "unknown",
                                  record.get("error_code"), detail,
                                  record.get("task_results") or [], now_ms)
        return self._feedback(command_id, "", 0, "unknown", "COMMAND_UNKNOWN",
                              "账本中没有该 command_id", [], now_ms)

    # ---- 停止 -----------------------------------------------------------
    def request_stop(self, command_id: str, now_ms: int) -> dict:
        live = self._live_record(command_id)
        record = self._journal.get(command_id)
        if live is None and record is None:
            return self._feedback(command_id, "", 0, "unknown", "COMMAND_UNKNOWN",
                                  "账本中没有该 command_id，拒绝伪造停止结果", [], now_ms)
        previous_state = (live or record or {}).get("state")
        if previous_state in ("completed", "failed", "rejected", "cancelled"):
            return self._feedback(command_id, (live or record).get("session_id") or "",
                                  int((live or record).get("seq") or 0), previous_state,
                                  "STOP_NOT_ACTIVE", "此命令已终结，未向其他在途命令发送全局stop", [], now_ms)
        # 先撤销本地后续派发；即使机械停止 RPC 失败也不能主动发下一阶段。
        with self._lock:
            # stop 是设备级操作；同一驱动上已经排队的任务也不能趁 RPC 进行时启动。
            self._stop_requested.update(key for key, value in self._live.items()
                                        if value.get("state") in ("accepted", "running"))
            self._stop_pending += 1
        caps = self._capabilities
        try:
            result = self._driver.stop(command_id, now_ms)
            if not isinstance(result, dict):
                raise TypeError("驱动 stop 未返回结构化结果")
        except Exception as exc:  # noqa: BLE001 - 任何停止路径失败都要如实报告
            result = {"ok": False, "stopped": False, "error_code": "STOP_FAILED",
                      "detail": f"{type(exc).__name__}: {exc}"}
        with self._lock:
            if not result.get("ok"):
                self._channel_blocked = True
            self._stop_pending -= 1
        base_state = (live or {}).get("state") or (record or {}).get("state") or "unknown"
        seq = int((live or {}).get("seq") or (record or {}).get("seq") or 0) + 1
        if not result.get("ok"):
            with self._lock:
                self._channel_blocked = True
            code = result.get("error_code") or "STOP_FAILED"
            if not caps.get("supports_stop"):
                code = STOP_UNSUPPORTED
            detail = (
                f"停止失败: {result.get('detail')}。不支持 stop 时必须使用现场已确认的停止流程，"
                "界面不得显示“急停成功”；本地后续派发已冻结，机械状态仍需现场确认"
            )
            feedback = self._feedback(command_id, (live or {}).get("session_id") or "",
                                      seq, base_state, code, detail,
                                      (live or {}).get("task_results") or [], now_ms)
            self._update_live(command_id, seq=seq, detail=detail, error_code=code)
            return feedback
        detail = ("已发送停止请求（停止目标流/取消规划/解除 arm）；不保证立即机械停住，"
                  "下游仍按自己的超时行为保持或进入 DWELL")
        # 设备停止已经确认受理；本地派发标记在 RPC 前设置，且不代表机械停稳。
        was_active = (live or {}).get("state") in ("accepted", "running")
        if was_active:
            with self._lock:
                self._stop_requested.add(command_id)
        feedback = self._feedback(command_id, (live or {}).get("session_id") or "",
                                  seq, base_state, None, detail,
                                  (live or {}).get("task_results") or [], now_ms)
        self._update_live(command_id, seq=seq, detail=detail, error_code=None)
        return feedback


def _deep_copy(value):
    import json

    return json.loads(json.dumps(value))
