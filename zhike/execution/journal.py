"""命令账本：提交意图先落盘，再调驱动；重启后在途命令标 unknown，禁止自动重放。

不做跨断电的物理“恰好一次”承诺，只保证：
- 同一 command_id + 同一规范化内容 → 返回已有记录，不产生第二次执行；
- 同一 command_id + 不同内容 → 明确拒绝（COMMAND_CONFLICT）；
- 进程重启 → 未确认的已提交命令标 unknown，等待人工/驱动核对。
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import threading

from .errors import CommandConflict, JournalError
from .file_lock import ProcessLease

SCHEMA_VERSION = 1
TERMINAL_STATES = ("completed", "failed", "cancelled", "rejected", "unknown")


def canonical_content(payload: dict) -> str:
    """稳定键排序的规范化文本，仅用于同一 command_id 的内容比对（不是公共协议实现）。"""

    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise JournalError("账本只接受有限数值的JSON对象") from exc


def content_sha256(payload: dict) -> str:
    return hashlib.sha256(canonical_content(payload).encode("utf-8")).hexdigest()


def default_journal_path() -> str:
    """按包位置解析：<repo>/runtime/execution/journal.jsonl（不依赖当前工作目录）。"""

    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(os.path.dirname(here))
    return os.path.join(repo, "runtime", "execution", "journal.jsonl")


class Journal:
    def __init__(self, path: str | None = None, fsync: bool = True):
        self.path = os.path.realpath(os.path.abspath(path or default_journal_path()))
        self._fsync = bool(fsync)
        self._lock = threading.RLock()
        self._records: dict[str, dict] = {}
        self._file_depth = 0
        self._file_lease = ProcessLease(self.path + ".write.lock")
        self._offset = 0
        self._identity = None
        directory = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(directory, exist_ok=True)
        except OSError as exc:
            raise JournalError(f"无法创建账本目录 {directory}: {exc}") from exc
        self.load()

    # ---- 读 -------------------------------------------------------------
    @contextmanager
    def _transaction(self):
        with self._lock:
            if self._file_depth == 0:
                self._file_lease.acquire(timeout_s=.05)
            self._file_depth += 1
            try:
                self._reload()
                yield
            finally:
                self._file_depth -= 1
                if self._file_depth == 0:
                    self._file_lease.release()

    def load(self) -> dict:
        with self._transaction():
            return json.loads(json.dumps(self._records))

    def _reload(self):
        # Refresh only bytes appended since our last synchronized transaction.
        # All cooperating readers/writers hold the same OS lock during this call.
        if not os.path.isfile(self.path):
            self._records, self._offset, self._identity = {}, 0, None
            return
        try:
            stat = os.stat(self.path)
            identity = (stat.st_dev, stat.st_ino)
            if identity != self._identity or stat.st_size < self._offset:
                self._records, self._offset = {}, 0
            self._identity = identity
            with open(self.path, "rb") as handle:
                handle.seek(self._offset)
                for raw in handle:
                    if raw.strip():
                        try:
                            self._fold(json.loads(raw))
                        except (ValueError, UnicodeDecodeError) as exc:
                            raise JournalError("账本含损坏记录，不自动修复或重放") from exc
                self._offset = handle.tell()
        except OSError as exc:
            raise JournalError("账本读取失败") from exc

    def _fold(self, event: dict) -> None:
        if not isinstance(event, dict):
            raise JournalError("账本事件必须是 JSON 对象")
        command_id = event.get("command_id")
        if not isinstance(command_id, str) or not command_id:
            raise JournalError("账本事件缺少合法的 command_id（必须是非空字符串）")
        record = self._records.setdefault(
            command_id,
            {
                "command_id": command_id,
                "content_sha256": None,
                "payload": None,
                "created_at_ms": None,
                "session_id": None,
                "state": "unknown",
                "detail": "",
                "error_code": None,
                "task_results": [],
                "seq": 0,
                "feedback": None,
                "events": [],
            },
        )
        record["events"].append(event)
        kind = event.get("type")
        if kind == "reserve":
            record["content_sha256"] = event.get("content_sha256")
            record["payload"] = event.get("payload")
            record["created_at_ms"] = event.get("created_at_ms")
            record["session_id"] = event.get("session_id")
            record["state"] = "submitted"
            record["detail"] = "已记录提交意图，尚未调用驱动"
        elif kind == "feedback":
            feedback = event.get("feedback") or {}
            record["feedback"] = feedback
            record["state"] = str(feedback.get("state") or record["state"])
            record["detail"] = str(feedback.get("detail") or "")
            record["error_code"] = feedback.get("error_code")
            record["task_results"] = list(feedback.get("task_results") or [])
            record["seq"] = int(feedback.get("seq") or record["seq"])
            if record["state"] == "unknown":
                record.pop("dispatch_review", None)
        elif kind == "state":
            record["state"] = str(event.get("state") or record["state"])
            record["detail"] = str(event.get("detail") or "")
            record["error_code"] = event.get("error_code")
            record["task_results"] = list(event.get("task_results") or [])
            record["seq"] = int(event.get("seq") or record["seq"])
            if record["state"] == "unknown":
                record.pop("dispatch_review", None)
        elif kind == "dispatch_review":
            # 现场人工复核只解除后续派发隔离；未知动作本身仍保持 unknown。
            record["dispatch_review"] = event

    def record_dispatch_review(self, command_id: str, note: str, evidence: dict,
                               now_ms: int) -> None:
        with self._transaction():
            record = self._records.get(command_id)
            if not record or record.get("state") != "unknown":
                raise JournalError("只能为已有 unknown 命令追加人工派发复核记录")
            self._append({"type": "dispatch_review", "command_id": command_id,
                          "note": note, "evidence": evidence, "reviewed_at_ms": now_ms})

    def get(self, command_id: str) -> dict | None:
        with self._transaction():
            record = self._records.get(command_id)
            return json.loads(json.dumps(record)) if record else None

    def all_records(self) -> dict[str, dict]:
        with self._transaction():
            return json.loads(json.dumps(self._records))

    def latest_feedback(self, command_id: str) -> dict | None:
        record = self.get(command_id)
        if not record:
            return None
        feedback = record.get("feedback")
        return json.loads(json.dumps(feedback)) if feedback else None

    def is_terminal(self, command_id: str) -> bool:
        record = self.get(command_id)
        return bool(record and record["state"] in TERMINAL_STATES)

    # ---- 写 -------------------------------------------------------------
    def _append(self, event: dict) -> None:
        payload = dict(event, v=SCHEMA_VERSION)
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        payload = json.loads(line)  # freeze feedback/state too, not just reservations
        try:
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                if self._fsync:
                    handle.flush()
                    os.fsync(handle.fileno())
        except OSError as exc:
            raise JournalError(f"写入账本失败 {self.path}: {exc}") from exc
        self._fold(payload)
        self._offset = os.path.getsize(self.path)

    def reserve_command(self, command_id: str, payload: dict, now_ms: int,
                        session_id: str | None = None) -> dict:
        """记录提交意图；重复同内容返回已有记录，不同内容抛 CommandConflict。"""

        if not isinstance(command_id, str) or not command_id:
            raise JournalError("command_id 必须是非空字符串")
        serialized = canonical_content(payload)
        payload = json.loads(serialized)  # caller mutations cannot rewrite the in-memory reservation
        sha = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        with self._transaction():
            existing = self._records.get(command_id)
            if existing:
                if existing.get("content_sha256") != sha:
                    raise CommandConflict(
                        f"command_id {command_id} 已登记不同内容，拒绝改执行计划（COMMAND_CONFLICT）"
                    )
                return {"status": "duplicate", "record": json.loads(json.dumps(existing))}
            self._append(
                {
                    "type": "reserve",
                    "command_id": command_id,
                    "content_sha256": sha,
                    "payload": payload,
                    "created_at_ms": int(now_ms),
                    "session_id": session_id,
                }
            )
            return {"status": "new", "record": json.loads(json.dumps(self._records[command_id]))}

    def record_feedback(self, command_id: str, feedback: dict) -> None:
        with self._transaction():
            if command_id not in self._records:
                raise JournalError(f"未登记的命令不能记录反馈: {command_id}")
            self._append({"type": "feedback", "command_id": command_id, "feedback": feedback})

    def record_state(self, command_id: str, state: str, detail: str,
                     error_code: str | None = None, task_results: list | None = None,
                     seq: int | None = None) -> None:
        with self._transaction():
            if command_id not in self._records:
                raise JournalError(f"未登记的命令不能记录状态: {command_id}")
            record = self._records[command_id]
            self._append(
                {
                    "type": "state",
                    "command_id": command_id,
                    "state": state,
                    "detail": detail,
                    "error_code": error_code,
                    "task_results": list(task_results or []),
                    "seq": int(seq if seq is not None else record.get("seq") or 0),
                }
            )

    def recover_pending(self, now_ms: int, reason: str | None = None) -> list[dict]:
        """重启恢复：在途命令一律标 unknown，返回受影响记录。"""

        detail = reason or (
            "进程已重启：该命令的在途状态未知，需向驱动核实或人工核对；禁止自动重放"
        )
        affected = []
        with self._transaction():
            for command_id, record in self._records.items():
                if record["state"] not in TERMINAL_STATES:
                    self._append(
                        {
                            "type": "state",
                            "command_id": command_id,
                            "state": "unknown",
                            "detail": detail,
                            "error_code": "RECOVERED_UNKNOWN",
                            "task_results": record.get("task_results") or [],
                            "seq": int(record.get("seq") or 0) + 1,
                        }
                    )
                    affected.append(json.loads(json.dumps(self._records[command_id])))
        return affected

    def close(self) -> None:
        return None
