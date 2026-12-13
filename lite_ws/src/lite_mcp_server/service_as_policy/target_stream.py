"""Bounded telemetry and independently owned publication scheduling (no ROS)."""
from collections import deque
from contextlib import contextmanager
import math
import threading
import time


def _p99(values):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(.99 * len(ordered)) - 1]


class StreamMetrics:
    """Track local publish completion separately from scheduler callback entry."""

    def __init__(self, now=time.perf_counter):
        self.now = now
        self.lock = threading.Lock()
        self.phases = {}
        self.frames = 0
        self.last_publish = None
        self.publish_gaps = deque(maxlen=1800)
        self.max_publish_gap_ms = 0.
        self.publish_over_60_ms = 0

    @contextmanager
    def measure(self, phase):
        start = self.now()
        try:
            yield
        finally:
            value = (self.now() - start) * 1000
            with self.lock:
                row = self.phases.setdefault(phase, {
                    "count": 0, "max_ms": 0., "recent_ms": deque(maxlen=600),
                })
                row["count"] += 1
                row["max_ms"] = max(row["max_ms"], value)
                row["recent_ms"].append(value)

    def published(self):
        now = self.now()
        with self.lock:
            if self.last_publish is not None:
                gap = (now - self.last_publish) * 1000
                self.publish_gaps.append(gap)
                self.max_publish_gap_ms = max(self.max_publish_gap_ms, gap)
                self.publish_over_60_ms += gap > 60
            self.last_publish = now
            self.frames += 1

    def snapshot(self):
        with self.lock:
            phases = {
                key: (row["count"], row["max_ms"], list(row["recent_ms"]))
                for key, row in self.phases.items()
            }
            frames = self.frames
            last = self.last_publish
            gaps = list(self.publish_gaps)
            maximum = self.max_publish_gap_ms
            over = self.publish_over_60_ms
        # Percentiles are calculated after releasing the shared producer lock.
        return {
            "publish_calls_returned": frames,
            "last_publish_age_s": None if last is None else self.now() - last,
            "max_publish_gap_ms": maximum,
            "publish_gaps_over_60ms": over,
            "recent_gap_p99_ms": _p99(gaps),
            "phases": {
                key: {"count": count, "max_ms": peak, "recent_p99_ms": _p99(values)}
                for key, (count, peak, values) in phases.items()
            },
            "measurement_scope": "local publish() completion, not DDS reception",
        }


class CachedPoseReader:
    """Refresh TF outside the producer; never wait for a refresh in read()."""

    def __init__(self, reader, max_age_s=.2, now=time.perf_counter):
        if not math.isfinite(max_age_s) or max_age_s <= 0:
            raise ValueError("invalid max_age_s")
        self.reader = reader
        self.max_age_s = max_age_s
        self.now = now
        self.lock = threading.Lock()
        self.value = self.at = self.error = None

    def refresh(self):
        try:
            value = self.reader()
            value = None if value is None else dict(value)
            error = None
        except Exception as exc:
            value = None
            error = type(exc).__name__
        with self.lock:
            self.value, self.at, self.error = value, self.now(), error

    def read(self):
        with self.lock:
            if self.at is None or self.now() - self.at > self.max_age_s or not self.value:
                return None
            return dict(self.value)

    def snapshot(self):
        with self.lock:
            return {
                "cache_age_s": None if self.at is None else self.now() - self.at,
                "error": self.error,
                "age_scope": "age of cache refresh, not a replacement for TF stamp age",
            }


class DeadlineLoop:
    """One owner, monotonic deadlines, no historical command queue/replay.

    Callback must be short. Python/GIL/native blocking can still miss deadlines;
    timing statistics expose it rather than claiming real-time guarantees.
    An exception latches this worker off; restarting requires a fresh instance.
    """

    def __init__(self, callback, rate_hz, *, name, now=time.perf_counter):
        if not math.isfinite(rate_hz) or rate_hz <= 0:
            raise ValueError("invalid rate_hz")
        self.callback = callback
        self.period = 1. / rate_hz
        self.name = name
        self.now = now
        self.stop_event = threading.Event()
        self._wait = self.stop_event.wait
        self.lock = threading.Lock()
        self.thread = None
        self.calls = self.skipped_periods = 0
        self.max_callback_ms = self.max_lateness_ms = 0.
        self.error = None

    def start(self):
        with self.lock:
            if self.thread is not None:
                raise RuntimeError("scheduler already owns a thread; create a fresh node to restart")
            self.thread = threading.Thread(target=self._run, name=self.name, daemon=True)
            self.thread.start()

    def _run(self):
        deadline = self.now()
        while not self.stop_event.is_set():
            if self._wait(max(0., deadline - self.now())):
                break
            started = self.now()
            try:
                self.callback()
            except Exception as exc:
                with self.lock:
                    self.error = type(exc).__name__ + ": " + str(exc)
                self.stop_event.set()
                break
            finished = self.now()
            with self.lock:
                self.calls += 1
                self.max_callback_ms = max(self.max_callback_ms, (finished - started) * 1000)
                self.max_lateness_ms = max(self.max_lateness_ms, max(0., started - deadline) * 1000)
            deadline += self.period
            skipped = max(0, math.ceil((finished - deadline) / self.period))
            if skipped:
                deadline += skipped * self.period
                with self.lock:
                    self.skipped_periods += skipped

    def stop(self, timeout=3.):
        self.stop_event.set()
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def snapshot(self):
        with self.lock:
            return {
                "thread_alive": self.thread is not None and self.thread.is_alive(),
                "stop_requested": self.stop_event.is_set(),
                "configured_hz": 1. / self.period,
                "callback_calls": self.calls,
                "skipped_periods": self.skipped_periods,
                "max_callback_ms": self.max_callback_ms,
                "max_lateness_ms": self.max_lateness_ms,
                "error": self.error,
            }
