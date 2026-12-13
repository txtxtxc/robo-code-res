"""Automatic speech segmentation. No recognition or robot control.

The state machine is independent of microphone/VAD implementations so timing
boundaries can be tested with deterministic frame sequences.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import math
import threading
import time
import uuid

from .recording import DEFAULT_RECORDING_DIR, _dependencies, save_take
from .input_filter import AdaptiveNoiseGate


class SpeechSegmenter:
    FRAME_MS = 30

    def __init__(self, silence_ms=2000, max_duration_ms=60000):
        if silence_ms < 0 or max_duration_ms <= silence_ms + 600:
            raise ValueError("分段时长设置无效")
        self.silence_ms = silence_ms
        self.max_duration_ms = max_duration_ms
        self.pending = deque(maxlen=20)  # 600 ms pre-roll
        self.votes = deque(maxlen=5)
        self.frames = []
        self.first_voice = None
        self.last_voice = None
        self.index = -1

    @property
    def active(self):
        return bool(self.frames)

    @property
    def quiet_ms(self):
        return (self.index - self.last_voice) * self.FRAME_MS if self.active else 0

    def feed(self, payload, voiced):
        self.index += 1
        frame = (self.index, payload, bool(voiced))
        self.votes.append(bool(voiced))
        if not self.active:
            self.pending.append(frame)
            if sum(self.votes) < 3:
                return None
            self.frames = list(self.pending)
            # Trigger evidence comes from the short onset window, not an old
            # isolated positive in the pre-roll.
            recent = [f for f in self.frames[-5:] if f[2]]
            self.first_voice = recent[0][0]
            self.last_voice = recent[-1][0]
            self.pending.clear()
        else:
            self.frames.append(frame)
            if voiced and sum(self.votes) >= 3:
                self.last_voice = self.index
        if self.quiet_ms > self.silence_ms:
            return self.flush("silence_timeout")
        if len(self.frames) * self.FRAME_MS >= self.max_duration_ms:
            return self.flush("duration_limit")
        return None

    def flush(self, reason):
        if not self.active:
            return None
        segment = {
            "frames": self.frames,
            "first_voice_index": self.first_voice,
            "last_voice_index": self.last_voice,
            "stop_reason": reason,
        }
        self.frames = []
        self.pending.clear()
        self.votes.clear()
        self.first_voice = self.last_voice = None
        return segment


def listen_for_speech(*, device, channel=1, stop_event=None, session_id=None,
                      output_dir=DEFAULT_RECORDING_DIR, emit=None, clock_ms=None,
                      input_gate=None, noise_filter=True):
    """Keep listening until stopped. Save each utterance after >2s VAD silence.

    All saved sample intervals include pre-roll and the end-of-speech waiting
    period. Their timestamps use a host-clock estimate plus sample offsets.
    On input overflow the session stops; discontinuous audio is never silently
    treated as synchronized data. Storage runs on one bounded worker.
    """
    if isinstance(channel, bool) or not isinstance(channel, int) or channel < 1:
        raise ValueError("输入通道编号必须从 1 开始")
    try:
        import webrtcvad
    except ImportError as exc:
        raise RuntimeError("缺少 webrtcvad-wheels，请安装 requirements-recording.txt") from exc
    np, sd, resample_poly = _dependencies()
    emit = emit or (lambda kind, data: None)
    clock_ms = clock_ms or (lambda: time.monotonic_ns() // 1_000_000)
    stop_event = stop_event or threading.Event()
    session_id = session_id or ("listen_" + uuid.uuid4().hex)
    requested_at = clock_ms()
    info = sd.query_devices(device, kind="input")
    if channel > info["max_input_channels"]:
        raise ValueError("所选设备没有这个输入通道")
    rate = int(round(info["default_samplerate"]))
    if rate * 30 % 1000:
        raise ValueError("该设备默认采样率不支持精确 30ms 分帧，请选择标准音频输入设备")
    channels = channel
    try:
        sd.check_input_settings(device=device, channels=channels, samplerate=rate, dtype="float32")
    except sd.PortAudioError:
        channels = max(2, channel)
        if channels > info["max_input_channels"]:
            raise
        sd.check_input_settings(device=device, channels=channels, samplerate=rate, dtype="float32")
    hostapi = sd.query_hostapis(info["hostapi"])["name"]
    vad = webrtcvad.Vad(2)
    segmenter = SpeechSegmenter()
    noise = AdaptiveNoiseGate()
    frame_size = rate * 30 // 1000
    factor = math.gcd(rate, 16000)
    futures = []
    counter = 0
    anchor_ms = None

    def save_segment(segment, finalized_at):
        samples = np.concatenate([frame[1] for frame in segment["frames"]])
        start_index, end_index = segment["frames"][0][0], segment["frames"][-1][0] + 1
        result = save_take(samples, rate, output_dir, {
            "source": "microphone", "recording_mode": "automatic_vad",
            "session_id": session_id, "turn_id": segment["turn_id"],
            "segment_number": segment["segment_number"],
            "listen_requested_at_ms": requested_at,
            "capture_started_at_ms": anchor_ms + start_index * 30,
            "capture_ended_at_ms": anchor_ms + end_index * 30,
            "speech_started_at_ms": anchor_ms + segment["first_voice_index"] * 30,
            "last_voice_ended_at_ms": anchor_ms + (segment["last_voice_index"] + 1) * 30,
            "segment_finalized_at_ms": finalized_at,
            "stop_reason": segment["stop_reason"],
            "completed_by_silence": segment["stop_reason"] == "silence_timeout",
            "device_index": device, "device_name": info["name"], "hostapi": hostapi,
            "selected_channel": channel, "capture_channels": channels,
            "overflow_count": int(segment["stop_reason"] == "capture_error"),
            "vad": {"engine": "webrtcvad", "mode": 2, "frame_ms": 30,
                    "end_silence_ms": 2000, "pre_roll_ms": 600,
                    "start_rule": "at_least_3_positive_frames_in_last_5",
                    "continue_rule": "current_positive_and_3_of_last_5",
                    "noise_filter_enabled": noise_filter,
                    "noise_snapshot": segment.get("noise_snapshot"),
                    "max_segment_ms": 60000},
            "clock_domain": "application_injected_or_host_monotonic_ms",
            "timestamp_note": "主机首帧估计加连续样本偏移；未做硬件同步，跨机须换算时间轴。",
        })
        emit("saved", result)
        return result

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-save") as saver:
        def submit(segment):
            nonlocal counter
            if segment is None:
                return
            # Propagate disk failures and bound memory instead of accumulating
            # unlimited unsaved recordings.
            for future in futures[:]:
                if future.done():
                    future.result()
                    futures.remove(future)
            if len(futures) >= 4:
                raise RuntimeError("保存队列已满，监听已停止；请检查磁盘。")
            counter += 1
            segment["segment_number"] = counter
            segment["turn_id"] = "turn_" + uuid.uuid4().hex
            segment["noise_snapshot"] = noise.snapshot()
            futures.append(saver.submit(save_segment, segment, clock_ms()))

        try:
            with sd.InputStream(device=device, samplerate=rate, channels=channels, dtype="float32", latency="high") as stream:
                emit("status", {"state": "waiting", "quiet_ms": 0, "peak": 0})
                # Rolling context avoids restarting the resampling filter at
                # each frame boundary. Only the newest 30ms are classified.
                resample_context = np.zeros(0, dtype=np.float32)
                was_suppressed = False
                while not stop_event.is_set():
                    block, overflowed = stream.read(frame_size)
                    if overflowed:
                        raise RuntimeError("麦克风采集丢帧：监听已停止，请关闭高负载程序后重试。")
                    samples = block[:, channel - 1].copy()
                    if anchor_ms is None:
                        anchor_ms = clock_ms() - 30
                    suppressed = input_gate is not None and input_gate.is_suppressed()
                    if suppressed:
                        if not was_suppressed:
                            submit(segmenter.flush("output_interrupted"))
                        segmenter.index += 1
                        segmenter.pending.clear()
                        segmenter.votes.clear()
                        resample_context = np.zeros(0, dtype=np.float32)
                        was_suppressed = True
                        if segmenter.index % 4 == 0:
                            emit("status", {"state": "output_suppressed", "quiet_ms": 0, "peak": 0})
                        continue
                    if was_suppressed:
                        vad = webrtcvad.Vad(2)
                        was_suppressed = False
                    resample_context = np.concatenate((resample_context, samples))[-frame_size * 3:]
                    converted = resample_context if rate == 16000 else resample_poly(resample_context, 16000 // factor, rate // factor)
                    pcm = np.clip(np.rint(converted[-480:] * 32768), -32768, 32767).astype("<i2").tobytes()
                    voiced = vad.is_speech(pcm, 16000)
                    energy = 20 * math.log10(max(float(np.sqrt(np.mean(samples ** 2))), 1e-12))
                    accepted_voice = noise.accept(voiced, energy, segmenter.active)
                    if noise_filter:
                        voiced = accepted_voice
                    submit(segmenter.feed(samples, voiced))
                    if segmenter.index % 4 == 0:
                        for future in futures[:]:
                            if future.done():
                                future.result()
                                futures.remove(future)
                        emit("status", {
                            "state": "speaking" if segmenter.active and voiced else "ending" if segmenter.active else "waiting",
                            "quiet_ms": segmenter.quiet_ms,
                            "peak": float(np.max(np.abs(samples))),
                            "noise": noise.snapshot(),
                        })
            submit(segmenter.flush("user_stop"))
        except Exception:
            submit(segmenter.flush("capture_error"))
            raise
        finally:
            for future in futures:
                future.result()
