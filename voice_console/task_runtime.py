"""Control-console wiring: same-frame vision -> confirmed plan -> motion agent."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
import threading
from pathlib import Path

from .task_io import MotionClient, TaskIOError, VisionProvider


class TaskRuntime:
    def __init__(self, engine, config, *, vision=None, motion=None):
        from zhike.orchestration.task_bridge import TaskCoordinator
        self.engine = engine
        self.lock = threading.RLock()
        self.config = copy.deepcopy(config)
        self.vision = vision or VisionProvider(config.get("vision", {}))
        self.motion = motion or MotionClient(config.get("motion_url"))
        self.coordinator = TaskCoordinator(self.motion, config.get("routes", {}))
        self.revision = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="task-plan")
        self._future = None

    def schedule_prepare(self):
        if not self.config.get("auto_prepare", True):
            return
        revision = self._current()[0]
        if self._future is not None:
            self._future.cancel()
        def run():
            if self._current()[0] != revision:
                return
            try:
                self.prepare()
                self.engine._record_event("task", "同帧视觉任务已生成，等待清单确认与现场执行授权", "info")
            except Exception as exc:
                self.engine._record_event("task", "任务规划等待处理 · " + str(exc), "warn")
        self._future = self._executor.submit(run)

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)
        self.coordinator.invalidate("console_closed")

    @classmethod
    def from_environment(cls, engine):
        path = os.environ.get("ATLAS_TASK_CONFIG")
        if not path:
            return None
        return cls(engine, json.loads(Path(path).read_text(encoding="utf-8")))

    def _current(self):
        with self.engine.lock:
            return self.engine._input_revision, copy.deepcopy(self.engine.latest)

    def _check_revision(self):
        revision, latest = self._current()
        if self.revision is not None and revision != self.revision:
            self.coordinator.invalidate("new_input_superseded_plan")
            raise TaskIOError("PLAN_SUPERSEDED_BY_NEW_INPUT")
        return revision, latest

    def prepare(self):
        with self.lock:
            revision, latest = self._current()
            if not latest or not latest.get("understanding"):
                raise TaskIOError("NO_UNDERSTOOD_TURN")
            # Invalidate the previous plan before any slow network/vision call.
            self.coordinator.invalidate("replanning")
            understanding = latest["understanding"]
            if understanding.get("state") not in ("ready", "waiting_vision"):
                raise TaskIOError("TURN_REQUIRES_CLARIFICATION")
            if self.engine.camera is None:
                raise TaskIOError("CAMERA_NOT_AVAILABLE")
            with self.engine._vision_lock:
                pending = copy.deepcopy(self.engine._vision_pending)
            if pending and pending.get("frame"):
                frame = self.engine.camera.get(pending["frame"]["frame_id"])
            elif pending:
                raise TaskIOError("BOUND_FRAME_STILL_PENDING: 请等待取图后重新生成任务")
            else:
                frame = self.engine.camera.capture("head", trigger="task")[0]
                frame = self.engine.camera.get(frame["frame_id"])
            if frame is None:
                raise TaskIOError("BOUND_FRAME_NOT_CACHED")
            context = {key: understanding[key] for key in ("session_id", "turn_id")}
            context["input_revision"] = revision
            analyzed = self.vision.analyze(frame, context)
            if self._current()[0] != revision:
                raise TaskIOError("INPUT_CHANGED_DURING_VISION")
            for key in ("frame_id", "image_sha256"):
                if analyzed.get(key) != frame[key]:
                    raise TaskIOError("VISION_FRAME_MISMATCH")
            if understanding["state"] == "waiting_vision":
                if not pending or not pending.get("frame") or pending["frame"]["frame_id"] != frame["frame_id"]:
                    raise TaskIOError("WAITING_VISION_FRAME_NOT_BOUND")
                self.engine.provide_vision({"request_id": pending["request_id"],
                    "frame_id": frame["frame_id"], "result": analyzed.get("result")})
                understanding = self._current()[1]["understanding"]
            observations = []
            for observation in analyzed["observations"]:
                entry = dict(observation)
                expected = {**context, "frame_id": frame["frame_id"], "image_sha256": frame["image_sha256"]}
                for key, value in expected.items():
                    if key in entry and entry[key] != value:
                        raise TaskIOError("OBSERVATION_CONTEXT_MISMATCH: " + key)
                    entry[key] = value
                if "captured_at_ms" in entry and entry["captured_at_ms"] != frame["captured_at_ms"]:
                    raise TaskIOError("OBSERVATION_CAPTURE_TIME_MISMATCH")
                entry["captured_at_ms"] = frame["captured_at_ms"]
                observations.append(entry)
            with self.engine.lock:
                if self.engine._input_revision != revision:
                    raise TaskIOError("INPUT_CHANGED_DURING_PLANNING")
                understanding["input_revision"] = revision
                result = self.coordinator.prepare(understanding, frame, observations)
                self.revision = revision
            return result

    def action(self, name, payload):
        if name == "stop":
            # Do not queue stop behind a slow camera/model/submit request.
            return self.coordinator.stop()
        with self.lock:
            self._check_revision()
            context = payload.get("context", {})
            if name == "confirm":
                return self.coordinator.confirm(context)
            if name == "dispatch":
                return self.coordinator.dispatch(context, operator_confirm=payload.get("operator_confirm") is True)
            if name == "arm":
                return self.motion.arm(payload.get("operator_confirm") is True)
            raise TaskIOError("UNKNOWN_TASK_ACTION")

    def state(self):
        with self.lock:
            try:
                self._check_revision()
            except TaskIOError:
                pass
            snapshot = self.coordinator.snapshot()
            if snapshot["state"] == "running" and not snapshot.get("active_command_id") and snapshot.get("remaining_tasks"):
                revision, latest = self._check_revision()
                frame = self.engine.camera.capture("head", trigger="task_refresh")[0]
                frame = self.engine.camera.get(frame["frame_id"])
                context = {key: latest["understanding"][key] for key in ("session_id", "turn_id")}
                context["input_revision"] = revision
                try:
                    analyzed = self.vision.analyze(frame, context)
                    if self._current()[0] != revision:
                        raise TaskIOError("INPUT_CHANGED_DURING_REFRESH")
                    for key in ("frame_id", "image_sha256"):
                        if analyzed.get(key) != frame[key]:
                            raise TaskIOError("VISION_FRAME_MISMATCH")
                    observations = []
                    for entry in analyzed["observations"]:
                        merged = dict(entry)
                        for key, value in {**context, "frame_id": frame["frame_id"], "image_sha256": frame["image_sha256"]}.items():
                            if key in merged and merged[key] != value:
                                raise TaskIOError("OBSERVATION_CONTEXT_MISMATCH")
                            merged[key] = value
                        if "captured_at_ms" in merged and merged["captured_at_ms"] != frame["captured_at_ms"]:
                            raise TaskIOError("OBSERVATION_CAPTURE_TIME_MISMATCH")
                        merged["captured_at_ms"] = frame["captured_at_ms"]
                        observations.append(merged)
                    self.coordinator.refresh_observations(frame, observations)
                except Exception:
                    self.coordinator.invalidate("refresh_failed")
                    raise
            return self.coordinator.poll()
