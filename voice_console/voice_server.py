#!/usr/bin/env python3
"""Local full voice pipeline for the ATLAS control console.

ALSA microphone -> 30 ms VAD segmentation -> local Paraformer ASR ->
visual_language_agent understanding -> read-only JSON for the controller page.

The display and robot execution are deliberately not touched. No audio or
transcript leaves this machine.
"""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
import wave
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    from .camera_bridge import CameraBridge, CameraError, normalize_camera, public_frame
    from .audio_capture import open_capture
except ImportError:  # 直接运行 voice_server.py 时按同目录模块导入
    from camera_bridge import CameraBridge, CameraError, normalize_camera, public_frame
    from audio_capture import open_capture

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime" / "voice"
RECORDINGS = RUNTIME / "recordings"

HOST = os.environ.get("ATLAS_VOICE_HOST", "127.0.0.1")
PORT = int(os.environ.get("ATLAS_VOICE_PORT", "8791"))
AUDIO_DEVICE = os.environ.get("ATLAS_AUDIO_DEVICE", "default")
MODEL_LANGUAGE = os.environ.get("ATLAS_VOICE_LANGUAGE", "zh")
SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2
SILENCE_MS = int(os.environ.get("ATLAS_VAD_SILENCE_MS", "2000"))
MAX_UTTERANCE_MS = 60000
MAX_PENDING = 3
MAX_HISTORY = 8
MAX_EVENTS = 500
MAX_BODY = 16 * 1024
VISION_TIMEOUT_MS = 10000
CAMERA_ENABLED = os.environ.get("ATLAS_CAMERA_ENABLED", "1") != "0"
try:
    CAMERA_REFRESH_S = float(os.environ.get("ATLAS_CAMERA_REFRESH_S", "3"))
except ValueError:
    CAMERA_REFRESH_S = 3.0
if 0 < CAMERA_REFRESH_S < 1:
    CAMERA_REFRESH_S = 1.0
CAMERA_REFRESH_S = min(max(CAMERA_REFRESH_S, 0.0), 30.0)
CAMERA_AUTO_BACKOFF_S = 6.0
CAMERA_WRIST_RETRY_S = 30.0

