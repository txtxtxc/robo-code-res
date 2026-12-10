"""Local microphone capture. Optional dependencies are loaded only when used.

No ASR, network requests, or robot actions. Host monotonic timestamps are
capture interval estimates, not hardware-synchronized camera/audio timestamps.
"""
from __future__ import annotations

import json
import math
import threading
import time
import uuid
import wave
from pathlib import Path
from typing import Callable, Optional


DEFAULT_RECORDING_DIR = Path(__file__).resolve().parents[2] / "runtime" / "language" / "recordings"


def _dependencies():
    try:
        import numpy as np
        import sounddevice as sd
        from scipy.signal import resample_poly
    except (ImportError, OSError) as exc:
        raise RuntimeError(
            "RECORD_DEPENDENCY_MISSING: 请安装 zhike/language/requirements-recording.txt；"
            f"详细信息：{exc}"
        ) from exc
    return np, sd, resample_poly


def list_input_devices() -> list:
    _, sd, _ = _dependencies()
    apis = sd.query_hostapis()
    default_input = sd.default.device[0]
    return [
        {
            "index": index,
            "name": device["name"],
            "hostapi": apis[device["hostapi"]]["name"],
            "max_input_channels": int(device["max_input_channels"]),
            "default_samplerate": float(device["default_samplerate"]),
            "is_default": index == default_input,
        }
        for index, device in enumerate(sd.query_devices())
        if device["max_input_channels"] > 0
    ]


