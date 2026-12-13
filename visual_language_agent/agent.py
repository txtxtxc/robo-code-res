"""Explicit FSM + conditional routing, with injected observations and clock."""
from copy import deepcopy
import math
import threading
import time
from types import SimpleNamespace
import uuid

from transitions import Machine

from .frames import bind_frame, validate_point
from .parser import parse_utterance, item_info, find_item_id
from .speech_normalizer import normalize_speech, has_multiple_references


class UnderstandingAgent:
    """One active turn per instance. Use a separate instance for each visitor.

    READY means semantic proposals and a prompt preview, never confirmed orders
    or completed model/robot execution. Vision is pushed in by ml's owner.
    """
    STATES = ("idle", "parsing", "waiting_vision", "clarifying", "ready", "cancelled", "failed", "ignored")

    def __init__(self, *, clock=None, vision_timeout_s=10):
        if type(vision_timeout_s) not in (int, float) or not math.isfinite(vision_timeout_s) or vision_timeout_s <= 0:
            raise ValueError("vision_timeout_s must be finite and positive")
        self._clock = clock or time.monotonic
        self._timeout = vision_timeout_s
        self._lock = threading.RLock()
        self._model = SimpleNamespace()
        self._machine = Machine(self._model, states=self.STATES, initial="idle", auto_transitions=False,
                                transitions=[
                                    ["begin", "*", "parsing"],
                                    ["wait_visual", "parsing", "waiting_vision"],
                                    ["ask", ["parsing", "waiting_vision"], "clarifying"],
                                    ["finish", ["parsing", "waiting_vision"], "ready"],
                                    ["ignore", "parsing", "ignored"],
                                    ["abort", "*", "cancelled"],
                                    ["fail", ["parsing", "waiting_vision"], "failed"],
                                ])
        self._data = {"state": "idle", "trace": [], "tasks": [], "frame": None,
                      "physbrain_preview": None, "execution_authorized": False}
        self._deadline = None

    def _transition(self, event):
        old = self._model.state
        self._model.trigger(event)
        self._data["state"] = self._model.state
        self._data["trace"].append({"from": old, "event": event, "to": self._model.state})

    def snapshot(self):
        with self._lock:
            return deepcopy(self._data)

    def start_turn(self, text, *, session_id, turn_id, order_version=0, frame=None, vision=None):
        for key, value in (("session_id", session_id), ("turn_id", turn_id)):
            if not isinstance(value, str) or not value.strip() or len(value) > 128:
                raise ValueError("INVALID_" + key.upper())
        if type(order_version) is not int or order_version < 0:
            raise ValueError("INVALID_ORDER_VERSION")
        if not isinstance(text, str) or not text.strip() or len(text) > 2000:
            raise ValueError("INVALID_TEXT")
        with self._lock:
            self._data = {"request_id": uuid.uuid4().hex, "session_id": session_id,
                          "turn_id": turn_id, "order_version": order_version,
                          "raw_text": text, "route": None, "changes": [], "tasks": [],
                          "frame": None, "physbrain_preview": None, "trace": [],
                          "clarification": None, "error": None,
                          "execution_authorized": False, "physbrain_called": False}
            self._deadline = None
            self._transition("begin")
            try:
                parsed = parse_utterance(text)
                self._data["normalized_text"] = normalize_speech(text)
                self._data["changes"] = deepcopy(parsed["changes"])
                if parsed["kind"] == "cancel":
                    self._transition("abort")
                elif parsed["kind"] == "ignore":
                    self._data["note"] = parsed["reason"]
                    self._transition("ignore")
                elif parsed["kind"] == "clarify":
                    self._ask(parsed["reason"])
                else:
                    references = [c for c in parsed["changes"] if c["reference"]["kind"] != "item"]
                    if not references:
                        self._data["route"] = "language_only"
                        self._finish()
                    elif len(references) > 1 or has_multiple_references(text):
                        self._ask("这句话有多个视觉指代，请逐项说出名称或分别指向。")
                    elif references[0]["reference"]["kind"] == "rank":
                        self._ask("首版尚未验证访客视角排序，请说出物品名称或直接指向。")
                    else:
                        self._data["route"] = "visual"
                        if frame is not None:
                            self._data["frame"] = bind_frame(frame)
                        self._deadline = self._clock() + self._timeout
                        self._transition("wait_visual")
                        if vision is not None:
                            return self.provide_vision(vision)
            except (ValueError, KeyError, TypeError) as exc:
                self._data["error"] = str(exc)
                self._transition("fail")
            return self.snapshot()

    def start_capture(self, capture, *, order_version=0):
        """Accept an existing final ASR result, without running ASR again."""
        if not isinstance(capture, dict) or capture.get("asr_status") != "final":
            raise ValueError("ASR_NOT_FINAL")
        return self.start_turn(capture.get("raw_text", capture.get("text")),
                               session_id=capture.get("session_id"), turn_id=capture.get("turn_id"),
                               order_version=order_version)

    def _ask(self, reason):
        self._data["tasks"] = []
        self._data["physbrain_preview"] = None
        self._data["clarification"] = reason
        self._transition("ask")

    def tick(self):
        with self._lock:
            if self._model.state == "waiting_vision" and self._clock() >= self._deadline:
                self._ask("等待同一图像的视觉结果超时，请重新指向或直接说物品名称。")
                self._data["error"] = "VISION_TIMEOUT"
            return self.snapshot()

    def cancel(self):
        with self._lock:
            self._data.update(tasks=[], physbrain_preview=None)
            self._transition("abort")
            return self.snapshot()

    def provide_vision(self, observation, *, frame=None, image_bytes=None):
        with self._lock:
            self.tick()
            if not isinstance(observation, dict):
                raise ValueError("VISION_INVALID")
            keys = ("request_id", "session_id", "turn_id", "order_version")
            if self._model.state != "waiting_vision" or any(
                    type(observation.get(k)) is not type(self._data.get(k)) or
                    observation.get(k) != self._data.get(k) for k in keys):
                result = self.snapshot()
                result["ignored_observation"] = "stale_or_inactive"
                return result
            try:
                anchor = bind_frame(frame, image_bytes) if frame is not None else self._data["frame"]
                if anchor is None:
                    raise ValueError("FRAME_REQUIRED: supply ml's original frame")
                if self._data["frame"] is not None and any(
                        anchor[k] != self._data["frame"][k] for k in
                        ("frame_id", "image_sha256", "camera_id", "width", "height")):
                    raise ValueError("FRAME_REBIND_FORBIDDEN")
                if (observation.get("frame_id") != anchor["frame_id"] or
                        observation.get("image_sha256") != anchor["image_sha256"]):
                    raise ValueError("VISION_FRAME_MISMATCH")
                self._data["frame"] = anchor
                raw = observation.get("result")
                if not isinstance(raw, dict) or raw.get("status") not in ("unique", "ambiguous", "unknown", "error"):
                    raise ValueError("VISION_RESULT_INVALID")
                self._data["vision_evidence"] = deepcopy(raw)
                if raw["status"] == "error":
                    raise ValueError("VISION_ERROR: " + str(raw.get("reason", "unavailable")))
                if raw["status"] != "unique" or raw.get("tip_reliable") is not True:
                    self._ask("指向结果不唯一或证据尚未声明可靠，请重新指向或说出名称。")
                else:
                    validate_point(raw.get("tip_px"), anchor)
                    item_id = find_item_id(raw.get("target_name", ""))
                    hint = next((c["reference"].get("item_id_hint") for c in self._data["changes"]
                                 if c["reference"]["kind"] == "pointing"), None)
                    spatial = next((c["reference"].get("spatial_constraint") for c in self._data["changes"]
                                    if c["reference"].get("spatial_constraint")), None)
                    attributes = next((c["reference"].get("visual_attributes") for c in self._data["changes"]
                                       if c["reference"].get("visual_attributes")), None)
                    if item_id is None:
                        self._ask("视觉目标不在已配置词典中，请说明物品名称。")
                    elif hint is not None and hint != item_id:
                        self._ask("语音中的物品名称与指向结果不一致，请重新说明。")
                    elif spatial:
                        self._ask("已识别物品，但左右位置的视角和视觉证据尚未验证，请明确视角或直接指向。")
                    elif attributes:
                        self._ask("已识别物品品类，但外观条件尚未由视觉验证，请核对具体物品。")
                    else:
                        self._finish(item_id)
            except (ValueError, KeyError, TypeError) as exc:
                self._data["error"] = str(exc)
                self._data.update(tasks=[], physbrain_preview=None)
                self._transition("fail")
            return self.snapshot()

    def _finish(self, resolved_item=None):
        tasks = []
        for change in self._data["changes"]:
            reference = change["reference"]
            item_id = reference.get("item_id") if reference["kind"] == "item" else resolved_item
            info = item_info(item_id)
            quantity = change["quantity"]
            if change["operation"] not in ("set_quantity", "add_quantity", "remove_item"):
                raise ValueError("UNSUPPORTED_OPERATION")
            if change["operation"] == "remove_item":
                if quantity not in (None, 0):
                    raise ValueError("INVALID_REMOVAL_QUANTITY")
            elif type(quantity) is not int or not 1 <= quantity <= 20:
                raise ValueError("INVALID_QUANTITY")
            task = {"item_id": item_id, "display_name": info["display_name"],
                          "quantity": quantity, "operation": change["operation"],
                          "skill": "deliver", "reference_kind": reference["kind"],
                          "semantic_only": True}
            # Conditions remain part of the semantic task contract. Their presence
            # never skips the vision checks above or grants execution permission.
            for key in ("visual_attributes", "spatial_constraint"):
                if key in reference:
                    task[key] = deepcopy(reference[key])
            tasks.append(task)
        if not tasks:
            self._ask("请明确说出需要什么物品。")
            return
        self._data["tasks"] = tasks
        if resolved_item is not None:
            info = item_info(resolved_item)
            self._data["physbrain_preview"] = {
                "task_type": "point", "instruction": f"Please point out the {info['english_name']} menu card.",
                "official_tool": "pb_locate", "target": f"the {info['english_name']} menu card",
                "frame": deepcopy(self._data["frame"]), "image_role": "reference_selection",
                "preview_only": True, "requires_fresh_workspace_image_for_motion": True}
        self._transition("finish")
