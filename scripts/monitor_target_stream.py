"""Read-only ROS target monitor. No publishers, enable, clear-fault or arm calls."""
import argparse
from collections import deque
import json
import math
import time


def field(info, name, default=None):
    return info.get(name, default) if isinstance(info, dict) else getattr(info, name, default)


class Summary:
    def __init__(self):
        self.n = 0
        self.maximum = None
        self.values = deque(maxlen=18000)
        self.over = {50: 0, 60: 0, 200: 0}

    def add(self, value):
        self.n += 1
        self.maximum = value if self.maximum is None else max(self.maximum, value)
        self.values.append(value)
        for threshold in self.over:
            self.over[threshold] += value > threshold

    def result(self):
        ordered = sorted(self.values)
        return {"samples": self.n, "max": self.maximum,
                "recent_p99": ordered[math.ceil(len(ordered) * .99) - 1] if ordered else None,
                "over_ms": self.over}


class TargetMonitor:
    def __init__(self, *, warmup_s=10., same_host=False):
        self.warmup_s, self.same_host = warmup_s, same_host
        self.previous = {}
        self.publishers = set()
        self.frames = 0
        self.first = self.last = None
        self.rx, self.src, self.transport = Summary(), Summary(), Summary()
        self.invalid_source = self.source_regressions = self.sequence_regressions = 0
        self.anomalies = deque(maxlen=30)

    def observe(self, info, *, elapsed, wall):
        if elapsed < self.warmup_s:
            return
        gid = field(info, "publisher_gid")
        key = repr(list(gid)) if gid is not None else "unknown"
        self.publishers.add(key)
        source = field(info, "source_timestamp", 0)
        source = float(source) / 1e9 if source and source > 0 else None
        sequence = field(info, "publication_sequence_number")
        row = {"elapsed": elapsed, "source": source, "sequence": sequence}
        previous = self.previous.get(key)
        self.previous[key] = row  # Store source AND reception time, including first frame.
        self.frames += 1
        if self.first is None:
            self.first = elapsed
        self.last = elapsed
        if source is None:
            self.invalid_source += 1
        if previous is not None:
            gap = (elapsed - previous["elapsed"]) * 1000.
            self.rx.add(gap)
            row["rx_gap_ms"] = gap
            if source is not None and previous["source"] is not None:
                delta = (source - previous["source"]) * 1000.
                if delta > 0:
                    self.src.add(delta)
                    row["src_gap_ms"] = delta
                else:
                    self.source_regressions += 1
            old_sequence = previous["sequence"]
            if sequence is not None and old_sequence is not None and sequence <= old_sequence:
                self.sequence_regressions += 1
        if self.same_host and source is not None:
            row["transport_ms"] = (wall - source) * 1000.
            self.transport.add(row["transport_ms"])
        if any(row.get(k, 0) > 50 for k in ("rx_gap_ms", "src_gap_ms", "transport_ms")):
            self.anomalies.append(dict(row, publisher=key))

    def result(self, elapsed):
        window = max(0., elapsed - self.warmup_s)
        return {"frames": self.frames, "observation_window_s": window,
                "aggregate_rx_hz": self.frames / window if window else None,
                "publisher_count": len(self.publishers),
                "publisher_ids_available": "unknown" not in self.publishers,
                "rx_gap_ms": self.rx.result(), "src_gap_ms": self.src.result(),
                "transport_ms": self.transport.result() if self.same_host else None,
                "source_timestamp_invalid": self.invalid_source,
                "source_timestamp_nonincreasing": self.source_regressions,
                "sequence_nonincreasing": self.sequence_regressions,
                "head_silence_s": None if self.first is None else self.first-self.warmup_s,
                "tail_silence_s": window if self.last is None else elapsed-self.last,
                "measurement_valid": self.frames >= 2 and len(self.publishers) == 1
                                     and "unknown" not in self.publishers,
                "anomalies": list(self.anomalies),
                "scope": "reception evidence only; not motor delivery or a robot acceptance verdict"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=310.)
    parser.add_argument("--warmup", type=float, default=10.)
    parser.add_argument("--topic", default="/lite_move_controller/joint_target")
    parser.add_argument("--same-host", action="store_true", help="source and receiver share system clock")
    args = parser.parse_args()
    if not math.isfinite(args.duration) or not math.isfinite(args.warmup) or not 0 <= args.warmup < args.duration:
        parser.error("require finite 0 <= warmup < duration")
    import rclpy
    from move_msgs.msg import MoveTargetArray
    rclpy.init()
    node = rclpy.create_node("target_stream_readonly_monitor")
    started = time.monotonic()
    monitor = TargetMonitor(warmup_s=args.warmup, same_host=args.same_host)

    def callback(message, info):
        monitor.observe(info, elapsed=time.monotonic()-started, wall=time.time())

    subscription = node.create_subscription(MoveTargetArray, args.topic, callback, 50)
    try:
        while rclpy.ok() and time.monotonic()-started < args.duration:
            rclpy.spin_once(node, timeout_sec=.1)
    finally:
        elapsed = time.monotonic()-started
        node.destroy_node()
        rclpy.shutdown()
    print(json.dumps(monitor.result(elapsed), ensure_ascii=False, allow_nan=False))
    return 0 if monitor.result(elapsed)["measurement_valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
