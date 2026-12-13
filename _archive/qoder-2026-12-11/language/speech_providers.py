"""zhike.language.speech_providers —— 独立 ASR / TTS 供应商适配。

PhysBrain 本次不支持语音，语音链路固定为：
录音文件 → 独立 ASR → 文字解析；播报走独立 TTS。禁止把音频发给 PhysBrain。

* ``replay``：离线回放。从 examples/audio_cases.jsonl 读取"已有音频 + 人工标注
  转写"，结果标注 ``replay_simulated``，明确这是模拟转写，不是识别能力证明。
* ``http_asr``：最小 multipart 上传客户端。供应商地址、鉴权环境变量、请求超时、
  录音时长与格式全部来自配置；凭据缺失时抛明确错误，绝不暗中换服务。
* ``http_tts``：合成语音写文件；失败由 speech.py 回退为文本展示并标注 text 模式。
"""

from __future__ import annotations

import json
import mimetypes
import os
import uuid
import urllib.error
import urllib.request
from typing import Any, Dict, Optional


class AsrError(RuntimeError):
    """ASR 后端错误；message 首段即 error_code。"""


class TtsError(RuntimeError):
    """TTS 后端错误；message 首段即 error_code。"""


def _load_replay_cases(cases_path: str) -> Dict[str, Dict[str, Any]]:
    cases: Dict[str, Dict[str, Any]] = {}
    try:
        with open(cases_path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError as exc:
        raise AsrError(f"ASR_REPLAY_LOAD_FAILED: {cases_path}: {exc.strerror or exc}") from exc
    for line_no, line in enumerate(lines, 1):
        line = line.strip()
        if not line:
            continue
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AsrError(f"ASR_REPLAY_BAD_LINE: {cases_path}:{line_no}: {exc.msg}") from exc
        audio_file = case.get("audio_file")
        if not isinstance(audio_file, str) or not audio_file:
            raise AsrError(f"ASR_REPLAY_BAD_CASE: {cases_path}:{line_no} 缺 audio_file")
        cases[audio_file] = case
    return cases


class ReplayTranscriber:
    """离线回放转写。返回 text 与 mode=replay_simulated，绝不冒充真实识别。"""

    name = "replay"
    mode = "replay_simulated"

    def __init__(self, cases_path: str, audio_dir: Optional[str] = None):
        self.cases_path = cases_path
        self.audio_dir = audio_dir or os.path.dirname(os.path.abspath(cases_path))
        self._cases = _load_replay_cases(cases_path)

    def transcribe(self, audio_path: str) -> Dict[str, Any]:
        base = os.path.basename(str(audio_path))
        case = self._cases.get(base)
        if case is None:
            raise AsrError(f"ASR_REPLAY_UNKNOWN_AUDIO: {base} 不在标注集合中")
        expected = os.path.join(self.audio_dir, base)
        if os.path.isfile(audio_path) and os.path.abspath(audio_path) != os.path.abspath(expected):
            raise AsrError(f"ASR_REPLAY_PATH_MISMATCH: {audio_path}")
        transcript = case.get("transcript")
        if not isinstance(transcript, str):
            raise AsrError(f"ASR_REPLAY_BAD_CASE: {base} 的 transcript 非法")
        return {
            "text": transcript,
            "mode": self.mode,
            "provider": self.name,
            "note": str(case.get("note") or "模拟转写"),
        }


class HttpAsrTranscriber:
    """最小 multipart 上传 ASR 客户端；具体字段名由配置决定，厂商接口确认后核对。"""

    name = "http_asr"
    mode = "real"

    def __init__(self, config: Dict[str, Any]):
        config = dict(config or {})
        self.url = str(config.get("url", "") or "")
        self.api_key_env = str(config.get("api_key_env", "") or "")
        self.timeout_s = float(config.get("timeout_s", 15))
        self.text_field = str(config.get("text_field", "text"))
        self.audio_field = str(config.get("audio_field", "file"))
        self.allowed_formats = [str(f).lower().lstrip(".") for f in config.get("allowed_formats", ["wav"])]
        self.max_bytes = int(config.get("max_bytes", 8 * 1024 * 1024))
        self.max_duration_s = float(config.get("max_duration_s", 30))
        if self.timeout_s <= 0:
            raise ValueError("ASR timeout_s 必须为正数")

    def status(self) -> Dict[str, Any]:
        if not self.url:
            return {"available": False, "reason": "ASR_NOT_CONFIGURED: 缺少供应商地址"}
        if not self.api_key_env:
            return {"available": False, "reason": "ASR_NOT_CONFIGURED: 缺少 api_key_env"}
        if not os.environ.get(self.api_key_env):
            return {"available": False, "reason": f"ASR_CREDENTIAL_MISSING: 环境变量 {self.api_key_env} 未设置"}
        return {"available": True, "reason": None}

    def transcribe(self, audio_path: str) -> Dict[str, Any]:
        status = self.status()
        if not status["available"]:
            raise AsrError(status["reason"])
        path = str(audio_path)
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        if ext not in self.allowed_formats:
            raise AsrError(f"ASR_BAD_FORMAT: .{ext} 不在允许列表 {self.allowed_formats}")
        try:
            size = os.path.getsize(path)
        except OSError as exc:
            raise AsrError(f"ASR_READ_FAILED: {path}: {exc.strerror or exc}") from exc
        if size > self.max_bytes:
            raise AsrError(f"ASR_TOO_LARGE: {size} 字节超过上限 {self.max_bytes}")
        with open(path, "rb") as handle:
            audio_bytes = handle.read()
        content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        boundary = f"zhike-{uuid.uuid4().hex}"
        parts = [
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{self.audio_field}\"; "
            f"filename=\"{os.path.basename(path)}\"\r\nContent-Type: {content_type}\r\n\r\n".encode("utf-8"),
            audio_bytes,
            b"\r\n",
            f"--{boundary}--\r\n".encode("utf-8"),
        ]
        body = b"".join(parts)
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Authorization": f"Bearer {os.environ[self.api_key_env]}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AsrError(f"ASR_HTTP_{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AsrError(f"ASR_NETWORK: {exc.reason if hasattr(exc, 'reason') else exc}") from exc
        except json.JSONDecodeError as exc:
            raise AsrError(f"ASR_BAD_JSON: {exc.msg}") from exc
        text = payload.get(self.text_field) if isinstance(payload, dict) else None
        if not isinstance(text, str):
            raise AsrError(f"ASR_MISSING_FIELD: 响应缺少字段 {self.text_field}")
        if not text.strip():
            raise AsrError("ASR_EMPTY_TRANSCRIPT: 转写为空，不产生需求")
        return {"text": text.strip(), "mode": self.mode, "provider": self.name, "note": "真实 ASR 服务"}


class HttpTtsSynthesizer:
    """请求 TTS 服务并把音频写入目标文件。失败抛 TtsError，由上层回退文本。"""

    name = "http_tts"
    mode = "tts"

    def __init__(self, config: Dict[str, Any]):
        config = dict(config or {})
        self.url = str(config.get("url", "") or "")
        self.api_key_env = str(config.get("api_key_env", "") or "")
        self.timeout_s = float(config.get("timeout_s", 15))
        self.voice = str(config.get("voice", "") or "")
        if self.timeout_s <= 0:
            raise ValueError("TTS timeout_s 必须为正数")

    def status(self) -> Dict[str, Any]:
        if not self.url:
            return {"available": False, "reason": "TTS_NOT_CONFIGURED: 缺少供应商地址"}
        if not self.api_key_env:
            return {"available": False, "reason": "TTS_NOT_CONFIGURED: 缺少 api_key_env"}
        if not os.environ.get(self.api_key_env):
            return {"available": False, "reason": f"TTS_CREDENTIAL_MISSING: 环境变量 {self.api_key_env} 未设置"}
        return {"available": True, "reason": None}

    def synthesize(self, text: str, dest_path: str) -> Dict[str, Any]:
        status = self.status()
        if not status["available"]:
            raise TtsError(status["reason"])
        payload = json.dumps({"text": text, "voice": self.voice or None}).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {os.environ[self.api_key_env]}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                audio = response.read()
        except urllib.error.HTTPError as exc:
            raise TtsError(f"TTS_HTTP_{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise TtsError(f"TTS_NETWORK: {exc.reason if hasattr(exc, 'reason') else exc}") from exc
        if not audio:
            raise TtsError("TTS_EMPTY_AUDIO: 服务返回空音频")
        try:
            with open(dest_path, "wb") as handle:
                handle.write(audio)
        except OSError as exc:
            raise TtsError(f"TTS_WRITE_FAILED: {dest_path}: {exc.strerror or exc}") from exc
        return {"audio_path": dest_path, "bytes": len(audio), "provider": self.name}


def create_transcriber(config: Optional[Dict[str, Any]]) -> Any:
    config = dict(config or {})
    kind = str(config.get("asr", "replay")).lower()
    if kind == "replay":
        cases_path = config.get("audio_cases_path")
        if not cases_path:
            raise AsrError("ASR_NOT_CONFIGURED: replay 模式需要 audio_cases_path")
        return ReplayTranscriber(cases_path, config.get("audio_dir"))
    if kind == "http_asr":
        return HttpAsrTranscriber(config.get("asr_options") or {})
    if kind == "funasr":
        from .asr import FunAsrTranscriber
        return FunAsrTranscriber(config.get("asr_options") or {})
    raise ValueError(f"未知 ASR 类型: {kind}。支持 replay/http_asr/funasr。")


def create_synthesizer(config: Optional[Dict[str, Any]]) -> Optional[HttpTtsSynthesizer]:
    config = dict(config or {})
    kind = str(config.get("tts", "none")).lower()
    if kind in ("", "none", "off"):
        return None
    if kind == "http_tts":
        return HttpTtsSynthesizer(config.get("tts_options") or {})
    raise ValueError(f"未知 TTS 类型: {kind}。支持 none/http_tts。")