STATIC_FILES = {
    "/task_panel.js": ("task_panel.js", "text/javascript; charset=utf-8"),
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

VOICE_STATE_LABELS = {
    "ready": "理解完成",
    "waiting_vision": "等待视觉",
    "clarifying": "需要澄清",
    "cancelled": "已取消",
    "ignored": "未检测到任务",
    "failed": "理解失败",
}

ROUTE_LABELS = {
    "language_only": "仅语音",
    "visual": "语音＋视觉",
}

LEVEL_FOR_STATE = {
    "ready": "success",
    "waiting_vision": "warn",
    "clarifying": "warn",
    "cancelled": "warn",
    "ignored": "warn",
    "failed": "error",
}


def find_language_root() -> Path | None:
    env = os.environ.get("ATLAS_LANGUAGE_ROOT")
    if env:
        candidate = Path(env).expanduser().resolve()
        if (candidate / "zhike" / "language" / "asr.py").is_file():
            return candidate

    repo_root = Path(__file__).resolve().parent.parent
    candidates = [repo_root]
    qoder = Path.home() / "Documents" / "Qoder"
    if qoder.is_dir():
        candidates.extend(qoder.glob("*/robo-code-res"))
        candidates.extend(qoder.glob("*/robo-code-res-ctl"))
        candidates.extend(qoder.glob("*/*/robo-code-res"))
        candidates.extend(qoder.glob("*/*/robo-code-res-ctl"))
    for candidate in candidates:
        if ((candidate / "zhike" / "language" / "asr.py").is_file()
                and (candidate / "visual_language_agent" / "agent.py").is_file()):
            return candidate.resolve()
    return None


LANGUAGE_ROOT = find_language_root()
if LANGUAGE_ROOT is not None and str(LANGUAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(LANGUAGE_ROOT))


class VoiceError(RuntimeError):
    def __init__(self, message: str, status: int = HTTPStatus.CONFLICT):
        super().__init__(message)
        self.status = status


def wall_ms() -> int:
    return int(time.time() * 1000)


def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def first_line(text: str, limit: int = 140) -> str:
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    return line if len(line) <= limit else line[:limit] + "…"


class VoiceEngine:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._model_lock = threading.Lock()
        self.events: deque[dict] = deque(maxlen=MAX_EVENTS)
        self._seq = 0
        self._turn_seq = 0
        self._input_revision = 0
        self._closed = False
        self.boot_id = uuid.uuid4().hex
        self._history: list[dict] = []
        self.latest: dict | None = None
        self.status = "idle"
        self.stage = "idle"
        self.listening = False
        self.capture_state = "idle"
        self.peak = 0.0
        self._pending = 0
        self._session_id: str | None = None
        self._started_at_ms: int | None = None
        self._last_error: str | None = None
        self._device_name = f"系统默认输入 · {AUDIO_DEVICE}"
        self._stop_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._capture_proc: subprocess.Popen | None = None
        self._stderr_tail: deque[str] = deque(maxlen=12)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-asr")
        self._camera_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-camera")
        self._speech_frames: deque[dict] = deque(maxlen=24)
        self._camera_error_logged: str | None = None
        self._vision_lock = threading.RLock()
        self._vision_agent = None
        self._vision_pending: dict | None = None
        self._vision_stop = threading.Event()
        self._vision_watch_thread: threading.Thread | None = None
        self.camera = None
        self.camera_error: str | None = None
        self._camera_auto_stop = threading.Event()
        self._camera_auto_thread: threading.Thread | None = None
        self._camera_auto_failed = False
        self._wrist_error_logged: dict[str, str] = {}
        self._wrist_retry_at: dict[str, float] = {}
        if CAMERA_ENABLED:
            try:
                self.camera = CameraBridge()
            except Exception as exc:  # camera config must not break voice
                self.camera_error = f"{type(exc).__name__}: {exc}"
        else:
            self.camera_error = "相机接口已通过 ATLAS_CAMERA_ENABLED=0 关闭"

        self.model_state = "unavailable"
        self.model_error: str | None = None
        self.engine_name = "unavailable"
        self.engine_note: str | None = None
        self.transcriber = None
        self._transcriber_cls = None
        self._agent_cls = None
        self._formatter = None

        self._prepare_engine()
        self.task_runtime = None
        self.task_error = None
        if os.environ.get("ATLAS_TASK_CONFIG"):
            try:
                from voice_console.task_runtime import TaskRuntime
                self.task_runtime = TaskRuntime.from_environment(self)
            except Exception as exc:
                self.task_error = f"{type(exc).__name__}: {exc}"
        self._record_event(
            "system",
            f"语音服务已启动 · 引擎 {self.engine_name} · 音频 {self._device_name}",
            "success" if self.engine_name == "visual_language_agent" else "warn",
        )
        if self.camera is not None:
            self._record_event(
                "camera",
                f"相机接口已配置 · prime-lite get_camera_image · {self.camera.url}",
                "info",
            )
        elif self.camera_error:
            self._record_event("camera", f"相机接口不可用 · {self.camera_error}", "warn")
        if self._ready_for_voice():
            self._prewarm_async()

    # ------------------------------------------------------------- state

    def _ready_for_voice(self) -> bool:
        return self._transcriber_cls is not None and self._agent_cls is not None

    def _prepare_engine(self) -> None:
        if LANGUAGE_ROOT is None:
            self.engine_note = "未找到 zhike/language 与 visual_language_agent 源码目录"
            self._record_event("system", self.engine_note, "error")
            return
        try:
            from zhike.language.asr import FunAsrTranscriber
            from visual_language_agent.agent import UnderstandingAgent
            from visual_language_agent.presentation import format_understanding

            UnderstandingAgent()
            self._transcriber_cls = FunAsrTranscriber
            self._agent_cls = UnderstandingAgent
            self._formatter = format_understanding
            self.engine_name = "visual_language_agent"
            self.model_state = "cold"
        except Exception as exc:  # dependency or source problem is a hard failure
            self.engine_note = f"{type(exc).__name__}: {exc}"
            self.model_state = "unavailable"
            self._record_event("system", f"理解引擎加载失败 · {self.engine_note}", "error")

    def _record_event(self, event_type: str, message: str, level: str = "info") -> None:
        with self.lock:
            self._seq += 1
            self.events.append({
                "seq": self._seq,
                "at": wall_ms(),
                "type": event_type,
                "level": level,
                "message": str(message)[:500],
            })

    def _set_status(self, status: str, stage: str | None = None) -> None:
        with self.lock:
            self.status = status
            if stage is not None:
                self.stage = stage

    def _prewarm_async(self) -> None:
        threading.Thread(target=self._prewarm_worker, name="voice-model-warmup", daemon=True).start()

    def _prewarm_worker(self) -> None:
        try:
            self._ensure_model()
        except Exception:
            pass

    def _ensure_model(self) -> None:
        if not self._ready_for_voice():
            raise VoiceError("语音引擎不可用：" + (self.engine_note or "依赖或源码缺失"), 503)

        with self._model_lock:
            if self.model_state == "ready" and self.transcriber is not None:
                return
            with self.lock:
                self.model_state = "loading"
                self.model_error = None
            self._record_event("model_loading", "Paraformer ONNX 模型加载中…", "info")
            started = time.monotonic()
            try:
                if self.transcriber is None:
                    self.transcriber = self._transcriber_cls()
                self.transcriber.warmup()
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                with self.lock:
                    self.model_state = "error"
                    self.model_error = error
                self._record_event("error", f"ASR 模型加载失败 · {error}", "error")
                raise VoiceError("ASR 模型加载失败：" + error, 503) from exc
            with self.lock:
                self.model_state = "ready"
                self.model_error = None
            self._record_event(
                "model_ready",
                f"ASR 模型就绪 · 加载 {time.monotonic() - started:.2f}s",
                "success",
            )

    def _new_session(self) -> str:
        return "voice-" + time.strftime("%H%M%S") + "-" + uuid.uuid4().hex[:6]

    def _next_turn(self) -> tuple[str, int]:
        with self.lock:
            if self._closed:
                raise VoiceError("语音服务已关闭", 503)
            self._turn_seq += 1
            self._input_revision += 1
            return f"turn-{self._turn_seq:04d}-{uuid.uuid4().hex[:6]}", self._input_revision

    # ------------------------------------------------------------- control

    def start(self) -> dict:
        with self._vision_lock:
            return self._start()

    def _start(self) -> dict:
        with self.lock:
            active = self.status in ("starting", "listening", "stopping")
        if active:
            return self.snapshot(include_events=False)
        with self.lock:
            if self._closed:
                raise VoiceError("语音服务已关闭", 503)
            if not self._ready_for_voice():
                raise VoiceError("语音引擎不可用：" + (self.engine_note or "未准备好"), 503)
            self._stop_event = threading.Event()
            self.status = "starting"
            self.stage = "loading_model" if self.model_state != "ready" else "starting_mic"
            self._last_error = None
            self._session_id = self._new_session()
            self._input_revision += 1
            self._turn_seq = 0
            self._started_at_ms = None
            self.peak = 0.0
            self.capture_state = "starting"
        self._record_event("starting", "正在准备真实麦克风监听…", "info")
        thread = threading.Thread(
            target=self._run_listening,
            args=(self._stop_event, self._session_id or "voice-session"),
            name="voice-capture",
            daemon=True,
        )
        with self.lock:
            self._capture_thread = thread
        thread.start()
        return self.snapshot(include_events=False)

    def stop(self) -> dict:
        with self.lock:
            active = self.status in ("starting", "listening", "stopping")
            proc = self._capture_proc if active else None
            if active:
                self.status = "stopping"
                self.stage = "stopping"
                self._stop_event.set()
        if proc is not None and proc.poll() is None:
            proc.terminate()  # unblock a stalled PCM read as well as normal capture
        self._record_event("stopping", "正在停止语音监听…", "info")
        return self.snapshot(include_events=False)

    def inject(self, text: str) -> dict:
        if not self._ready_for_voice():
            raise VoiceError("语音理解引擎不可用：" + (self.engine_note or "未准备好"), 503)
        text = str(text or "").strip()
        if not text:
            raise VoiceError("注入文本不能为空", 400)
        if len(text) > 200:
            raise VoiceError("注入文本不能超过 200 字", 400)

        session_id = self._session_id or ("manual-" + time.strftime("%H%M%S"))
        turn_id, revision = self._next_turn()
        transcript = {
            "text": text,
            "asr_status": "final",
            "provider": "manual-text",
            "mode": "text",
            "source": "manual",
            "mock": False,
            "inference_s": None,
            "duration_s": None,
            "session_id": session_id,
            "turn_id": turn_id,
            "_input_revision": revision,
            "speech_started_at_ms": wall_ms(),
        }
        self._set_status(self.status, "understanding")
        self._record_event("transcript", f"文本注入 · 「{text}」", "info")
        self._apply_understanding(transcript, source_label="文本注入")
        with self.lock:
            if not self.listening:
                self.stage = "asr" if self._pending else "idle"
        return self.snapshot(include_events=False)

    def clear_history(self) -> dict:
        with self.lock:
            self._history.clear()
        self._record_event("history", "语音识别历史已清空", "info")
        return self.snapshot(include_events=False)

    # ------------------------------------------------------------- capture

    def _run_listening(self, stop_event: threading.Event, session_id: str) -> None:
        proc = None
        try:
            self._ensure_model()
            if stop_event.is_set():
                return
            import numpy as np
            import webrtcvad
            from zhike.language.input_filter import AdaptiveNoiseGate
            from zhike.language.voice_activity import SpeechSegmenter

            try:
                proc = open_capture(device=AUDIO_DEVICE, sample_rate=SAMPLE_RATE,
                                    frame_samples=FRAME_SAMPLES)
            except FileNotFoundError as exc:
                raise VoiceError("找不到 arecord，请安装 alsa-utils", 503) from exc

            with self.lock:
                self._capture_proc = proc
            threading.Thread(
                target=self._drain_stderr,
                args=(proc,),
                name="voice-arecord-stderr",
                daemon=True,
            ).start()

            vad = webrtcvad.Vad(2)
            segmenter = SpeechSegmenter(silence_ms=SILENCE_MS, max_duration_ms=MAX_UTTERANCE_MS)
            noise = AdaptiveNoiseGate()
            anchor_ms: int | None = None
            frame_index = 0
            recent_peak = 0.0
            was_active = False
            first_frame = True

            def read_exact(stream, size: int) -> bytes:
                chunks = []
                remaining = size
                while remaining > 0:
                    chunk = stream.read(remaining)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                return b"".join(chunks)

            while not stop_event.is_set():
                try:
                    block = read_exact(proc.stdout, FRAME_BYTES) if proc.stdout else b""
                except Exception:
                    if stop_event.is_set():
                        break
                    raise
                if len(block) < FRAME_BYTES:
                    if stop_event.is_set():
                        break
                    detail = " ".join(self._stderr_tail).strip()
                    raise VoiceError(
                        "麦克风采集已停止" + (f" · {detail}" if detail else " · 请检查输入设备"),
                        503,
                    )
                if first_frame:
                    first_frame = False
                    with self.lock:
                        self.status = "listening"
                        self.stage = "waiting_speech"
                        self.listening = True
                        self.capture_state = "waiting"
                        self._started_at_ms = wall_ms()
                        self._session_id = session_id
                    self._record_event(
                        "listening",
                        f"真实麦克风监听已开启 · 16 kHz · 静音 {SILENCE_MS / 1000:g}s 自动分段",
                        "success",
                    )
                if anchor_ms is None:
                    anchor_ms = monotonic_ms() - FRAME_MS

                samples = np.frombuffer(block, dtype="<i2").astype(np.float32) / 32768.0
                frame_index += 1
                recent_peak = max(recent_peak, float(np.max(np.abs(samples))))
                if frame_index % 4 == 0:
                    with self.lock:
                        self.peak = clamp(recent_peak, 0.0, 1.0)
                    recent_peak = 0.0

                try:
                    voiced = vad.is_speech(block, SAMPLE_RATE)
                except Exception:
                    voiced = False
                rms = float(np.sqrt(np.mean(samples * samples)))
                energy = 20 * math.log10(max(rms, 1e-12))
                use_voice = noise.accept(voiced, energy, segmenter.active)

                segment = segmenter.feed(samples, use_voice)
                active = segmenter.active
                with self.lock:
                    self.capture_state = (
                        "speaking" if active and use_voice
                        else "ending" if active
                        else "waiting"
                    )
                if active and not was_active:
                    self._record_event("speech", "检测到人声 · 正在采集", "info")
                    self._schedule_speech_frame()
                was_active = active

                if segment is not None:
                    self._submit_segment(segment, session_id, anchor_ms, source="microphone")

            if segmenter.active:
                final = segmenter.flush("user_stop")
                if final is not None:
                    self._submit_segment(final, session_id, anchor_ms, source="microphone")
        except Exception as exc:
            reason = str(exc)
            with self.lock:
                self.listening = False
                self.status = "error"
                self.stage = "error"
                self.capture_state = "error"
                self._last_error = reason
            self._record_event("error", f"语音监听异常 · {reason}", "error")
        finally:
            with self.lock:
                if self._capture_proc is proc:
                    self._capture_proc = None
                self.listening = False
                self.capture_state = "idle"
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
            with self.lock:
                self._capture_thread = None
                if self.status not in ("error",):
                    self.status = "idle"
                    self.stage = "finishing" if self._pending else "idle"

    def _finish_stop(self) -> None:
        with self.lock:
            self.listening = False
            self.status = "idle"
            self.stage = "finishing" if self._pending else "idle"
            self.capture_state = "idle"
            self.peak = 0.0
        self._record_event("listening_stopped", "语音监听已停止", "info")

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        if proc.stderr is None:
            return
        while True:
            line = proc.stderr.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").strip()
            if text:
                self._stderr_tail.append(text)

    def _submit_segment(self, segment: dict, session_id: str, anchor_ms: int, source: str) -> None:
        frames = segment.get("frames") or []
        if not frames:
            return
        stop_reason = segment.get("stop_reason", "silence_timeout")
        duration_s = len(frames) * FRAME_MS / 1000
        if stop_reason == "user_stop" and (
                segment.get("first_voice_index") is None or duration_s < 0.6):
            return
        with self.lock:
            if self._pending >= MAX_PENDING:
                self._record_event("queue", "识别队列已满 · 本段语音未提交", "warn")
                return
            self._pending += 1
            self._last_error = None
        try:
            take = self._save_take(segment, session_id, anchor_ms)
        except Exception as exc:
            with self.lock:
                self._pending = max(0, self._pending - 1)
            self._record_event("error", f"语音分段保存失败 · {exc}", "error")
            return

        preview = stop_reason != "silence_timeout"
        suffix = " · 手动停止预览" if preview else ""
        self._record_event(
            "segment",
            f"语音分段 · {duration_s:.1f}s · {stop_reason}{suffix}",
            "info",
        )
        self._executor.submit(self._process_take, take)

    def _save_take(self, segment: dict, session_id: str, anchor_ms: int) -> dict:
        import numpy as np

        frame_items = segment["frames"]
        samples = np.concatenate([frame[1] for frame in frame_items])
        start_index = frame_items[0][0]
        end_index = frame_items[-1][0] + 1
        first_voice = segment.get("first_voice_index")
        last_voice = segment.get("last_voice_index")
        turn_id, revision = self._next_turn()
        take_id = "take_" + uuid.uuid4().hex
        directory = RECORDINGS / take_id
        directory.mkdir(parents=True, exist_ok=False)
        audio_path = directory / "audio.wav"
        original_path = directory / "original.wav"
        pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2")
        for path in (original_path, audio_path):
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(SAMPLE_RATE)
                handle.writeframes(pcm.tobytes())
            os.chmod(path, 0o600)

        metadata = {
            "source": "microphone",
            "recording_mode": "automatic_vad",
            "session_id": session_id,
            "turn_id": turn_id,
            "capture_started_at_ms": anchor_ms + start_index * FRAME_MS,
            "capture_ended_at_ms": anchor_ms + end_index * FRAME_MS,
            "speech_started_at_ms": (
                anchor_ms + first_voice * FRAME_MS if first_voice is not None else None
            ),
            "last_voice_ended_at_ms": (
                anchor_ms + (last_voice + 1) * FRAME_MS if last_voice is not None else None
            ),
            "stop_reason": segment.get("stop_reason", "silence_timeout"),
            "completed_by_silence": segment.get("stop_reason") == "silence_timeout",
            "device": AUDIO_DEVICE,
            "device_name": self._device_name,
            "sample_rate": SAMPLE_RATE,
            "channels": 1,
            "duration_s": len(samples) / SAMPLE_RATE,
            "overflow_count": 0,
            "clock_domain": "host_monotonic_ms",
            "vad": {
                "engine": "webrtcvad",
                "mode": 2,
                "frame_ms": FRAME_MS,
                "end_silence_ms": SILENCE_MS,
                "pre_roll_ms": 600,
                "max_segment_ms": MAX_UTTERANCE_MS,
            },
        }
        (directory / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.chmod(directory / "metadata.json", 0o600)
        self._prune_recordings()
        return {
            "take_id": take_id,
            "_input_revision": revision,
            "audio_path": str(audio_path),
            "metadata_path": str(directory / "metadata.json"),
            "metadata": metadata,
            "source": "microphone",
            "preview": segment.get("stop_reason") != "silence_timeout",
        }

    def _prune_recordings(self, keep: int = 80) -> None:
        try:
            directories = sorted(
                (path for path in RECORDINGS.iterdir() if path.is_dir()),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for old in directories[keep:]:
                resolved = old.resolve()
                if RECORDINGS.resolve() in resolved.parents:
                    shutil.rmtree(resolved, ignore_errors=True)
        except OSError:
            pass

    # ------------------------------------------------------------- camera / vision

    def _record_camera_error(self, message: str) -> None:
        if message == self._camera_error_logged:
            return
        self._camera_error_logged = message
        self._record_event("camera", f"相机取图失败 · {message}", "warn")

    def _schedule_speech_frame(self) -> None:
        if self.camera is None:
            return
        self._camera_executor.submit(self._capture_speech_frame)

    def _capture_speech_frame(self) -> None:
        try:
            frames = self.camera.capture("head", trigger="speech")
        except CameraError as exc:
            self._record_camera_error(str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            self._record_camera_error(f"{type(exc).__name__}: {exc}")
            return
        frame = frames[0]
        self._camera_error_logged = None
        with self.lock:
            self._speech_frames.append({
                "frame_id": frame["frame_id"],
                "captured_at_ms": frame["captured_at_ms"],
            })
        self._record_event(
            "camera",
            f"语音开始抓帧 · {frame['camera_id']} · {frame['width']}×{frame['height']} · "
            f"age {frame['age_s']:.2f}s · {frame['frame_id']}",
            "success",
        )

    def _cached_turn_frame(self, transcript: dict) -> dict | None:
        """Only reuse a microphone frame captured around speech start; no new I/O."""
        if self.camera is None or transcript.get("source") != "microphone":
            return None
        at_ms = transcript.get("speech_started_at_ms")
        if type(at_ms) is not int:
            return None
        return self.camera.frame_near(at_ms, "head", window_ms=2500)

    def _public_pending_frame(self, frame: dict | None) -> dict | None:
        if frame is None:
            return None
        data = public_frame(frame)
        data["url"] = "/api/camera/frame?frame_id=" + frame["frame_id"]
        return data

    def _clear_vision(self) -> None:
        with self._vision_lock:
            self._vision_stop.set()
            pending = self._vision_pending
            if pending and pending.get("frame") and self.camera is not None:
                self.camera.pin(pending["frame"]["frame_id"], False)
            self._vision_agent = None
            self._vision_pending = None
            self._vision_watch_thread = None

    def _begin_vision(self, agent, transcript: dict, understanding: dict,
                      frame: dict | None) -> None:
        anchor = understanding.get("frame")
        cached = None
        if isinstance(anchor, dict):
            cached = self.camera.get(anchor.get("frame_id")) if self.camera else None
        chosen = cached or frame
        pending = {
            "request_id": understanding.get("request_id"),
            "session_id": transcript["session_id"],
            "turn_id": transcript["turn_id"],
            "order_version": understanding.get("order_version", 0),
            "state": "waiting",
            "created_at_ms": wall_ms(),
            "expires_at_ms": wall_ms() + VISION_TIMEOUT_MS,
            "capture_state": "ready" if chosen else ("unavailable" if self.camera is None else "pending"),
            "capture_error": self.camera_error if self.camera is None else None,
            "frame": self._public_pending_frame(chosen),
            "contract": (
                "POST /api/voice/vision {\"request_id\": \"<pending request>\", "
                "\"frame_id\": \"<pending frame>\", "
                "\"result\": {\"status\": \"unique|ambiguous|unknown|error\", "
                "\"tip_reliable\": true, \"tip_px\": [x, y], \"target_name\": \"可乐\"}}"
            ),
        }
        pending["_input_revision"] = transcript.get("_input_revision")
        with self._vision_lock:
            self._vision_stop.set()
            if self._vision_pending and self._vision_pending.get("frame") and self.camera:
                self.camera.pin(self._vision_pending["frame"]["frame_id"], False)
            self._vision_agent = agent
            self._vision_pending = pending
            if chosen is not None:
                self.camera.pin(chosen["frame_id"], True)
            self._vision_stop = threading.Event()
            stop_event = self._vision_stop
        with self.lock:
            if self.latest is not None and self.latest["transcript"]["turn_id"] == transcript["turn_id"]:
                self.latest["vision"] = copy.deepcopy(pending)
        if chosen is not None:
            self._record_event(
                "vision",
                f"视觉等待 · 已绑定语音同轮帧 {chosen['frame_id']} · 10s 内提交同帧结果",
                "info",
            )
        else:
            self._prepare_pending_frame(agent, pending)
        watcher = threading.Thread(
            target=self._vision_watch, args=(agent, stop_event),
            name="voice-vision-timeout", daemon=True)
        with self._vision_lock:
            self._vision_watch_thread = watcher
        watcher.start()

    def _prepare_pending_frame(self, agent, pending: dict) -> None:
        if self.camera is None:
            pending["capture_state"] = "unavailable"
            pending["capture_error"] = self.camera_error
            with self.lock:
                if self.latest is not None and self.latest["transcript"]["turn_id"] == pending["turn_id"]:
                    self.latest["vision"] = copy.deepcopy(pending)
            return
        pending["capture_state"] = "pending"

        def worker():
            try:
                frames = self.camera.capture("head", trigger="vision")
            except CameraError as exc:
                with self._vision_lock:
                    if self._vision_agent is not agent or self._vision_pending is not pending:
                        return
                    pending["capture_state"] = "error"
                    pending["capture_error"] = str(exc)
                    with self.lock:
                        if self.latest is not None and self.latest["transcript"]["turn_id"] == pending["turn_id"]:
                            self.latest["vision"] = copy.deepcopy(pending)
                self._record_camera_error(str(exc))
                return
            frame = frames[0]
            self._camera_error_logged = None
            with self._vision_lock:
                if self._vision_agent is not agent or self._vision_pending is not pending:
                    return
                self.camera.pin(frame["frame_id"], True)
                pending["capture_state"] = "ready"
                pending.pop("capture_error", None)
                pending["frame"] = self._public_pending_frame(frame)
                with self.lock:
                    if self.latest is not None and self.latest["transcript"]["turn_id"] == pending["turn_id"]:
                        self.latest["vision"] = copy.deepcopy(pending)
            self._record_event(
                "vision",
                f"等待视觉 · 已补抓帧 {frame['frame_id']} · {frame['width']}×{frame['height']}",
                "success",
            )
            if self.task_runtime is not None:
                self.task_runtime.schedule_prepare()

        self._camera_executor.submit(worker)

    def _vision_watch(self, agent, stop_event: threading.Event) -> None:
        while not stop_event.wait(0.4):
            with self._vision_lock:
                if self._vision_agent is not agent or stop_event.is_set():
                    return
                snapshot = agent.tick()
                if snapshot.get("state") != "waiting_vision":
                    self._commit_vision(snapshot)
                    return

    def _commit_vision(self, snapshot: dict) -> None:
        """Record the vision outcome; caller holds ``_vision_lock``."""
        state = snapshot.get("state", "failed")
        label = VOICE_STATE_LABELS.get(state, state)
        try:
            summary = self._formatter(snapshot)
        except Exception:
            summary = f"理解状态：{state}"
        tasks = snapshot.get("tasks") or []
        bits = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            name = task.get("display_name") or task.get("item_id") or "未命名物品"
            quantity = task.get("quantity")
            bits.append(f"移除 {name}" if task.get("operation") == "remove_item"
                        else f"{name} ×{quantity}" if quantity is not None else str(name))
        task_summary = " · ".join(bits)
        turn_id = snapshot.get("turn_id")
        pending = self._vision_pending
        with self.lock:
            if self._closed or (pending and pending.get("_input_revision") != self._input_revision):
                self._clear_vision()
                return
        with self.lock:
            if self.latest is not None and self.latest["transcript"]["turn_id"] == turn_id:
                self.latest["understanding"] = copy.deepcopy(snapshot)
                self.latest["summary"] = summary
                self.latest["state_label"] = label
                self.latest["task_summary"] = task_summary
                self.latest["vision"] = {
                    "state": state,
                    "request_id": snapshot.get("request_id"),
                    "turn_id": turn_id,
                    "frame": copy.deepcopy(snapshot.get("frame")),
                    "error": snapshot.get("error"),
                }
            for item in self._history:
                if item.get("turn_id") == turn_id:
                    item["state"] = state
                    item["state_label"] = label
                    item["summary"] = first_line(summary)
                    break
        error = snapshot.get("error")
        message = f"视觉结果 · {label}"
        if error:
            message += f" · {error}"
        if task_summary:
            message += f" · {task_summary}"
        level = LEVEL_FOR_STATE.get(state, "info")
        self._record_event("vision", message, level)
        if pending and pending.get("frame") and self.camera:
            self.camera.pin(pending["frame"]["frame_id"], False)
        self._vision_stop.set()
        self._vision_agent = None
        self._vision_pending = None
        self._vision_watch_thread = None

    def provide_vision(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise VoiceError("请求体必须是对象", 400)
        observation = payload.get("observation")
        result = payload.get("result")
        if result is None and isinstance(observation, dict):
            result = observation.get("result")
        if not isinstance(result, dict):
            raise VoiceError("result 必须是视觉结果对象", 400)
        frame_id = payload.get("frame_id")
        if frame_id is None and isinstance(observation, dict):
            frame_id = observation.get("frame_id")
        with self._vision_lock:
            agent = self._vision_agent
            pending = self._vision_pending
            if agent is None or pending is None:
                raise VoiceError("当前没有等待视觉的轮次", 409)
            request_id = payload.get("request_id") or (
                observation.get("request_id") if isinstance(observation, dict) else None)
            if not isinstance(request_id, str) or not request_id:
                raise VoiceError("request_id 必须显式携带，不能自动关联当前轮次", 400)
            if request_id != pending["request_id"]:
                raise VoiceError("视觉结果属于已过期的轮次", 409)
            for key in ("session_id", "turn_id", "order_version"):
                if key in payload and payload[key] != pending[key]:
                    raise VoiceError("视觉结果上下文不匹配：" + key, 409)
                if isinstance(observation, dict) and key in observation and observation[key] != pending[key]:
                    raise VoiceError("视觉结果上下文不匹配：" + key, 409)
            if not isinstance(frame_id, str) or not frame_id:
                raise VoiceError("frame_id 必须是已分析帧的标识", 400)
            with self.lock:
                if self._closed or pending.get("_input_revision") != self._input_revision:
                    raise VoiceError("视觉轮次已被新输入取代", 409)
            frame = None
            if self.camera is not None:
                frame = self.camera.get(frame_id)
                if frame is None:
                    raise VoiceError("frame_id 不在本机帧缓存中", 409)
            if frame is None:
                raise VoiceError("没有可用相机帧，无法验证视觉结果", 409)
            if pending.get("frame") and frame["frame_id"] != pending["frame"]["frame_id"]:
                raise VoiceError("视觉结果必须使用等待中的同一帧", 409)
            agent_snapshot = agent.snapshot()
            if agent_snapshot.get("state") != "waiting_vision":
                raise VoiceError("该轮次已不在等待视觉", 409)
            wrapped = {
                "request_id": pending["request_id"],
                "session_id": pending["session_id"],
                "turn_id": pending["turn_id"],
                "order_version": pending["order_version"],
                "frame_id": frame["frame_id"],
                "image_sha256": frame["image_sha256"],
                "result": copy.deepcopy(result),
            }
            frame_anchor = {key: frame[key] for key in
                            ("frame_id", "camera_id", "image_sha256", "width", "height")}
            try:
                after = agent.provide_vision(
                    wrapped, frame=frame_anchor, image_bytes=frame["_image"])
            except (ValueError, KeyError, TypeError) as exc:
                self._commit_vision(agent.snapshot())
                raise VoiceError(f"视觉结果被拒绝：{exc}", 422) from exc
            if after.get("ignored_observation"):
                raise VoiceError("视觉结果已过期，当前轮次不再接受", 409)
            self._commit_vision(after)
        if after.get("state") == "failed":
            raise VoiceError("视觉结果导致理解失败：" + str(after.get("error")), 422)
        return self.snapshot(include_events=False)

    def _camera_public_snapshot(self) -> dict:
        if self.camera is not None:
            return self.camera.snapshot()
        return {
            "status": "disabled" if not CAMERA_ENABLED else "unavailable",
            "error": self.camera_error,
            "mcp_url": None,
            "cameras": [],
            "latest": {},
            "recent": [],
            "cache": None,
        }

    def camera_state(self) -> dict:
        camera = self._camera_public_snapshot()
        with self._vision_lock:
            vision = copy.deepcopy(self._vision_pending)
        return {
            "ok": True,
            "boot_id": self.boot_id,
            "server_time_ms": wall_ms(),
            "camera": camera,
            "vision": vision,
        }

    def capture_camera(self, camera: str = "head", trigger: str = "manual") -> dict:
        if self.camera is None:
            raise VoiceError("相机接口不可用：" + (self.camera_error or "未配置"), 503)
        automatic = trigger == "auto"
        try:
            if camera == "all":
                out = self.camera.capture_all(trigger=trigger)
                frames, errors = out["frames"], out["errors"]
            else:
                camera = normalize_camera(camera)
                frames = [public_frame(frame) for frame in
                          self.camera.capture(camera, trigger=trigger)]
                errors = []
        except CameraError as exc:
            if automatic:
                self._record_camera_error(str(exc))
            else:
                self._record_event("camera", f"手动取图失败 · {exc}", "warn")
            raise VoiceError(str(exc), exc.status) from exc
        recovered = self._camera_error_logged is not None
        self._camera_error_logged = None
        if automatic:
            if recovered:
                self._record_event("camera", "相机取图已恢复 · 自动刷新", "success")
        else:
            self._record_event(
                "camera",
                f"手动取图 · {', '.join(frame['frame_id'] for frame in frames)}"
                + (f" · {len(errors)} 路失败" if errors else ""),
                "success" if not errors else "warn",
            )
        return {
            "ok": True,
            "server_time_ms": wall_ms(),
            "camera": self.camera.snapshot(),
            "frames": frames,
            "errors": errors,
        }

    def frame_bytes(self, frame_id: str):
        if self.camera is None:
            raise VoiceError("相机接口不可用", 503)
        frame = self.camera.get(frame_id) if isinstance(frame_id, str) else None
        if frame is None:
            raise VoiceError("帧不存在或已从缓存淘汰", 404)
        return frame, frame["_image"]

    def start_camera_auto(self) -> None:
        if self.camera is None or CAMERA_REFRESH_S <= 0 or self._camera_auto_thread is not None:
            return
        self._camera_auto_thread = threading.Thread(
            target=self._camera_auto_loop, name="voice-camera-auto", daemon=True)
        self._camera_auto_thread.start()
        self._record_event(
            "camera",
            f"相机自动刷新 · 每 {CAMERA_REFRESH_S:g}s 取头/腕帧",
            "success",
        )

    def _camera_auto_loop(self) -> None:
        interval = CAMERA_REFRESH_S
        while not self._camera_auto_stop.is_set():
            started = time.monotonic()
            self._capture_wrist_frame("wrist_left")
            self._capture_wrist_frame("wrist_right")
            head_ok = self._capture_auto_frame("head")
            interval = CAMERA_REFRESH_S if head_ok else CAMERA_AUTO_BACKOFF_S
            elapsed = time.monotonic() - started
            self._camera_auto_stop.wait(max(1.0, interval - elapsed))

    def _capture_wrist_frame(self, camera: str) -> None:
        now = time.monotonic()
        if now < self._wrist_retry_at.get(camera, 0.0):
            return
        if self._capture_auto_frame(camera):
            self._wrist_retry_at.pop(camera, None)
        else:
            self._wrist_retry_at[camera] = time.monotonic() + CAMERA_WRIST_RETRY_S

    def _capture_auto_frame(self, camera: str) -> bool:
        try:
            self.camera.capture(camera, trigger="auto")
        except CameraError as exc:
            self._record_auto_camera_error(camera, str(exc))
            return False
        except Exception as exc:  # noqa: BLE001
            self._record_auto_camera_error(camera, f"{type(exc).__name__}: {exc}")
            return False
        if camera == "head":
            if self._camera_auto_failed:
                self._camera_auto_failed = False
                self._record_event("camera", "相机取图已恢复 · 自动刷新", "success")
        else:
            self._clear_wrist_error(camera)
        return True

    def _record_auto_camera_error(self, camera: str, message: str) -> None:
        if camera == "head":
            self._camera_auto_failed = True
            self._record_camera_error(message)
            return
        if camera in self._wrist_error_logged:
            return
        self._wrist_error_logged[camera] = message
        self._record_event("camera", f"腕相机取图失败 · {camera} · {message}", "warn")

    def _clear_wrist_error(self, camera: str) -> None:
        if self._wrist_error_logged.pop(camera, None) is not None:
            self._record_event("camera", f"腕相机已恢复 · {camera}", "success")

    def stop_camera_auto(self) -> None:
        self._camera_auto_stop.set()
        thread = self._camera_auto_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._camera_auto_thread = None

    # ------------------------------------------------------------- ASR + NLU

    def _process_take(self, take: dict) -> None:
        started = time.monotonic()
        transcript = None
        try:
            with self.lock:
                if self._closed or take.get("_input_revision") != self._input_revision:
                    return
                self.stage = "asr"
            self._record_event("asr", "Paraformer 正在识别本段语音…", "info")
            try:
                result = self.transcriber.transcribe(take["audio_path"], take["metadata"])
            except Exception as exc:
                message = str(exc)
                if message.startswith("ASR_EMPTY_TRANSCRIPT"):
                    self._record_event("asr_empty", "未识别到文字 · 可能无人声或声音过小", "warn")
                else:
                    with self.lock:
                        self._last_error = message
                    self._record_event("error", f"ASR 识别失败 · {message}", "error")
                return

            text = str(result.get("text") or "").strip()
            if not text:
                self._record_event("asr_empty", "未识别到文字 · 请再说一次", "warn")
                return

            transcript = {
                "text": text,
                "asr_status": "final",
                "provider": result.get("provider", "funasr"),
                "mode": result.get("mode", "real"),
                "source": take.get("source", "microphone"),
                "mock": False,
                "inference_s": result.get("inference_s"),
                "duration_s": result.get("duration_s"),
                "session_id": take["metadata"]["session_id"],
                "turn_id": take["metadata"]["turn_id"],
                "speech_started_at_ms": take["metadata"].get("speech_started_at_ms"),
                "take_id": take.get("take_id"),
                "preview": bool(take.get("preview")),
                "completed_by_silence": bool(take["metadata"].get("completed_by_silence")),
                "stop_reason": take["metadata"].get("stop_reason"),
                "overflow_count": take["metadata"].get("overflow_count", 0),
                "_input_revision": take.get("_input_revision"),
            }
            with self.lock:
                if self._closed or take.get("_input_revision") != self._input_revision:
                    return
                if self.listening:
                    self.stage = "understanding"
            self._record_event("transcript", f"识别原话 · 「{text}」", "success")
            with self.lock:
                self._last_error = None
            self._apply_understanding(transcript, source_label="麦克风")
            try:
                (Path(take["audio_path"]).parent / "transcript.json").write_text(
                    json.dumps(transcript, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except OSError:
                pass
        except Exception as exc:
            with self.lock:
                self._last_error = str(exc)
            self._record_event("error", f"语音处理异常 · {exc}", "error")
        finally:
            with self.lock:
                self._pending = max(0, self._pending - 1)
                if self._pending == 0:
                    if self.listening:
                        self.stage = "waiting_speech"
                    elif self.status in ("idle", "stopping"):
                        self.stage = "idle"

    def _apply_understanding(self, transcript: dict, source_label: str) -> None:
        # Same lock order as vision callbacks. Interpretation is local and short;
        # ASR runs outside these locks and must prove its turn is still current.
        with self._vision_lock, self.lock:
            if self._closed or transcript.get("_input_revision") != self._input_revision:
                return
            self._apply_current_understanding(transcript, source_label)
        if self.task_runtime is not None and self.latest and self.latest.get("understanding", {}).get("state") in ("ready", "waiting_vision"):
            self.task_runtime.schedule_prepare()

    def _apply_current_understanding(self, transcript: dict, source_label: str) -> None:
        text = transcript["text"]
        self._clear_vision()
        frame = self._cached_turn_frame(transcript)
        try:
            agent = self._agent_cls()
            if transcript.get("source") == "microphone" and (
                transcript.get("stop_reason") != "silence_timeout"
                or transcript.get("overflow_count", 0)
                or not transcript.get("completed_by_silence")
            ):
                understanding = {
                    "state": "clarifying", "tasks": [], "route": "language_only",
                    "session_id": transcript["session_id"], "turn_id": transcript["turn_id"],
                    "error": "INCOMPLETE_CAPTURE: 本段仅供转写预览，请完整重说后静音结束。",
                    "execution_authorized": False, "physbrain_called": False,
                }
            else:
                understanding = agent.start_turn(
                    text,
                    session_id=transcript["session_id"],
                    turn_id=transcript["turn_id"],
                    frame=frame,
                )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            with self.lock:
                self._last_error = error
                if self.latest is not None:
                    self.latest["understanding"] = {
                        "state": "failed",
                        "error": error,
                        "execution_authorized": False,
                        "physbrain_called": False,
                    }
                    self.latest["state_label"] = "理解失败"
            self._record_event("error", f"理解失败 · {error}", "error")
            return

        state = understanding.get("state", "failed")
        label = VOICE_STATE_LABELS.get(state, state)
        route = understanding.get("route")
        route_label = ROUTE_LABELS.get(route, "—")
        try:
            summary = self._formatter(understanding)
        except Exception:
            summary = f"理解状态：{state}"
        tasks = understanding.get("tasks") or []
        task_bits = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            name = task.get("display_name") or task.get("item_id") or "未命名物品"
            quantity = task.get("quantity")
            operation = task.get("operation")
            if operation == "remove_item":
                task_bits.append(f"移除 {name}")
            elif quantity is not None:
                task_bits.append(f"{name} ×{quantity}")
            else:
                task_bits.append(str(name))
        task_summary = " · ".join(task_bits) if task_bits else ""
        received = wall_ms()
        with self.lock:
            self.latest = {
                "transcript": copy.deepcopy(transcript),
                "understanding": copy.deepcopy(understanding),
                "summary": summary,
                "state_label": label,
                "route_label": route_label,
                "task_summary": task_summary,
                "engine": self.engine_name,
                "received_at_ms": received,
                "elapsed_s": None,
                "vision": None,
            }
            history_item = {
                "turn_id": transcript["turn_id"],
                "text": text,
                "state": state,
                "state_label": label,
                "route": route,
                "route_label": route_label,
                "summary": first_line(summary),
                "provider": transcript.get("provider"),
                "engine": self.engine_name,
                "received_at_ms": received,
                "source": "microphone" if transcript.get("source") == "microphone" else "manual",
            }
            self._history.insert(0, history_item)
            del self._history[MAX_HISTORY:]
        level = LEVEL_FOR_STATE.get(state, "info")
        extra = f" · {task_summary}" if task_summary else ""
        self._record_event(
            "understanding",
            f"理解 · {label} · {route_label}{extra} · 未授权执行（{source_label}）",
            level,
        )
        if state == "waiting_vision":
            self._begin_vision(agent, transcript, understanding, frame)

    # ------------------------------------------------------------- lifecycle

    def shutdown(self) -> None:
        with self.lock:
            self._closed = True
            self._input_revision += 1
        if self.task_runtime is not None:
            self.task_runtime.close()
        self._stop_event.set()
        self.stop_camera_auto()
        proc = self._capture_proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._clear_vision()
        self._camera_executor.shutdown(wait=False, cancel_futures=True)
        transcriber = self.transcriber
        if transcriber is not None:
            try:
                transcriber.cancel()
            except Exception:
                pass
            threading.Thread(
                target=self._close_transcriber,
                args=(transcriber,),
                name="voice-model-close",
                daemon=True,
            ).start()
        self.transcriber = None

    @staticmethod
    def _close_transcriber(transcriber) -> None:
        try:
            transcriber.close()
        except Exception:
            pass

    # ------------------------------------------------------------- snapshot

    def tasks(self, action="state", payload=None):
        if self.task_runtime is None:
            if action == "state":
                return {"state": "not_configured", "error": self.task_error or "请设置 ATLAS_TASK_CONFIG"}
            raise VoiceError(self.task_error or "任务链路未配置 ATLAS_TASK_CONFIG", 503)
        try:
            if action == "state":
                return self.task_runtime.state()
            if action == "prepare":
                return self.task_runtime.prepare()
            return self.task_runtime.action(action, payload or {})
        except Exception as exc:
            raise VoiceError(str(exc), 409) from exc

    def snapshot(self, since: int = 0, include_events: bool = True) -> dict:
        with self.lock:
            events = [copy.deepcopy(event) for event in self.events if event["seq"] > since]
            peak = round(float(self.peak), 3)
            service = {
                "status": self.status,
                "stage": self.stage,
                "listening": self.listening,
                "processing": self._pending > 0,
                "pending": self._pending,
                "model": self.model_state,
                "model_error": self.model_error,
                "engine": self.engine_name,
                "engine_note": self.engine_note,
                "mic": self._device_name,
                "device": AUDIO_DEVICE,
                "sample_rate": SAMPLE_RATE,
                "silence_ms": SILENCE_MS,
                "session_id": self._session_id,
                "started_at_ms": self._started_at_ms,
                "peak": peak,
                "capture_state": self.capture_state,
                "last_error": self._last_error,
            }
            payload = {
                "ok": True,
                "version": "atlas-voice-1",
                "boot_id": self.boot_id,
                "server_time_ms": wall_ms(),
                "log_seq": self._seq,
                "service": service,
                "latest": copy.deepcopy(self.latest),
                "history": copy.deepcopy(self._history),
            }
            if include_events:
                payload["events"] = events
        with self._vision_lock:
            payload["vision"] = copy.deepcopy(self._vision_pending)
        payload["camera"] = self._camera_public_snapshot()
        return payload


class VoiceServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    engine: VoiceEngine


class Handler(BaseHTTPRequestHandler):
    server_version = "AtlasVoice/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: object) -> None:
        pass

    @property
    def engine(self) -> VoiceEngine:
        return self.server.engine  # type: ignore[attr-defined]

    def _allowed_origin(self) -> str | None:
        origin = self.headers.get("Origin")
        if not origin:
            return None
        parsed = urlsplit(origin)
        if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
            return origin
        return ""

    def _cors_headers(self) -> None:
        origin = self._allowed_origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self._cors_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send_image(self, frame: dict, body: bytes) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", frame.get("mime") or "image/jpeg")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=31536000, immutable")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Id", str(frame.get("frame_id", "")))
        self.send_header("X-Camera-Id", str(frame.get("camera_id", "")))
        self.send_header("X-Image-Sha256", str(frame.get("image_sha256", "")))
        self.send_header("X-Captured-At-Ms", str(frame.get("captured_at_ms", "")))
        self._cors_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _error(self, status: int, message: str, detail: str = "") -> None:
        self._json(status, {"ok": False, "error": message, "detail": detail})

    def _check_origin(self) -> bool:
        origin = self._allowed_origin()
        if origin == "":
            self._error(HTTPStatus.FORBIDDEN, "只允许本机页面访问语音服务")
            return False
        return True

    def do_OPTIONS(self) -> None:
        if not self._check_origin():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self._cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/favicon.ico":
            self._send(HTTPStatus.NO_CONTENT, b"", "image/x-icon")
            return
        static = STATIC_FILES.get(path)
        if static:
            filename, content_type = static
            try:
                body = (ROOT / filename).read_bytes()
            except OSError:
                self._error(HTTPStatus.NOT_FOUND, "文件不存在")
                return
            self._send(HTTPStatus.OK, body, content_type)
            return
        if path == "/api/voice/health":
            snap = self.engine.snapshot(include_events=False)
            self._json(HTTPStatus.OK, {
                "ok": True,
                "service": snap["service"],
                "server_time_ms": snap["server_time_ms"],
            })
            return
        if path == "/api/tasks/state":
            try:
                self._json(HTTPStatus.OK, self.engine.tasks())
            except VoiceError as exc:
                self._error(exc.status, str(exc))
            return
        if path == "/api/voice/state":
            try:
                since = int(parse_qs(parsed.query).get("since", ["0"])[0])
            except ValueError:
                self._error(HTTPStatus.BAD_REQUEST, "since 必须是整数")
                return
            self._json(HTTPStatus.OK, self.engine.snapshot(max(0, since)))
            return
        if path == "/api/camera/state":
            self._json(HTTPStatus.OK, self.engine.camera_state())
            return
        if path == "/api/camera/frame":
            frame_id = parse_qs(parsed.query).get("frame_id", [""])[0]
            try:
                frame, body = self.engine.frame_bytes(frame_id)
            except VoiceError as exc:
                self._error(exc.status, str(exc))
                return
            self._send_image(frame, body)
            return
        self._error(HTTPStatus.NOT_FOUND, "路由不存在")

    def do_POST(self) -> None:
        if not self._check_origin():
            return
        path = urlsplit(self.path).path
        if path not in (
            "/api/tasks/prepare", "/api/tasks/confirm", "/api/tasks/dispatch", "/api/tasks/stop", "/api/tasks/arm",
            "/api/voice/start",
            "/api/voice/stop",
            "/api/voice/inject",
            "/api/voice/history/clear",
            "/api/voice/vision",
            "/api/camera/capture",
        ):
            self._error(HTTPStatus.NOT_FOUND, "路由不存在")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._error(HTTPStatus.BAD_REQUEST, "Content-Length 无效")
            return
        if length > MAX_BODY:
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求体过大")
            return
        raw = self.rfile.read(length) if length > 0 else b""
        body = {}
        if raw:
            try:
                body = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._error(HTTPStatus.BAD_REQUEST, "请求体不是有效 JSON")
                return
            if not isinstance(body, dict):
                self._error(HTTPStatus.BAD_REQUEST, "请求体必须是对象")
                return

        try:
            if path.startswith("/api/tasks/"):
                self._json(HTTPStatus.OK, self.engine.tasks(path.rsplit("/", 1)[1], body))
                return
            if path == "/api/voice/start":
                snap = self.engine.start()
                self._json(HTTPStatus.ACCEPTED, snap)
                return
            if path == "/api/voice/stop":
                snap = self.engine.stop()
                self._json(HTTPStatus.ACCEPTED, snap)
                return
            if path == "/api/voice/inject":
                snap = self.engine.inject(body.get("text", ""))
                self._json(HTTPStatus.OK, snap)
                return
            if path == "/api/voice/vision":
                snap = self.engine.provide_vision(body)
                self._json(HTTPStatus.OK, snap)
                return
            if path == "/api/camera/capture":
                result = self.engine.capture_camera(
                    body.get("camera", "head"),
                    trigger="auto" if body.get("auto") is True else "manual",
                )
                self._json(HTTPStatus.OK, result)
                return
            snap = self.engine.clear_history()
            self._json(HTTPStatus.OK, snap)
        except VoiceError as exc:
            self._error(exc.status, str(exc))
        except Exception as exc:
            self.engine._record_event("error", f"接口异常 · {type(exc).__name__}: {exc}", "error")
            self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "语音服务内部异常")


def main() -> int:
    if LANGUAGE_ROOT is None:
        print("[voice] 警告：未找到 zhike/language 源码，语音将不可用", file=sys.stderr)
    else:
        print(f"[voice] 语言模块: {LANGUAGE_ROOT}")
    RECORDINGS.mkdir(parents=True, exist_ok=True)

    engine = VoiceEngine()
    try:
        server = VoiceServer((HOST, PORT), Handler)
    except OSError as exc:
        print(f"[voice] 无法监听 {HOST}:{PORT}: {exc}", file=sys.stderr)
        engine.shutdown()
        return 1
    server.engine = engine
    engine.start_camera_auto()
    print(f"[voice] 控制台: http://{HOST}:{PORT}")
    print(f"[voice] 引擎: {engine.engine_name} · 麦克风: {engine._device_name}")
    if engine.camera is not None and CAMERA_REFRESH_S > 0:
        print(f"[voice] 相机自动刷新: 每 {CAMERA_REFRESH_S:g}s（头 + 双腕）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[voice] 正在停止…")
    finally:
        engine.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
