"""mock 驱动：注入时钟推进，不依赖长 sleep。

模拟能力：双臂联合目标、单目标取消旧目标、单臂失败、空夹、夹爪护栏、状态未知、
停止支持/不支持、规划不可用、重启后未确认命令。

mock 不冒充真机：mode 恒为 "mock"，未配置/未验证的能力一律 false。
"""

from __future__ import annotations

import threading

from .. import coordinated_motion as cm
from ..errors import (
    DRIVER_UNSUPPORTED,
    STOP_UNSUPPORTED,
)
from .base import DriverBase, ToolTransport

DEFAULT_TIMINGS = {
    "joint_ms": 800,
    "pose_ms": 600,
    "gripper_open_ms": 1500,
    "gripper_close_ms": 1200,
    "plan_ms": 200,
}


def _ok(data: dict) -> dict:
    return {"ok": True, "data": data, "images": [], "raw_content": [], "error": None}


def _fail(reason: str, kind: str = "tool_rejected") -> dict:
    return {
        "ok": False,
        "data": {"ok": False, "reason": reason},
        "images": [],
        "raw_content": [],
        "error": {"kind": kind, "message": reason},
    }


class MockTransport(ToolTransport):
    """只实现 la 真正会用到的工具子集，语义对齐官方指南。"""

    def __init__(self, config: dict | None = None, clock=None):
        cfg = dict(config or {})
        self._cfg = dict(cfg.get("mock") or {})
        self._clock = clock
        self._lock = threading.RLock()
        timings = dict(DEFAULT_TIMINGS)
        timings.update({key: int(value) for key, value in (self._cfg.get("timings") or {}).items()})
        self._timings = timings
        self._armed = bool(self._cfg.get("armed", True))
        self._stopped = False
        self._stop_unsupported = bool(self._cfg.get("stop_unsupported", False))
        self._planner = bool(self._cfg.get("planner_available", True))
        self._target = None
        self._rejected = None
        self._plan = None
        self._gripper_cmd = {
            "left": {"phase": "idle", "held": False, "opening_m": cm.GRIPPER_TRAVEL_M},
            "right": {"phase": "idle", "held": False, "opening_m": cm.GRIPPER_TRAVEL_M},
        }
        self._joints = {name: 0.0 for name in cm.JOINT_NAMES}
        self._ee = {
            "left": {"position": [0.32, 0.10, 0.22], "orientation": [0.0, 0.0, 0.0, 1.0]},
            "right": {"position": [0.32, -0.10, 0.22], "orientation": [0.0, 0.0, 0.0, 1.0]},
        }
        self._injections = list(self._cfg.get("injections") or [])
        self._submissions: list[dict] = []
        self._closed = False

    # ---- 内部工具 -------------------------------------------------------
    def _now(self) -> int:
        return int(self._clock.now_ms())

    def _injection(self, stage: dict | None, kind_hint: str | None = None) -> dict | None:
        if not stage:
            return None
        names = set(stage.get("task_ids") or [])
        for injection in self._injections:
            if injection.get("consumed"):
                continue
            target_task = injection.get("task_id")
            if target_task and target_task not in names:
                continue
            want_kind = injection.get("stage_kind")
            if want_kind and stage.get("kind") != want_kind and want_kind != kind_hint:
                continue
            want_name = injection.get("name")
            if want_name and stage.get("name") != want_name:
                continue
            injection["consumed"] = True
            return injection
        return None

    def _target_progress(self) -> float:
        target = self._target
        if not target:
            return 0.0
        if target.get("duration_ms", 0) <= 0:
            return 1.0
        elapsed = self._now() - target["started_ms"]
        return max(0.0, min(1.0, elapsed / float(target["duration_ms"])))

    def _settle_target(self) -> None:
        # 模拟实测位置只在模拟动作结束后到位，不用“受理”冒充物理完成。
        if not self._target or self._target_progress() < 1.0:
            return
        self._joints.update(self._target.get("named") or {})
        pose = self._target.get("pose")
        if pose:
            self._ee[self._target["arm"]] = dict(pose)

    def _settle_gripper(self, arm: str) -> None:
        entry = self._gripper_cmd[arm]
        if entry.get("phase") != "moving":
            return
        if self._now() - entry["started_ms"] >= entry.get("duration_ms", 0):
            entry["phase"] = entry.get("result_phase", "done")
            entry["held"] = bool(entry.get("result_held"))
            entry["opening_m"] = entry.get("result_opening_m", 0.0)

    def _set_gripper(self, arm: str, mode: str, result_phase: str, result_held: bool,
                     result_opening: float, duration_ms: int, aborted: str | None = None,
                     target_m: float | None = None, contact_gap_m: float | None = None) -> None:
        entry = self._gripper_cmd[arm]
        entry.update(
            {
                "phase": "moving",
                "mode": mode,
                "started_ms": self._now(),
                "duration_ms": duration_ms,
                "result_phase": result_phase,
                "result_held": result_held,
                "result_opening_m": result_opening,
                "aborted": aborted,
                "target_m": target_m,
                "contact_gap_m": contact_gap_m,
                "preload_released": False,
            }
        )

    def submission_state(self) -> dict | None:
        with self._lock:
            return dict(self._rejected) if self._rejected else None

    # ---- 工具入口 -------------------------------------------------------
    def call(self, name: str, arguments: dict, timeout_s: float | None = None,
             stage: dict | None = None) -> dict:
        args = dict(arguments or {})
        with self._lock:
            if self._closed:
                return _fail("mock transport 已关闭", "not_connected")
            handler = getattr(self, f"_tool_{name}", None)
            if handler is None:
                return _fail(f"mock 未实现工具 {name!r}", "tool_unknown")
            try:
                return handler(args, stage)
            except KeyError as exc:
                return _fail(f"mock 参数缺失: {exc}", "bad_arguments")

    def close(self) -> None:
        with self._lock:
            self._closed = True

    # ---- 只读工具 -------------------------------------------------------
    def _tool_capabilities(self, args: dict, stage) -> dict:
        return _ok(
            {
                "rate_hz": 30,
                "available_modes": ["joints", "pose"],
                "pose_frame": "world_root",
                "armed": self._armed,
                "interfaces": ["move_joints_linear", "move_pose_linear"]
                + (["pose_global"] if self._planner else []),
                "planning": {"backend": "mock", "state": "ready" if self._planner else "unavailable",
                             "ready": self._planner, "detail": "mock", "checked_at": self._now()},
                "cameras": {"head": {"available": True}, "service_available": True, "detail": None},
                "tools": ["capabilities", "arm", "disarm", "stop", "hold", "get_status",
                          "get_joint_state", "get_ee_state", "get_gripper_state",
                          "move_joints_linear", "move_pose_linear", "move_pose_global",
                          "open_gripper", "close_gripper", "set_gripper"],
            }
        )

    def _tool_get_status(self, args: dict, stage) -> dict:
        status = {"armed": self._armed, "stopped": self._stopped, "mode": "joints"}
        if self._plan:
            now = self._now()
            plan = self._plan
            if plan.get("error_at") is not None and now >= plan["error_at"] and not plan.get("error"):
                plan["error"] = plan.get("error_reason") or "planner_unavailable"
            error = plan.get("error")
            planning = (
                {}
                if error or now - plan["started_ms"] >= self._timings["plan_ms"]
                else {"arm": plan.get("arm"), "elapsed_s": self._timings["plan_ms"] / 1000.0}
            )
            status["planning"] = planning
            status["last_plan_error"] = error
        else:
            status["planning"] = {}
            status["last_plan_error"] = None
        if self._target:
            progress = self._target_progress()
            status["plan"] = {
                "progress": round(progress, 3),
                "remaining_s": round(
                    max(0.0, self._target["duration_ms"] - (self._now() - self._target["started_ms"]))
                    / 1000.0,
                    3,
                ),
            }
        else:
            status["plan"] = None
        status["downstream"] = {
            "available": True,
            "state": "DWELL" if self._stopped else "RUNNING",
            "authorized": self._armed and not self._stopped,
        }
        return _ok({"status": status})

    def _tool_get_joint_state(self, args: dict, stage) -> dict:
        self._settle_target()
        positions = [self._joints[name] for name in cm.JOINT_NAMES]
        positions.extend([self._gripper_cmd["left"].get("opening_m") or 0.0,
                          self._gripper_cmd["right"].get("opening_m") or 0.0])
        return _ok(
            {
                "names": list(cm.JOINT_STATE_NAMES),
                "positions": positions,
                "velocities": [0.0] * cm.JOINT_STATE_DIM,
                "efforts": [0.0] * cm.JOINT_STATE_DIM,
                "age_s": 0.01,
            }
        )

    def _tool_get_ee_state(self, args: dict, stage) -> dict:
        self._settle_target()
        arm = args.get("arm")
        arms = {arm: dict(self._ee[arm])} if arm in ("left", "right") else {
            key: dict(value) for key, value in self._ee.items()
        }
        return _ok({"arms": arms, "age_s": 0.01})

    def _tool_get_gripper_state(self, args: dict, stage) -> dict:
        for arm in ("left", "right"):
            self._settle_gripper(arm)
        command = {}
        grippers = {}
        for arm, entry in self._gripper_cmd.items():
            command[arm] = {
                "mode": entry.get("mode"),
                "phase": entry["phase"],
                "target_m": entry.get("target_m"),
                "commanded_m": entry.get("target_m"),
                "measured_m": entry.get("opening_m"),
                "effort": 0.08 if entry.get("held") else 0.0,
                "contact_m": entry.get("opening_m") if entry["phase"] == "contact" else None,
                "contact_gap_m": entry.get("contact_gap_m"),
                "contact_cause": "no-follow" if entry["phase"] == "contact" else None,
                "held": entry.get("held"),
                "preload_released": entry.get("preload_released"),
                "aborted": entry.get("aborted"),
            }
            grippers[arm] = {
                "opening_m": entry.get("opening_m"),
                "opening_fraction": float(entry.get("opening_m") or 0.0) / cm.GRIPPER_TRAVEL_M,
            }
        return _ok({"travel_m": cm.GRIPPER_TRAVEL_M, "grippers": grippers, "command": command})

    def _tool_get_camera_image(self, args: dict, stage) -> dict:
        camera = args.get("camera") or "head"
        if camera not in ("head", "left", "right", "wrist_left", "wrist_right", "all"):
            return _fail(f"未知 camera={camera!r}")
        return _ok(
            {
                "camera": camera,
                "age_s": 0.02,
                "latency_ms": 5,
                "waited_s": 0.02,
                "width": int(args.get("max_width") or 640),
                "height": 480,
                "note": "mock 图像：只有元数据，不产生真实画面",
            }
        )

    def _tool_get_depth_image(self, args: dict, stage) -> dict:
        # 默认模拟普通 USB 头部：深度工具已注册但返回明确的 not a RealSense。
        if self._cfg.get("head_camera") == "realsense":
            return _ok({"min_m": 0.2, "max_m": 1.1, "mean_m": 0.42, "median_m": 0.4,
                        "valid_ratio": 0.93, "png_path": None, "preview_path": None})
        return _fail("not a RealSense: mock head_camera=usb_cam", "tool_rejected")

    # ---- 运动工具 -------------------------------------------------------
    def _motion_guard(self, stage: dict | None) -> dict | None:
        if self._stopped:
            return _fail("requires confirm=true：服务端已 stop，需现场人员重新 arm",
                         "stopped")
        if not self._armed:
            return _fail("requires confirm=true：先由现场人员 arm", "not_armed")
        return None

    def _begin_target(self, kind: str, stage: dict | None, duration_ms: int) -> dict | None:
        """新目标取消旧目标（含规划中目标），这是官方单一目标纪律的模拟。"""

        injection = self._injection(stage, kind_hint=kind)
        self._rejected = None
        self._plan = None
        if injection:
            effect = injection.get("effect")
            if effect in ("reject", "unknown"):
                reason = injection.get("reason") or f"mock 注入拒绝（{kind}）"
                self._rejected = {"state": "rejected", "reason": reason}
                return _fail(reason)
            if effect == "stall":
                duration_ms = 10 ** 9
        self._target = {
            "kind": kind,
            "started_ms": self._now(),
            "duration_ms": int(duration_ms),
            "name": (stage or {}).get("name") or kind,
        }
        return None

    def _tool_move_joints_linear(self, args: dict, stage) -> dict:
        guard = self._motion_guard(stage)
        if guard:
            return guard
        named = args.get("named") or {}
        if not isinstance(named, dict) or not named:
            return _fail("move_joints_linear 需要非空 named")
        for name, value in named.items():
            if name not in cm.JOINT_INDEX:
                return _fail(f"未知关节名 {name}")
        duration = int((stage or {}).get("sim_duration_ms") or self._timings["joint_ms"])
        failure = self._begin_target("joint", stage, duration)
        if failure:
            return failure
        self._target["named"] = {name: float(value) for name, value in named.items()}
        self._submissions.append(
            {
                "tool": "move_joints_linear",
                "named": dict(named),
                "arms": sorted({cm.joint_prefix_arm(name) for name in named}),
                "stage": (stage or {}).get("name"),
                "task_ids": list((stage or {}).get("task_ids") or []),
                "at_ms": self._now(),
            }
        )
        return _ok({"status": {"accepted": True, "named": sorted(named)}})

    def _tool_move_pose_linear(self, args: dict, stage) -> dict:
        guard = self._motion_guard(stage)
        if guard:
            return guard
        arm = args.get("arm")
        if arm not in ("left", "right"):
            return _fail("move_pose_linear 只支持单臂 left/right")
        target = [float(args.get(k, 0.0)) for k in ("x", "y", "z")]
        current = self._ee[arm]["position"]
        distance = sum((a - b) ** 2 for a, b in zip(target, current)) ** 0.5
        if distance > 0.15 + 1e-9:
            return _fail(f"target farther than 0.15 m ({distance:.3f} m)")
        duration = int((stage or {}).get("sim_duration_ms") or self._timings["pose_ms"])
        failure = self._begin_target("pose_linear", stage, duration)
        if failure:
            return failure
        self._target.update(arm=arm, pose={"position": target,
            "orientation": [float(args.get(k, default)) for k, default in
                            zip(("qx", "qy", "qz", "qw"), (0, 0, 0, 1))]})
        return _ok({"status": {"accepted": True}})

    def _tool_move_pose_global(self, args: dict, stage) -> dict:
        guard = self._motion_guard(stage)
        if guard:
            return guard
        arm = args.get("arm")
        if arm not in ("left", "right"):
            return _fail("move_pose_global 只支持单臂")
        self._rejected = None
        if not self._planner:
            self._target = None
            self._plan = {
                "started_ms": self._now(),
                "arm": arm,
                "error_at": self._now() + self._timings["plan_ms"],
                "error_reason": "planner_unavailable",
            }
            return _ok({"status": {"planning": {"arm": arm}}})
        duration = int((stage or {}).get("sim_duration_ms") or self._timings["pose_ms"])
        failure = self._begin_target("pose_global", stage, duration)
        if failure:
            return failure
        self._target.update(arm=arm, pose={
            "position": [float(args.get(k, 0.0)) for k in ("x", "y", "z")],
            "orientation": [float(args.get(k, default)) for k, default in
                            zip(("qx", "qy", "qz", "qw"), (0, 0, 0, 1))]})
        return _ok({"status": {"accepted": True}})

    # ---- 夹爪工具 -------------------------------------------------------
    def _gripper_preamble(self, args: dict, stage, tool: str) -> tuple[str | None, dict | None]:
        guard = self._motion_guard(stage)
        if guard:
            return None, guard
        arm = args.get("arm")
        if arm not in ("left", "right"):
            return None, _fail(f"{tool} 需要 arm=left/right")
        injection = self._injection(stage, kind_hint=tool)
        if injection:
            effect = injection.get("effect")
            entry = self._gripper_cmd[arm]
            if effect == "reject":
                reason = injection.get("reason") or f"mock 注入拒绝（{tool}）"
                self._rejected = {"state": "rejected", "reason": reason}
                return None, _fail(reason)
            if effect == "stale":
                entry.update({"phase": "stale_feedback", "held": False, "mode": "contact"})
                return None, _ok({"status": {"accepted": True}})
            if effect == "stall":
                entry.update({"phase": "moving", "mode": "contact", "held": False,
                              "started_ms": self._now(), "duration_ms": 10 ** 9,
                              "result_phase": "contact", "result_held": True,
                              "result_opening_m": 0.012, "aborted": None})
                return None, _ok({"status": {"accepted": True}})
            if effect == "abort":
                entry.update({"phase": "aborted", "mode": "contact", "held": False,
                              "aborted": injection.get("reason") or "effort over cap"})
                return None, _ok({"status": {"accepted": True}})
            if effect == "empty":
                entry.update({"phase": "done", "mode": "contact", "held": False,
                              "opening_m": 0.001, "contact_gap_m": 0.002})
                return None, _ok({"status": {"accepted": True}})
        return arm, None

    def _record_submission(self, tool: str, stage: dict | None, arms: list[str]) -> None:
        self._submissions.append(
            {
                "tool": tool,
                "stage": (stage or {}).get("name"),
                "task_ids": list((stage or {}).get("task_ids") or []),
                "arms": list(arms),
                "at_ms": self._now(),
                "named": {},
            }
        )

    def _tool_open_gripper(self, args: dict, stage) -> dict:
        arm, failure = self._gripper_preamble(args, stage, "gripper_open")
        if failure:
            return failure
        self._record_submission("open_gripper", stage, [arm])
        self._set_gripper(
            arm, "open", "done", False, cm.GRIPPER_TRAVEL_M,
            int((stage or {}).get("sim_duration_ms") or self._timings["gripper_open_ms"]),
        )
        return _ok({"status": {"accepted": True}})

    def _tool_close_gripper(self, args: dict, stage) -> dict:
        arm, failure = self._gripper_preamble(args, stage, "gripper_close")
        if failure:
            return failure
        self._record_submission("close_gripper", stage, [arm])
        self._set_gripper(
            arm, "contact", "contact", True, 0.012,
            int((stage or {}).get("sim_duration_ms") or self._timings["gripper_close_ms"]),
            target_m=float(args.get("min_opening_m") or 0.0), contact_gap_m=0.024,
        )
        return _ok({"status": {"accepted": True}})

    def _tool_set_gripper(self, args: dict, stage) -> dict:
        arm, failure = self._gripper_preamble(args, stage, "gripper_set")
        if failure:
            return failure
        opening = float(args.get("opening_m", 0.0))
        self._record_submission("set_gripper", stage, [arm])
        self._set_gripper(
            arm, "position", "done", False, opening,
            int((stage or {}).get("sim_duration_ms") or self._timings["gripper_close_ms"]),
            target_m=opening,
        )
        return _ok({"status": {"accepted": True}})

    # ---- 会话工具 -------------------------------------------------------
    def _tool_arm(self, args: dict, stage) -> dict:
        if args.get("confirm") is not True:
            return _fail("requires confirm=true：arm 必须由现场人员确认")
        self._armed = True
        self._stopped = False
        return _ok({"armed": True})

    def _tool_disarm(self, args: dict, stage) -> dict:
        self._armed = False
        return _ok({"armed": False, "detail": "disarm 不主动停止运动"})

    def _tool_hold(self, args: dict, stage) -> dict:
        if not self._armed:
            return _fail("requires confirm=true：未 arm 不能 hold")
        return _ok({"held": True})

    def _tool_stop(self, args: dict, stage) -> dict:
        if self._stop_unsupported:
            return _fail("STOP_UNSUPPORTED: 该配置不支持停止，请使用现场确认的停止流程",
                         "stop_unsupported")
        self._stopped = True
        self._armed = False
        self._target = None
        self._plan = None
        return _ok({"stopped": True, "armed": False,
                    "detail": "已停止目标流、取消规划并解除 arm；不保证立即机械停住"})

    # ---- 状态访问（供驱动/测试用） ---------------------------------------
    @property
    def armed(self) -> bool:
        return self._armed

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def current_target(self) -> dict | None:
        return dict(self._target) if self._target else None

    @property
    def submissions(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._submissions]

    def advance_target_progress(self) -> float:
        with self._lock:
            return self._target_progress()


