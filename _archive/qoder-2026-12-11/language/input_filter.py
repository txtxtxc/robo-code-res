"""Lightweight gates drafted with USTC DeepSeek, reviewed and integrated locally.

Thresholds are engineering defaults, not speaker verification or echo removal.
"""
from collections import deque
import math
import threading
import time


class AdaptiveNoiseGate:
    def __init__(self):
        self._energies = deque(maxlen=100)
        self._floor = -60.0
        self._threshold = -54.0

    def accept(self, vad_positive, rms_dbfs, active):
        try:
            energy = float(rms_dbfs)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(energy):
            return False
        if not vad_positive:
            self._energies.append(energy)
            if len(self._energies) >= 10:
                ordered = sorted(self._energies)
                self._floor = ordered[int(len(ordered) * .2)]
        self._threshold = max(-65.0, min(-30.0, self._floor + (3 if active else 6)))
        return bool(vad_positive) and energy >= self._threshold

    def snapshot(self):
        return {"noise_floor_dbfs": self._floor, "threshold_dbfs": self._threshold,
                "background_frames": len(self._energies)}


class InputSuppressionGate:
    def __init__(self, clock=time.monotonic, tail_s=.3):
        self._clock = clock
        self._tail_s = tail_s
        self._tokens = set()
        self._blocked_until = float("-inf")
        self._lock = threading.Lock()

    def begin(self, output_id):
        if not isinstance(output_id, str) or not output_id:
            raise ValueError("output_id must be a nonempty string")
        with self._lock:
            self._tokens.add(output_id)

    def end(self, output_id):
        with self._lock:
            if output_id not in self._tokens:
                return
            self._tokens.remove(output_id)
            if not self._tokens:
                self._blocked_until = self._clock() + self._tail_s

    def is_suppressed(self):
        with self._lock:
            return bool(self._tokens) or self._clock() < self._blocked_until
