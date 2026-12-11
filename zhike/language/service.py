"""zhike.language.service —— 语言模块统一公开类。

LanguageService 组合：离线意图解析（parser）、活动资料问答（knowledge）、
可选模型适配（providers）、播报展示与语音适配（speech / speech_providers）。

职责边界：本模块只提出解释（Intent / KnowledgeAnswer）。订单版本、确认窗口、
已交付数量、库存账本由版块四调度层唯一维护。需要视觉判断的 reference
（rank / pointing）原样返回给版块四转交版块二，本模块绝不凭语言猜测当前位置。
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from .knowledge import KnowledgeEngine
from .parser import (
    IntentValidationError,
    ItemCatalog,
    UtteranceParser,
    load_json_file,
    validate_intent,
    validate_reference,
)
from .providers import ProviderFormatError, ProviderUnavailable, build_intent_refine_prompt, create_provider
from .speech import SpeechHub
from .input_filter import InputSuppressionGate

_PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
_EXAMPLES_DIR = os.path.join(_PACKAGE_DIR, "examples")

_MODEL_REFINE_INSTRUCTIONS = (
    "只接受 item/rank/pointing 引用与三种操作；模型不得给出 confirmation、"
    "cancel_order 或任何物理动作。模型结果仅在离线解析需要澄清时作为候选采用，"
    "且仍需通过本模块协议校验。"
)


class LanguageService:
    """版块一对外唯一入口。所有消息均为普通 dict，协议版本 1.0。"""

    def __init__(self, config: Optional[dict] = None):
        config = dict(config or {})
        self.config = config
        # Share this instance with listen_for_speech(input_gate=...). Actual
        # playback owners call the extension methods below; synthesis is not playback.
        self.input_gate = config.get("input_gate") or InputSuppressionGate()
        catalog_path = config.get("catalog_path") or os.path.join(_EXAMPLES_DIR, "catalog.json")
        guide_path = config.get("guide_path") or os.path.join(_EXAMPLES_DIR, "activity_guide.json")
        self._catalog = ItemCatalog(load_json_file(catalog_path, "catalog"))
        self._parser = UtteranceParser(
            self._catalog,
            {
                "default_quantity": config.get("default_quantity", 1),
                "max_quantity_per_item": config.get("max_quantity_per_item", 5),
            },
        )
        self._knowledge = KnowledgeEngine(guide_path)
        self.timeout_s = float(config.get("timeout_s", 8))
        if self.timeout_s <= 0:
            raise ValueError("timeout_s 必须为正数")
        self._provider = create_provider(config)
        self._use_model = self._provider is not None and bool(
            config.get("use_model_for_intent", True)
        )
        self.last_model_error: Optional[str] = None
        self._last_item_by_session: Dict[str, str] = {}
        speech_config = dict(config.get("speech") or {})
        speech_config.setdefault("audio_cases_path", os.path.join(_EXAMPLES_DIR, "audio_cases.jsonl"))
        speech_config.setdefault("audio_dir", os.path.join(_EXAMPLES_DIR, "audio"))
        self._speech = SpeechHub(
            {
                "speech_mode": config.get("speech_mode", "text"),
                "text_display_ms": config.get("text_display_ms", 400),
                "speech": speech_config,
                "record": config.get("record") or {},
                "runtime_dir": config.get("runtime_dir"),
            }
        )
        # hardware_profile 属部署信息（规则 6）；语言模块只保留不解释。
        profile = config.get("hardware_profile")
        self.hardware_profile = dict(profile) if isinstance(profile, dict) else None

    # ------------------------------------------------------------------
    # 固定公开接口
    # ------------------------------------------------------------------
    def interpret(self, text: str, context: dict) -> dict:
        """文本 → Intent。先离线规则；仅当离线结果需要澄清且模型可用时做候选修正。"""
        last_item = None
        session_id = context.get("session_id") if isinstance(context, dict) else None
        if isinstance(session_id, str):
            last_item = self._last_item_by_session.get(session_id)
        intent = self._parser.parse(text, context, last_item_id=last_item)
        self._remember_items(session_id, intent)

        if intent["needs_clarification"] and self._use_model:
            refined = self._model_refine(text, context, intent)
            if refined is not None:
                intent = refined
        validate_intent(intent)
        return intent

    def answer_question(self, question: str, context: dict) -> dict:
        """问题 → KnowledgeAnswer。引用逐字来自 guide_path 文件；无依据 supported=False。"""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question 必须是非空字符串")
        if not isinstance(context, dict):
            raise ValueError("context 必须是字典")
        return self._knowledge.answer(question)

    def transcribe(self, audio_path: str) -> str:
        """录音文件 → 文字。实际后端由 speech.asr 配置；模拟回放结果标注 replay_simulated。"""
        return self._speech.transcribe(audio_path)

    def present(self, reply: dict, now_ms: int) -> str:
        """展示/播报一条 ReplyRequest，返回 presentation_id。"""
        return self._speech.present(reply, now_ms)

    def poll_presentation(self, presentation_id: str, now_ms: int) -> dict:
        return self._speech.poll_presentation(presentation_id, now_ms)

    def close(self) -> None:
        self._speech.close()

    # ------------------------------------------------------------------
    # 扩展入口（非协议固定接口，供版块四联调使用）
    # ------------------------------------------------------------------
    def begin_turn(self, session_id: str, turn_id: str, now_ms: int) -> int:
        return self._speech.begin_turn(session_id, turn_id, now_ms)

    def output_playback_started(self, output_id: str) -> None:
        self.input_gate.begin(output_id)

    def output_playback_finished(self, output_id: str) -> None:
        self.input_gate.end(output_id)

    def transcribe_for_turn(self, audio_path: str, session_id: str, turn_id: str) -> dict:
        """带 session/turn 门控的转写；过时结果 accepted=False。"""
        return self._speech.transcribe_for_turn(audio_path, session_id, turn_id)

    def record_push_to_talk(self, output_path: Optional[str] = None) -> str:
        return self._speech.record_push_to_talk(output_path)

    def provider_status(self) -> Dict[str, Any]:
        provider = self._provider
        if provider is None:
            return {"intent_backend": "offline_rules", "available": True, "reason": None}
        status = provider.status()
        return {"intent_backend": provider.name, **status}

    def speech_status(self) -> Dict[str, Any]:
        return self._speech.status()

    def catalog_display_name(self, item_id: str) -> str:
        return self._catalog.display_name(item_id)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _remember_items(self, session_id: Any, intent: Dict[str, Any]) -> None:
        if not isinstance(session_id, str):
            return
        for change in intent["changes"]:
            reference = change["reference"]
            if reference["kind"] == "item" and change["operation"] in ("set_quantity", "add_quantity"):
                self._last_item_by_session[session_id] = reference["item_id"]

    def _model_refine(self, text: str, context: dict, offline: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            prompt = build_intent_refine_prompt(
                text, context, ",".join(sorted(self._catalog.item_by_id))
            )
            raw = self._provider.complete(prompt, timeout_s=self.timeout_s)
            data = _extract_changes(raw)
        except (ProviderUnavailable, ProviderFormatError) as exc:
            self.last_model_error = str(exc)
            return None
        except Exception as exc:  # 模型后端任何意外都不能影响主链路
            self.last_model_error = f"MODEL_UNEXPECTED: {exc.__class__.__name__}"
            return None
        changes, needs, clarification = data
        if not changes and not needs:
            self.last_model_error = "MODEL_NO_USEFUL_OUTPUT"
            return None
        refined = dict(offline)
        refined["changes"] = changes
        refined["needs_clarification"] = needs
        refined["clarification_text"] = clarification if needs else None
        if needs and not refined["clarification_text"]:
            refined["clarification_text"] = "模型也无法确定需求，请再说一遍品类和数量。"
        try:
            validate_intent(refined)
        except IntentValidationError as exc:
            self.last_model_error = f"MODEL_OUTPUT_INVALID: {exc}"
            return None
        self.last_model_error = None
        return refined


def _extract_changes(raw: str):
    from .providers import extract_json_object

    data = extract_json_object(raw)
    raw_changes = data.get("changes")
    if raw_changes is None or not isinstance(raw_changes, list):
        raise ProviderFormatError("MODEL_MISSING_CHANGES: 缺少 changes 列表")
    changes = []
    for entry in raw_changes:
        if not isinstance(entry, dict):
            raise ProviderFormatError("MODEL_BAD_CHANGE: change 必须是对象")
        operation = entry.get("operation")
        if operation not in ("set_quantity", "add_quantity", "remove_item"):
            raise ProviderFormatError(f"MODEL_BAD_OPERATION: {operation!r}")
        reference = entry.get("reference")
        validate_reference(reference)
        quantity = entry.get("quantity")
        if operation == "remove_item":
            if quantity is not None:
                raise ProviderFormatError("MODEL_BAD_QUANTITY: remove_item quantity 必须为 null")
        elif isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ProviderFormatError("MODEL_BAD_QUANTITY: quantity 必须是正整数")
        changes.append({"operation": operation, "reference": reference, "quantity": quantity})
    needs = bool(data.get("needs_clarification", False))
    clarification = data.get("clarification_text")
    if clarification is not None and not isinstance(clarification, str):
        raise ProviderFormatError("MODEL_BAD_CLARIFICATION")
    return changes, needs, clarification