class MockDriver(DriverBase):
    """mock 驱动的能力清单：默认只认单臂取放，并行与组装必须显式开启。"""

    mode = "mock"
    name = "mock"

    def __init__(self, config: dict | None = None, clock=None):
        super().__init__(config, clock)
        self._mock_cfg = dict((config or {}).get("mock") or {})
        self._transport = MockTransport(self.config, self._clock)

    def transport(self) -> MockTransport:
        return self._transport

    def get_capabilities(self) -> dict:
        cfg = self._mock_cfg
        actions = ["transfer_one"]
        if cfg.get("supports_dual_transfer"):
            actions.append("dual_transfer")
        if cfg.get("supports_execute_batch"):
            actions.extend(["execute_task", "execute_batch"])
        if cfg.get("supports_cap_bottle"):
            actions.append("cap_bottle")
        return {
            "mode": "mock",
            "supported_actions": actions,
            "supports_stop": not cfg.get("stop_unsupported", False),
            "supports_bimanual_hold": bool(cfg.get("supports_bimanual_hold", True)),
            "supports_dual_transfer": bool(cfg.get("supports_dual_transfer", False)),
            "supports_execute_batch": bool(cfg.get("supports_execute_batch", False)),
            "supports_cap_bottle": bool(cfg.get("supports_cap_bottle", False)),
            "max_parallel_tasks": int(cfg.get("max_parallel_tasks", 1)),
            "validated_skill_profiles": list(cfg.get("validated_skill_profiles") or
                                             self.config.get("validated_skill_profiles") or []),
            "driver_version": "mock-0.1.0",
            "planner_available": bool(cfg.get("planner_available", True)),
        }

    @property
    def armed(self) -> bool:
        return self._transport.armed

    def arm(self, confirm: bool) -> dict:
        result = self._transport.call("arm", {"confirm": confirm}, timeout_s=5.0)
        ok, _data, message = cm.unwrap_tool_result(result)
        return {"ok": ok, "armed": self._transport.armed if ok else None,
                "error_code": None if ok else "NOT_ARMED", "detail": message or "已 arm"}

    def disarm(self) -> dict:
        result = self._transport.call("disarm", {}, timeout_s=5.0)
        ok, _data, message = cm.unwrap_tool_result(result)
        return {"ok": ok, "armed": False, "error_code": None if ok else DRIVER_UNSUPPORTED,
                "detail": message or "已 disarm（不主动停止运动）"}

    def stop(self, command_id: str | None, now_ms: int) -> dict:
        result = self._transport.call("stop", {}, timeout_s=5.0)
        ok, data, message = cm.unwrap_tool_result(result)
        if ok:
            return {"ok": True, "stopped": True, "error_code": None,
                    "detail": str(data.get("detail") or "已发送停止（不等于已机械停稳）")}
        code = STOP_UNSUPPORTED if "STOP_UNSUPPORTED" in message else "STOP_FAILED"
        return {"ok": False, "stopped": False, "error_code": code, "detail": message}
