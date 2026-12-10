"""时钟注入。

公共契约要求：实时模式由主程序注入单调时钟，录像/回放/模拟使用共同回放时钟。
mock 驱动与测试不允许靠长 sleep 推进，只能靠时钟前进。
"""

from __future__ import annotations

import threading
import time


class SystemClock:
    """实时模式：单调毫秒 + 真实等待。"""

    def now_ms(self) -> int:
        return int(time.monotonic() * 1000)

    def sleep_ms(self, ms: int) -> None:
        if ms > 0:
            time.sleep(ms / 1000.0)

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return "SystemClock()"


class ManualClock:
    """模拟/回放模式：时间只由 advance() 推进。

    sleep_ms() 等待“虚拟时间”到达目标；真实等待上限很小，避免测试变成 sleep 堆叠。
    如果外部一直不推进时钟，sleep_ms 会在 real_timeout_ms 后返回并把 waited 记在 last_timeout 上，
    调用方据此得到 STAGE_TIMEOUT 而不是永久阻塞。
    """

    def __init__(self, start_ms: int = 0, real_timeout_ms: int = 2000):
        self._now = int(start_ms)
        self._cv = threading.Condition(threading.RLock())
        self._real_timeout_ms = int(real_timeout_ms)
        self.last_timeout = False

    def now_ms(self) -> int:
        with self._cv:
            return self._now

    def advance(self, ms: int) -> int:
        if ms < 0:
            raise ValueError("advance(ms) 需要非负整数")
        with self._cv:
            self._now += int(ms)
            self._cv.notify_all()
            return self._now

    def sleep_ms(self, ms: int) -> None:
        if ms <= 0:
            return
        target = self.now_ms() + int(ms)
        deadline = time.monotonic() + (self._real_timeout_ms / 1000.0)
        with self._cv:
            while self._now < target:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    self.last_timeout = True
                    return
                # 小步真实等待，让持有 advance() 的线程有机会推进时间。
                self._cv.wait(timeout=min(0.005, remain))
        self.last_timeout = False

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"ManualClock(now_ms={self._now})"


def clock_from_config(config: dict | None):
    """按配置返回时钟；'manual' 时可由调用方传入现成实例。"""

    cfg = config or {}
    if isinstance(cfg.get("clock"), (SystemClock, ManualClock)):
        return cfg["clock"]
    kind = str(cfg.get("clock_kind") or "system")
    if kind == "manual":
        return ManualClock(start_ms=int(cfg.get("clock_start_ms") or 0))
    if kind == "system":
        return SystemClock()
    raise ValueError(f"未知 clock_kind: {kind!r}")
