"""Reviewed task proposals and a serial motion queue, separate from display state.

No arm calls, coordinates, model calls, or display-state based authorization.
Unknown transport outcomes retain the command ID and block resubmission.
"""
from copy import deepcopy
import hashlib
import json
import re
import threading
import time
import uuid


class TaskBridgeError(ValueError):
    pass


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _required(value, name):
    if not isinstance(value, str) or not value.strip():
        raise TaskBridgeError("REQUIRED: " + name)
    return value


class TaskCoordinator:
    def __init__(self, motion_client, routes, *, clock_ms=None, confirmation_ttl_ms=30000,
                 observation_ttl_ms=5000, max_tasks=20):
        self.client = motion_client
        self.routes = deepcopy(routes)
        self.clock = clock_ms or (lambda: int(time.time() * 1000))
        self.ttl = int(confirmation_ttl_ms)
        self.observation_ttl = int(observation_ttl_ms)
        self.max_tasks = int(max_tasks)
        if min(self.ttl, self.observation_ttl, self.max_tasks) <= 0:
            raise TaskBridgeError("INVALID_LIMIT")
        self._lock = threading.RLock()
        self._order = {}
        self._base_order = {}
        self._input_key = None
        self._dispatched_inputs = set()
        self._session = None
        self._revision = 0
        self._state = "idle"
        self._confirmation = None
        self._commands = []
        self._observations = []
        self._scene_evidence = None
        self._index = 0
        self._active = None
        self._error = None
        self._feedback = None
        self._invalidated = False
        self._io_generation = 0

    def snapshot(self):
        with self._lock:
            return deepcopy({"state": self._state, "confirmation": self._confirmation,
                "order": list(self._order.values()), "commands": self._commands,
                "completed_tasks": self._index, "next_index": self._index,
                "remaining_tasks": max(0, len(self._commands) - self._index),
                "scene_evidence": self._scene_evidence, "active_command_id": self._active,
                "feedback": self._feedback, "error": self._error,
                "execution_authorized": False, "requires_operator_confirmation": True,
                "placement_verified": False, "safe_for_pickup": False})

    def invalidate(self, reason="input_changed"):
        with self._lock:
            self._invalidated = True
            self._error = str(reason)
            # An in-flight command may still be moving: never free that slot.
            self._state = "unknown" if self._active else "invalidated"
            return self.snapshot()

    def prepare(self, understanding, frame, observations, routes=None):
        with self._lock:
            if self._active or self._state in ("running", "unknown", "stopping"):
                raise TaskBridgeError("IN_FLIGHT_LOCKED")
            # A failed preparation must invalidate any previously confirmed plan.
            self._state, self._confirmation = "invalidated", None
            self._invalidated = True
            u, f = deepcopy(understanding), deepcopy(frame)
            if not isinstance(observations, list):
                raise TaskBridgeError("OBSERVATIONS_REQUIRED")
            if not isinstance(u, dict) or u.get("state") != "ready":
                raise TaskBridgeError("UNDERSTANDING_NOT_READY")
            session = _required(u.get("session_id"), "session_id")
            turn = _required(u.get("turn_id"), "turn_id")
            revision = u.get("_input_revision", u.get("input_revision", u.get("order_version", 0)))
            if type(revision) is not int or revision < 0:
                raise TaskBridgeError("INVALID_INPUT_REVISION")
            key = (session, turn, revision)
            if key in self._dispatched_inputs:
                raise TaskBridgeError("INPUT_ALREADY_DISPATCHED")
            if not isinstance(f, dict):
                raise TaskBridgeError("FRAME_REQUIRED")
            frame_id = _required(f.get("frame_id"), "frame_id")
            sha = f.get("image_sha256")
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise TaskBridgeError("FRAME_HASH_REQUIRED")
            if isinstance(f.get("_image"), bytes) and hashlib.sha256(f["_image"]).hexdigest() != sha:
                raise TaskBridgeError("FRAME_CONTENT_MISMATCH")
            base = self._base_order if key == self._input_key else self._order
            # A sent cycle is never implicitly included in a new cycle: some
            # units may already have been delivered, even after stop/failure.
            if self._input_key in self._dispatched_inputs:
                base = {}
            if self._session is not None and session != self._session:
                base = {}
            order = deepcopy(base)
            tasks = u.get("tasks")
            if not isinstance(tasks, list) or not tasks:
                raise TaskBridgeError("EMPTY_TASKS")
            for task in tasks:
                if not isinstance(task, dict):
                    raise TaskBridgeError("INVALID_TASK")
                item = _required(task.get("item_id"), "item_id")
                op = task.get("operation", "set_quantity")
                if op == "remove_item":
                    order.pop(item, None)
                    continue
                if op not in ("set_quantity", "add_quantity"):
                    raise TaskBridgeError("UNSUPPORTED_OPERATION")
                qty = task.get("quantity")
                if type(qty) is not int or not 1 <= qty <= self.max_tasks:
                    raise TaskBridgeError("INVALID_QUANTITY")
                if op == "add_quantity":
                    qty += order.get(item, {}).get("quantity", 0)
                order[item] = {"item_id": item, "quantity": qty,
                               "display_name": task.get("display_name") or item}
            if sum(row["quantity"] for row in order.values()) > self.max_tasks:
                raise TaskBridgeError("QUEUE_LIMIT")
            mapping = deepcopy(self.routes if routes is None else routes)
            selected = []
            commands = []
            nonce = uuid.uuid4().hex
            next_revision = self._revision + 1
            for item, row in order.items():
                route = mapping.get(item) if isinstance(mapping, dict) else None
                if not isinstance(route, dict) or route.get("action", "transfer_one") != "transfer_one":
                    raise TaskBridgeError("UNCONFIGURED_ROUTE: " + item)
                source = _required(route.get("source_id"), "source_id")
                drop = _required(route.get("drop_id"), "drop_id")
                arm = route.get("arm")
                profile = _required(route.get("skill_profile"), "skill_profile")
                if arm not in ("left", "right") or not re.fullmatch(r"S[1-9][0-9]*", source) or not re.fullmatch(r"D_[A-Z0-9_]+", drop):
                    raise TaskBridgeError("INVALID_ROUTE")
                matches = [o for o in observations if isinstance(o, dict)
                           and o.get("item_id") == item and o.get("source_id") == source]
                if len(matches) != 1:
                    raise TaskBridgeError("MISSING_OR_AMBIGUOUS_SOURCE: " + item)
                obs = deepcopy(matches[0])
                if any(obs.get(k) != value for k, value in (("session_id", session), ("turn_id", turn),
                           ("frame_id", frame_id), ("image_sha256", sha))) or obs.get("reliable") is not True:
                    raise TaskBridgeError("OBSERVATION_BINDING_MISMATCH")
                self._check_age(obs)
                target = _required(obs.get("target_id"), "target_id")
                selected.append(obs)
                for unit in range(row["quantity"]):
                    tid = "task_" + nonce + "_" + str(len(commands))
                    step = {"task_id": tid, "request_id": u.get("request_id"), "reference_id": frame_id,
                        "action": "transfer_one", "item_id": item, "target_id": target,
                        "source_id": source, "drop_id": drop, "arm": arm, "skill_profile": profile,
                        "expected_scene_id": f.get("scene_id"), "depends_on": [],
                        "resources": sorted(["arm:" + arm, "source:" + source, "drop:" + drop, "object:" + target])}
                    commands.append({"schema_version": "1.1", "command_id": "cmd_" + tid,
                        "session_id": session, "order_version": next_revision, "created_at_ms": self.clock(),
                        "action": "execute_task", "plan_id": "plan_" + nonce, "tasks": [step], "targets": [],
                        "arm": None, "grasp_profile": None, "expected_scene_id": f.get("scene_id"),
                        "confirmation_id": "confirm_" + nonce})
            digest = hashlib.sha256(_json({"commands": commands, "order": order, "observations": selected,
                                          "frame_id": frame_id, "image_sha256": sha}).encode()).hexdigest()
            confirmation = {"session_id": session, "turn_id": turn, "input_revision": revision,
                "order_version": next_revision, "frame_id": frame_id, "image_sha256": sha,
                "plan_digest": digest, "confirmation_id": "confirm_" + nonce,
                "expires_at_ms": self.clock() + self.ttl}
            self._base_order, self._order = deepcopy(base), order
            self._input_key, self._session, self._revision = key, session, next_revision
            self._commands, self._observations, self._confirmation = commands, selected, confirmation
            self._scene_evidence = {"frame_id": frame_id, "image_sha256": sha, "refreshed_at_ms": self.clock()}
            self._index, self._active, self._error, self._feedback = 0, None, None, None
            self._invalidated = False
            self._state = "prepared" if commands else "empty"
            return self.snapshot()

    def refresh_observations(self, frame, observations):
        """Reobserve remaining units without changing the confirmed plan identity.

        This is a freshness check, never a way to substitute another target or
        source. Failure blocks the queue so old evidence cannot be reused.
        """
        with self._lock:
            if (self._state != "running" or self._active is not None or self._invalidated
                    or self._index >= len(self._commands)):
                raise TaskBridgeError("NOT_AT_REFRESH_BOUNDARY")
            try:
                if not isinstance(frame, dict) or not isinstance(observations, list):
                    raise TaskBridgeError("REFRESH_FRAME_REQUIRED")
                frame_id = _required(frame.get("frame_id"), "frame_id")
                sha = frame.get("image_sha256")
                if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
                    raise TaskBridgeError("FRAME_HASH_REQUIRED")
                if frame_id == self._scene_evidence["frame_id"]:
                    raise TaskBridgeError("NEW_FRAME_REQUIRED")
                if isinstance(frame.get("_image"), bytes) and hashlib.sha256(frame["_image"]).hexdigest() != sha:
                    raise TaskBridgeError("FRAME_CONTENT_MISMATCH")
                expected = {(cmd["tasks"][0]["item_id"], cmd["tasks"][0]["source_id"],
                             cmd["tasks"][0]["target_id"]) for cmd in self._commands[self._index:]}
                selected = []
                for item, source, target in sorted(expected):
                    candidates = [o for o in observations if isinstance(o, dict) and o.get("item_id") == item]
                    if len(candidates) != 1:
                        raise TaskBridgeError("REFRESH_MISSING_OR_AMBIGUOUS_TARGET")
                    observation = deepcopy(candidates[0])
                    binding = {"item_id": item, "source_id": source, "target_id": target,
                        "session_id": self._confirmation["session_id"],
                        "turn_id": self._confirmation["turn_id"], "frame_id": frame_id,
                        "image_sha256": sha}
                    if any(observation.get(k) != v for k, v in binding.items()) or observation.get("reliable") is not True:
                        raise TaskBridgeError("REFRESH_TARGET_CHANGED")
                    self._check_age(observation)
                    selected.append(observation)
                self._observations = selected
                self._scene_evidence = {"frame_id": frame_id, "image_sha256": sha,
                                        "refreshed_at_ms": self.clock()}
                self._error = None
            except (TaskBridgeError, TypeError, ValueError) as exc:
                self._observations = []
                self._state, self._error = "failed", str(exc)
                raise
            return self.snapshot()

    def _check_age(self, observation):
        captured = observation.get("captured_at_ms")
        if type(captured) is not int or not 0 <= self.clock() - captured <= self.observation_ttl:
            raise TaskBridgeError("OBSERVATION_EXPIRED")

    def _check_context(self, context):
        if self._invalidated or not isinstance(context, dict) or _json(context) != _json(self._confirmation):
            raise TaskBridgeError("CONFIRMATION_MISMATCH_OR_INVALIDATED")
        if self.clock() >= context["expires_at_ms"]:
            self._state = "expired"
            raise TaskBridgeError("CONFIRMATION_EXPIRED")

    def confirm(self, context):
        with self._lock:
            self._check_context(context)
            if self._state != "prepared":
                raise TaskBridgeError("NOT_PREPARED")
            self._state = "confirmed"
            return self.snapshot()

    def dispatch(self, context, operator_confirm=False):
        with self._lock:
            self._check_context(context)
            if operator_confirm is not True:
                raise TaskBridgeError("EXPLICIT_OPERATOR_CONFIRMATION_REQUIRED")
            if self._state != "confirmed":
                raise TaskBridgeError("NOT_CONFIRMED_OR_ALREADY_SENT")
            for observation in self._observations:
                self._check_age(observation)
            self._dispatched_inputs.add(self._input_key)
            self._state = "running"
            self._submit_next()
            return self.snapshot()

    def _submit_next(self):
        if self._invalidated:
            self._state = "invalidated"
            return
        if self._index >= len(self._commands):
            self._state = "completed"  # control completion only, never verified pickup
            return
        try:
            for observation in self._observations:
                self._check_age(observation)
        except TaskBridgeError as exc:
            self._state, self._error = "failed", str(exc)
            return
        command = self._commands[self._index]
        self._active = command["command_id"]  # reserve BEFORE a potentially ambiguous call
        self._state = "running"
        self._perform_io("submit", self._active, deepcopy(command))

    def _perform_io(self, method, command_id, argument):
        # Called only inside one public method's lock scope. Never hold that
        # lock over HTTP: stop and snapshot must remain responsive.
        self._io_generation += 1
        generation = self._io_generation
        self._lock.release()
        response, error = None, None
        try:
            response = getattr(self.client, method)(argument)
        except Exception as exc:
            error = type(exc).__name__
        finally:
            self._lock.acquire()
        if self._active != command_id or generation != self._io_generation:
            return  # a stop/newer read superseded this delayed response
        if error:
            self._state, self._error = "unknown", error
        else:
            self._consume(response)

    def _consume(self, response):
        if isinstance(response, dict) and isinstance(response.get("feedback"), dict):
            response = response["feedback"]
        if (not isinstance(response, dict) or response.get("command_id") != self._active
                or (response.get("session_id") is not None and response["session_id"] != self._session)):
            self._state, self._error = "unknown", "UNBOUND_FEEDBACK"
            return
        self._feedback = deepcopy(response)
        state = response.get("state")
        if state == "completed":
            self._active = None
            self._index += 1
            self._state = "invalidated" if self._invalidated else ("completed" if self._index == len(self._commands) else "running")
        elif state in ("rejected", "failed", "cancelled", "stopped"):
            self._active = None
            self._state = "failed" if state in ("failed", "rejected") else "stopped"
            self._error = response.get("error_code") or state
        elif state in ("accepted", "running", "executing"):
            self._state = "unknown" if self._invalidated else "running"
        else:
            self._state = "unknown"

    def poll(self):
        with self._lock:
            if self._active:
                self._perform_io("poll", self._active, self._active)
            elif self._state == "running":
                self._submit_next()
            return self.snapshot()

    def stop(self):
        with self._lock:
            self._invalidated = True
            if self._active:
                self._state = "stopping"
                self._perform_io("stop", self._active, self._active)
            else:
                self._state = "stopped"
            return self.snapshot()