def write_pcm16(path: Path, samples, sample_rate: int) -> None:
    """Write actual samples as mono PCM16; never merely relabel sample rate."""
    np, _, _ = _dependencies()
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or not len(samples) or not np.isfinite(samples).all():
        raise ValueError("RECORD_BAD_SAMPLES: 需要非空、有限的单声道样本")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError("RECORD_BAD_RATE: 采样率必须为正整数")
    pcm = np.clip(np.rint(samples * 32768), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def save_take(samples, sample_rate: int, output_dir: Path, metadata: dict) -> dict:
    np, _, resample_poly = _dependencies()
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or not len(samples) or not np.isfinite(samples).all():
        raise ValueError("RECORD_BAD_SAMPLES: 没有有效音频样本")
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError("RECORD_BAD_RATE: 采样率必须为正整数")
    take_id = "take_" + uuid.uuid4().hex
    directory = Path(output_dir).resolve() / take_id
    directory.mkdir(parents=True, exist_ok=False)
    raw_path = directory / "original.wav"
    asr_path = directory / "audio.wav"
    write_pcm16(raw_path, samples, sample_rate)
    factor = math.gcd(sample_rate, 16000)
    converted = samples if sample_rate == 16000 else resample_poly(samples, 16000 // factor, sample_rate // factor)
    write_pcm16(asr_path, converted, 16000)
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    rms_dbfs = 20 * math.log10(max(rms, 1e-12))
    clipping_fraction = float(np.mean(np.abs(samples) >= 0.999))
    warnings = []
    if rms_dbfs < -50:
        warnings.append("音量很低：检查麦克风、输入通道及距离，并回放确认。")
    if clipping_fraction > 0.01:
        warnings.append("可能削波失真：降低麦克风增益或稍微远离麦克风。")
    if metadata.get("overflow_count", 0):
        warnings.append("采集发生丢帧，本段音频不适合精确音画关联，建议重录。")
    result = {
        **metadata,
        "take_id": take_id,
        "original_path": str(raw_path),
        "audio_path": str(asr_path),
        "metadata_path": str(directory / "metadata.json"),
        "source_sample_rate": sample_rate,
        "sample_rate": 16000,
        "channels": 1,
        "sample_width_bytes": 2,
        "duration_s": len(samples) / sample_rate,
        "output_duration_s": len(converted) / 16000,
        "peak": float(np.max(np.abs(samples))),
        "rms_dbfs": rms_dbfs,
        "clipping_fraction": clipping_fraction,
        "warnings": warnings,
        "asr_performed": False,
        "diagnostic_note": "音量阈值仅为初始排查值，不代表语音清晰度、噪声水平或识别准确率。",
    }
    Path(result["metadata_path"]).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def record_microphone(
    *, device: Optional[int] = None, channel: int = 1, duration_s: float = 10,
    output_dir: Path = DEFAULT_RECORDING_DIR, session_id: str = "local_check",
    turn_id: Optional[str] = None, stop_event: Optional[threading.Event] = None,
    progress: Optional[Callable[[float, float], None]] = None,
    clock_ms: Optional[Callable[[], int]] = None,
) -> dict:
    """Record until stop_event or duration limit; call from a worker, not the UI.

    channel is 1-based. Sampling uses the device's reported native/default rate.
    Pass the application's clock_ms for later integration with vision.
    """
    if not math.isfinite(duration_s) or not 0.2 <= duration_s <= 30:
        raise ValueError("RECORD_BAD_DURATION: 时长必须在 0.2–30 秒之间")
    if isinstance(channel, bool) or not isinstance(channel, int) or channel < 1:
        raise ValueError("RECORD_BAD_CHANNEL: 输入通道编号从 1 开始")
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError("RECORD_BAD_SESSION: session_id 不能为空")
    if turn_id is not None and (not isinstance(turn_id, str) or not turn_id.strip()):
        raise ValueError("RECORD_BAD_TURN: turn_id 不能为空")
    np, sd, _ = _dependencies()
    clock_ms = clock_ms or (lambda: time.monotonic_ns() // 1_000_000)
    stop_event = stop_event or threading.Event()
    device = int(sd.default.device[0]) if device is None else device
    info = sd.query_devices(device, kind="input")
    if channel > info["max_input_channels"]:
        raise ValueError("RECORD_BAD_CHANNEL: 所选设备没有该输入通道")
    rate = int(round(info["default_samplerate"]))
    channels = channel
    try:
        sd.check_input_settings(device=device, channels=channels, samplerate=rate, dtype="float32")
    except sd.PortAudioError:
        # Some stereo devices do not accept a mono stream. Select one channel,
        # rather than average potentially different array channels together.
        channels = max(2, channel)
        if channels > info["max_input_channels"]:
            raise
        sd.check_input_settings(device=device, channels=channels, samplerate=rate, dtype="float32")
    block_frames = max(1, int(rate * 0.05))
    max_frames = int(rate * duration_s)
    parts, count, overflow_count = [], 0, 0
    with sd.InputStream(device=device, samplerate=rate, channels=channels, dtype="float32") as stream:
        started_at = clock_ms()
        wall_start = time.monotonic()
        while count < max_frames and not stop_event.is_set():
            block, overflowed = stream.read(min(block_frames, max_frames - count))
            selected = block[:, channel - 1].copy()
            parts.append(selected)
            count += len(selected)
            overflow_count += int(overflowed)
            if progress:
                progress(count / rate, float(np.max(np.abs(selected))))
            # Bound wall time too, even if the device is delivering slowly.
            if time.monotonic() - wall_start >= duration_s:
                break
        ended_at = clock_ms()
    if not count:
        raise RuntimeError("RECORD_EMPTY: 未采集到音频，请开始录音后再说话")
    return save_take(np.concatenate(parts), rate, output_dir, {
        "source": "microphone",
        "session_id": session_id,
        "turn_id": turn_id or ("turn_" + uuid.uuid4().hex),
        "device_index": device,
        "device_name": info["name"],
        "hostapi": sd.query_hostapis(info["hostapi"])["name"],
        "selected_channel": channel,
        "capture_channels": channels,
        "capture_started_at_ms": started_at,
        "capture_ended_at_ms": ended_at,
        "clock_domain": "application_injected_or_host_monotonic_ms",
        "timestamp_note": "主机采集区间估计，包含设备缓冲影响；未做硬件时钟同步。跨机需换算时间轴。",
        "overflow_count": overflow_count,
        "stop_reason": "user_stop" if stop_event.is_set() else "duration_limit",
    })
