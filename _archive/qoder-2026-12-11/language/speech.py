"""zhike.language.speech —— 播报展示状态机与 ASR 结果门控。

* ``present`` 返回 presentation_id；``poll_presentation`` 固定返回
  ``{presentation_id, state, finished_at_ms, mode, error_code}``。
* 文本模式（speech_mode=text）：present 后进入 playing，展示满
  ``text_display_ms``（初始调试值，代表界面朗读/显示耗时）后 completed。
  界面必须向操作员说明这是文本模式。
* TTS 模式（speech_mode=tts）：后台线程合成，不阻塞主界面；失败保留文字展示，
  状态字典明确 mode=text 且带 error_code，绝不谎称已播报。
* 展示完成只意味着话语或文本已展示完毕；订单确认仍由调度层打开窗口。
* ASR 结果与 session_id/turn_id 关联：新一轮需求开始后，迟到的旧轮识别结果
  accepted=False，不得覆盖。
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

from .speech_providers import TtsError, create_synthesizer, create_transcriber

VALID_STATES = ("queued", "playing", "completed", "failed")


class SpeechHub:
    def __init__(self, config: Optional[Dict[str, Any]] = None, runtime_dir: Optional[str] = None):
        config = dict(config or {})
        self.speech_mode = str(config.get("speech_mode", "text")).lower()
        if self.speech_mode not in ("text", "tts"):
            raise ValueError("speech_mode 只能是 text 或 tts")
        try:
            self.text_display_ms = int(config.get("text_display_ms", 400))
        except (TypeError, ValueError) as exc:
            raise ValueError("text_display_ms 必须是整数") from exc
        if self.text_display_ms < 0:
            raise ValueError("text_display_ms 不能为负")
        package_dir = os.path.dirname(os.path.abspath(__file__))
        self.runtime_dir = runtime_dir or config.get("runtime_dir") or os.path.join(
            os.path.dirname(os.path.dirname(package_dir)), "runtime", "language", "tts"
        )
        speech_config = dict(config.get("speech") or {})
        self._transcriber = create_transcriber(speech_config)
        self._synthesizer = create_synthesizer(speech_config) if self.speech_mode == "tts" else None
        if self.speech_mode == "tts" and self._synthesizer is None:
            raise ValueError("speech_mode=tts 需要配置 speech.tts=http_tts 及 tts_options")
        self._record_config = dict(config.get("record") or {})

        self._lock = threading.Lock()
        self._counter = 0
        self._presentations: Dict[str, Dict[str, Any]] = {}
        self._threads: List[threading.Thread] = []
        self._closed = False

        self._turn_seq = 0
        self._active_turn: Optional[Dict[str, Any]] = None
        self.last_transcription: Optional[Dict[str, Any]] = None

    # -- 展示 ---------------------------------------------------------
    def present(self, reply: Dict[str, Any], now_ms: int) -> str:
        if self._closed:
            raise RuntimeError("SERVICE_CLOSED")
        if not isinstance(reply, dict):
            raise ValueError("reply 必须是 ReplyRequest 字典")
        text = reply.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("reply.text 必须是非空字符串")
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise ValueError("now_ms 必须是毫秒时间戳（非负整数）")
        with self._lock:
            self._counter += 1
            presentation_id = f"pres_{self._counter}"
            record = {
                "presentation_id": presentation_id,
                "text": text.strip(),
                "mode": "text",
                "state": "playing",
                "started_at_ms": now_ms,
                "scheduled_finish_ms": now_ms + self.text_display_ms,
                "finished_at_ms": None,
                "error_code": None,
                "audio_ready": False,
            }
            self._presentations[presentation_id] = record
        if self.speech_mode == "tts":
            thread = threading.Thread(
                target=self._synthesize_worker,
                args=(presentation_id, text.strip()),
                daemon=True,
            )
            with self._lock:
                self._threads.append(thread)
            thread.start()
        return presentation_id

    def _synthesize_worker(self, presentation_id: str, text: str) -> None:
        filename = f"{presentation_id}.audio"
        dest = os.path.join(self.runtime_dir, filename)
        os.makedirs(self.runtime_dir, exist_ok=True)
        try:
            result = self._synthesizer.synthesize(text, dest)
        except TtsError as exc:
            code = str(exc).split(":", 1)[0].strip()
            with self._lock:
                record = self._presentations.get(presentation_id)
                if record is not None:
                    record["mode"] = "text"
                    record["error_code"] = code or "TTS_FAILED_FALLBACK_TEXT"
                    record["audio_ready"] = False
            return
        except Exception:  # 供应商实现抛出的其他异常统一回退文本
            with self._lock:
                record = self._presentations.get(presentation_id)
                if record is not None:
                    record["mode"] = "text"
                    record["error_code"] = "TTS_FAILED_FALLBACK_TEXT"
                    record["audio_ready"] = False
            return
        with self._lock:
            record = self._presentations.get(presentation_id)
            if record is not None:
                record["mode"] = "tts"
                record["audio_ready"] = True
                record["audio_path"] = result["audio_path"]

    def poll_presentation(self, presentation_id: str, now_ms: int) -> Dict[str, Any]:
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise ValueError("now_ms 必须是毫秒时间戳（非负整数）")
        with self._lock:
            record = self._presentations.get(presentation_id)
            if record is None:
                raise KeyError(f"未知 presentation_id: {presentation_id}")
            # TTS 失败：保留文字展示入口，标注回退原因。
            if record["mode"] == "text" and record["error_code"] and record["finished_at_ms"] is None:
                record["state"] = "completed"
                record["finished_at_ms"] = now_ms
            elif record["state"] == "playing":
                if self.speech_mode == "text":
                    if now_ms >= record["scheduled_finish_ms"]:
                        record["state"] = "completed"
                        record["finished_at_ms"] = record["scheduled_finish_ms"]
                else:
                    # 音频就绪后仍需按文本时长给出保守的播报结束时间。
                    if record["audio_ready"] and now_ms >= record["scheduled_finish_ms"]:
                        record["state"] = "completed"
                        record["finished_at_ms"] = now_ms
            return {
                "presentation_id": record["presentation_id"],
                "state": record["state"],
                "finished_at_ms": record["finished_at_ms"],
                "mode": record["mode"],
                "error_code": record["error_code"],
            }

    # -- 录音 / 转写 ---------------------------------------------------
    def record_push_to_talk(self, output_path: Optional[str] = None) -> str:
        """按键录音。后端命令模板、时长和格式全部来自配置；未配置直接报错。"""
        backend = str(self._record_config.get("backend", "") or "")
        if backend != "command":
            raise RuntimeError(
                "RECORD_BACKEND_NOT_CONFIGURED: 按键录音需要配置 record.backend=command "
                "及 record.command（含 {duration_s}/{format}/{output} 占位符）"
            )
        template = str(self._record_config.get("command", "") or "")
        if not template:
            raise RuntimeError("RECORD_BACKEND_NOT_CONFIGURED: record.command 为空")
        duration_s = float(self._record_config.get("duration_s", 5))
        fmt = str(self._record_config.get("format", "wav"))
        if duration_s <= 0 or duration_s > float(self._record_config.get("max_duration_s", 30)):
            raise ValueError(f"record.duration_s 需在 0–{self._record_config.get('max_duration_s', 30)} 秒之间")
        if output_path is None:
            os.makedirs(self.runtime_dir, exist_ok=True)
            with self._lock:
                self._counter += 1
                seq = self._counter
            output_path = os.path.join(self.runtime_dir, f"record_{seq}.{fmt}")
        # Only substitute the three documented placeholders. Windows temporary
        # paths may contain literal {GUID} segments, which str.format treats as
        # additional fields. A single pass also preserves braces in values.
        values = {"duration_s": str(duration_s), "format": fmt, "output": output_path}
        command = re.sub(r"\{(duration_s|format|output)\}", lambda match: values[match[1]], template)
        try:
            completed = subprocess.run(
                command,
                shell=True,
                timeout=duration_s + float(self._record_config.get("grace_s", 10)),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"RECORD_TIMEOUT: 录音命令超过 {exc.timeout}s") from exc
        if completed.returncode != 0:
            raise RuntimeError(f"RECORD_COMMAND_FAILED: exit={completed.returncode}")
        if not os.path.isfile(output_path) or os.path.getsize(output_path) == 0:
            raise RuntimeError("RECORD_EMPTY_FILE: 录音后端没有产出音频文件")
        return output_path

    def begin_turn(self, session_id: str, turn_id: str, now_ms: int) -> int:
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id 必须是非空字符串")
        if not isinstance(turn_id, str) or not turn_id.strip():
            raise ValueError("turn_id 必须是非空字符串")
        with self._lock:
            self._turn_seq += 1
            self._active_turn = {
                "session_id": session_id.strip(),
                "turn_id": turn_id.strip(),
                "seq": self._turn_seq,
                "now_ms": now_ms,
            }
            return self._turn_seq

    def transcribe_detail(self, audio_path: str) -> Dict[str, Any]:
        """转写并返回 {text, mode, provider, note}。空转写一律报错，不产生需求。"""
        if self._closed:
            raise RuntimeError("SERVICE_CLOSED")
        detail = self._transcriber.transcribe(audio_path)
        detail = dict(detail)
        if not str(detail.get("text", "")).strip():
            raise RuntimeError("ASR_EMPTY_TRANSCRIPT: 转写为空，不产生需求")
        detail["finished_seq"] = self._turn_seq
        detail["finished_at_mono"] = time.monotonic()
        self.last_transcription = detail
        return detail

    def transcribe(self, audio_path: str) -> str:
        return self.transcribe_detail(audio_path)["text"]

    def transcribe_for_turn(
        self, audio_path: str, session_id: str, turn_id: str
    ) -> Dict[str, Any]:
        """带轮次门控的转写：迟到的旧轮结果 accepted=False。"""
        started_seq = self._turn_seq
        detail = self.transcribe_detail(audio_path)
        with self._lock:
            active = self._active_turn
        accepted = (
            active is not None
            and active["session_id"] == session_id
            and active["turn_id"] == turn_id
            and started_seq == self._turn_seq
        )
        return {
            "text": detail["text"],
            "mode": detail["mode"],
            "provider": detail.get("provider"),
            "accepted": accepted,
            "reason": None if accepted else "STALE_TURN_DISCARDED: 新一轮需求已开始，旧识别结果不覆盖",
        }

    # -- 状态 ---------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        return {
            "speech_mode": self.speech_mode,
            "asr": getattr(self._transcriber, "name", "unknown"),
            "tts": getattr(self._synthesizer, "name", None),
            "record_backend": str(self._record_config.get("backend", "") or "none"),
        }

    def close(self) -> None:
        self._closed = True
        close_transcriber = getattr(self._transcriber, "close", None)
        if close_transcriber:
            close_transcriber()
        deadline = time.monotonic() + 5.0
        for thread in list(self._threads):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            thread.join(timeout=remaining)
