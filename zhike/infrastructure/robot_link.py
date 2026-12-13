"""执行侧反馈 → 前台屏事件的桥（第 3 步 a）。

上游是 la 的 `RobotAdapter`（`zhike/execution`，只调用不改它），下游是 txc 自己的
屏显状态机（`zhike/orchestration`，`POST /api/event` 或进程内同一个 `FaceState`）。

**只喂他们已有的六个事件名**，不新增协议面：

    completed 且所有绑定步骤均有显式放置/可取核验 -> done
    completed 但没有交付核验                 -> 只记录控制完成，保留清单
    failed / rejected / unknown / cancelled -> miss（item_id + reason 原文）
    accepted / running                   -> 不发屏事件，只记进度
    与物品无关的步骤（未登记 item_id）    -> 只进遥测，不上屏

`cancelled` 走 miss 而不是 reset：操作员停止后东西确实没送到，
屏上保留清单才能继续补单；`reset` 会把整单抹掉。

`arm` 永远要显式 `confirm=True`，桥里没有任何自动 arm 路径；`health` 快照
`advisory_only=true`，只进遥测，**不**因为健康告警改屏幕状态、也不触发 stop。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

# zhike/execution/executor.py:32 的反馈词表；终态与 journal.py:19 一致
TERMINAL_FEEDBACK = ("completed", "failed", "cancelled", "unknown", "rejected")
MISS_STATES = ("failed", "cancelled", "unknown", "rejected")
DEFAULT_SCREEN_URL = "http://127.0.0.1:8770"


def reason_from(feedback):
    """被拒/失败时上屏的是原文，不改写、不美化。"""
    for key in ("detail", "error_code", "reason", "message"):
        value = feedback.get(key)
        if value:
            return str(value)
    return "执行未成功（反馈里没有原因字段）"


class ScreenSink:
    """把事件投给屏显服务；`poster` 只为测试注入，正常走 urllib。"""

    def __init__(self, url=DEFAULT_SCREEN_URL, timeout=3.0, poster=None):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.poster = poster
        self.pushed = []
        self.errors = []

    def __call__(self, event):
        body = None
        if self.poster is not None:
            body = self.poster(self.url + "/api/event", event)
        else:
            req = urllib.request.Request(
                self.url + "/api/event",
                data=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                method="POST")
            req.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
            except (urllib.error.URLError, OSError, ValueError) as exc:
                self.errors.append(f"{event.get('type')}: {type(exc).__name__}: {exc}")
                return None
        self.pushed.append({"event": dict(event), "result": body})
        return body


class RobotLink:
    """一段订单的执行反馈，翻成屏上事件。

    `adapter` 用 la 的 `RobotAdapter`（`poll` / `health` / `status` / `probe_readonly` /
    `arm` / `request_stop`）。`binding` 是 `{命令或任务 id: item_id}`——桥只认调用方
    登记过的对应关系，不去猜订单内容，也不解析 la 的 task 语义。
    """

    def __init__(self, adapter, sink=None, binding=None, clock=None):
        self.adapter = adapter
        self.sink = sink if sink is not None else ScreenSink()
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.binding = {}          # key -> item_id 或 None（None = 与物品无关）
        self.command_ids = []      # 需要 poll 的命令 id（任务 id 只登记不轮询）
        for key, item in (binding or {}).items():
            self.register(key, item)
        self._completed = {}       # item_id -> 已完成的 key 集合
        self._seen = {}            # key -> 最后一次反馈状态
        self.telemetry = []        # 遥测：进度/健康，不上屏

    # ------------------------------------------------------------------ 登记

    def register(self, key, item_id=None, command=False):
        """记下这条命令/任务是为哪件物品；`item_id` 省略即不计入整单判定。

        `command=True` 时同时进 `command_ids`，`poll()` 才知道要去读它。
        """
        key = str(key)
        self.binding[key] = str(item_id) if item_id else None
        if command and key not in self.command_ids:
            self.command_ids.append(key)
        return self

    def fulfilled(self):
        """每件已登记的物品凑齐了没有。"""
        wanted = {item for item in self.binding.values() if item}
        return {item: len(self._completed.get(item, ())) >= sum(
            1 for bound in self.binding.values() if bound == item) for item in wanted}

    def pending(self):
        return sorted(item for item, ok in self.fulfilled().items() if not ok)

    # -------------------------------------------------------------- 反馈映射

    def on_feedback(self, command_id, feedback):
        """吃一条 la 的反馈字典，返回**实际发出去**的屏事件列表。

        批量命令带 `task_results` 时逐任务判（各自的 key 各自登记物品），
        否则按命令级判——两种粒度都不需要 la 改返回结构。
        """
        if not isinstance(feedback, dict):
            raise TypeError("feedback 必须是字典，收到 %r" % (type(feedback).__name__))
        results = feedback.get("task_results")
        if isinstance(results, list) and results:
            events = []
            for entry in results:
                if not isinstance(entry, dict):
                    continue
                key = str(entry.get("task_id") or command_id)
                events.extend(self._settle(key, entry))
            return events
        return self._settle(str(command_id), feedback)

    def _settle(self, key, feedback):
        state = str(feedback.get("state") or "unknown")
        previous = self._seen.get(key)
        verified = feedback.get("placement_verified") is True and feedback.get("safe_for_pickup") is True
        signature = (state, verified)
        self._seen[key] = signature
        self.telemetry.append({"ts_ms": self.clock(), "key": key, "state": state,
                               "progress": feedback.get("progress")})
        if len(self.telemetry) > 256:
            del self.telemetry[:-256]
        if signature == previous:
            return []                       # 重复轮询不重复上屏
        if state not in TERMINAL_FEEDBACK:
            return []                       # accepted / running：屏上仍是 executing

        item = self.binding.get(key)
        if item is None:
            # 与物品无关的步骤（复位、预定位…）：只进遥测。
            # `miss` 在屏上的语义是「您还有 X 没拿」，没有 X 就不能发这条。
            return []
        if state == "completed":
            if not verified:
                return []
            self._completed.setdefault(item, set()).add(key)
            if self.pending():
                return []                   # 整单还没齐，不打扰客人
            return [self._push({"type": "done", "placement_verified": True, "safe_for_pickup": True})]
        if state in MISS_STATES:
            self._completed.get(item, set()).discard(key)
            return [self._push({"type": "miss", "reason": reason_from(feedback),
                                "item_id": item})]
        return []

    def _push(self, event):
        if self.sink is not None:
            self.sink(event)
        return event

    # ------------------------------------------------- 轮询 / 健康 / 权限边界

    def poll(self, command_ids=None):
        """把在跑的命令各读一次反馈；`command_ids` 省略即读登记为命令的全部。

        la 那边的入口是 `RobotAdapter.poll(command_id, now_ms)`（adapter.py:95）。
        """
        pushed = []
        now_ms = self.clock()
        for command_id in (command_ids if command_ids is not None else self.command_ids):
            feedback = self.adapter.poll(str(command_id), now_ms)
            if feedback is None:
                continue
            pushed.extend(self.on_feedback(command_id, feedback))
        return pushed

    def health(self, ts_ms=None):
        """健康只进遥测。快照本身不授予任何运动权限（Issue B 的约定）。"""
        snapshot = self.adapter.health(self.clock() if ts_ms is None else ts_ms)
        self.telemetry.append({"ts_ms": self.clock(), "kind": "health", "data": snapshot})
        return snapshot

    def status(self):
        """只读状态（capabilities + get_status 的聚合），不 arm、不发运动。"""
        return self.adapter.status()

    def probe(self, now_ms=None):
        """la 的只读探测原样透传，桥不加判定。"""
        return self.adapter.probe_readonly(self.clock() if now_ms is None else now_ms)

    def arm(self, confirm=False):
        """操作员手点。`confirm` 不为 True 时原样把拒绝结果返回，不重试、不绕过。"""
        return self.adapter.arm(confirm is True)

    def stop(self, command_id):
        """停止请求同样如实透传；屏上的变化等下一次 poll 到 cancelled 再发。"""
        return self.adapter.request_stop(str(command_id), self.clock())

    def close(self):
        closer = getattr(self.adapter, "close", None)
        if callable(closer):
            closer()
