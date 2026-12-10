"""抓取策略对比：记录 schema、校验、统计与 Markdown 报告（真机实验脚手架）。

主办方方向 3「抓取策略对比」：同一物体上比较"一步闭合"与"两步接近"，记录最终开度并算成功率。
本模块只做**记录与统计**，不产生运动、不改执行器逻辑；真机操作仍按指南人工流程进行。

诚实性约束（写死在 validate_record）：
- 只有 `phase=contact` + `held=true` + 视觉核验 `lifted=true` 才允许 outcome=success；
- `held` 是开度启发式，不是力/牢固证明；记录里单独保留 `verification.lifted`；
- mock 记录必须标 `mode=mock`，统计时与真机分开看，不能混成"真机成功率"。
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

GRIPPER_TRAVEL_M = 0.047  # 指南：0 闭合，0.047 全开；opening_m 为单指位移
STRATEGIES = ("one_step_close", "two_step_approach")
PHASES = ("contact", "done", "aborted", "stale_feedback", "no_feedback")
OUTCOMES = ("success", "empty", "aborted", "dropped", "unknown")
MODES = ("mock", "real")
DEFAULT_RECORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "experiments", "records", "grasp_records.jsonl")

REQUIRED_KEYS = (
    "recorded_at_ms", "mode", "item_id", "strategy", "grasp_profile",
    "result", "verification", "outcome",
)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_optional_number(container: dict, key: str, where: str,
                           minimum: float | None = None) -> None:
    value = container.get(key)
    if value is None:
        return
    if not _is_number(value):
        raise ValueError(f"{where}.{key} 必须是数字或 null，收到 {value!r}")
    if minimum is not None and float(value) < minimum:
        raise ValueError(f"{where}.{key} 不能小于 {minimum}，收到 {value}")


def validate_record(record: dict) -> dict:
    """校验并返回规范化副本；不满足就抛 ValueError（不做"差不多就行"）。"""

    if not isinstance(record, dict):
        raise ValueError("record 必须是 JSON 对象")
    missing = [key for key in REQUIRED_KEYS if key not in record]
    if missing:
        raise ValueError(f"记录缺少必填字段: {', '.join(missing)}")

    normalized = json.loads(json.dumps(record))  # 深拷贝，避免调用方后续修改
    if not isinstance(normalized["recorded_at_ms"], int) or isinstance(
        normalized["recorded_at_ms"], bool
    ) or normalized["recorded_at_ms"] < 0:
        raise ValueError("recorded_at_ms 必须是非负整数")
    if normalized["mode"] not in MODES:
        raise ValueError(f"mode 必须是 {MODES}，收到 {normalized['mode']!r}")
    if normalized["strategy"] not in STRATEGIES:
        raise ValueError(f"strategy 必须是 {STRATEGIES}，收到 {normalized['strategy']!r}")
    if not isinstance(normalized["item_id"], str) or not normalized["item_id"]:
        raise ValueError("item_id 必须是非空字符串")
    if not isinstance(normalized["grasp_profile"], str) or not normalized["grasp_profile"]:
        raise ValueError("grasp_profile 必须是非空字符串")

    result = normalized["result"]
    if not isinstance(result, dict):
        raise ValueError("result 必须是对象")
    if result.get("phase") not in PHASES:
        raise ValueError(f"result.phase 必须是 {PHASES}，收到 {result.get('phase')!r}")
    if result.get("held") is not None and not isinstance(result.get("held"), bool):
        raise ValueError("result.held 必须是 bool 或 null")
    _check_optional_number(result, "opening_m", "result", minimum=0.0)
    if result.get("opening_m") is not None and float(result["opening_m"]) > GRIPPER_TRAVEL_M + 1e-6:
        raise ValueError(f"result.opening_m 不能超过行程 {GRIPPER_TRAVEL_M} m")
    _check_optional_number(result, "contact_gap_m", "result", minimum=0.0)
    if result.get("aborted") is not None and not isinstance(result.get("aborted"), str):
        raise ValueError("result.aborted 必须是字符串或 null")

    verification = normalized["verification"]
    if not isinstance(verification, dict):
        raise ValueError("verification 必须是对象")
    for key in ("lifted", "placed"):
        if verification.get(key) is not None and not isinstance(verification.get(key), bool):
            raise ValueError(f"verification.{key} 必须是 bool 或 null")

    outcome = normalized["outcome"]
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome 必须是 {OUTCOMES}，收到 {outcome!r}")

    if outcome == "success":
        problems = []
        if result.get("phase") != "contact":
            problems.append("phase 必须是 contact")
        if result.get("held") is not True:
            problems.append("held 必须是 true")
        if verification.get("lifted") is not True:
            problems.append("verification.lifted 必须是 true（需要视觉核验，不能只靠 held）")
        if problems:
            raise ValueError("成功记录不成立：" + "；".join(problems))
    if outcome == "empty" and result.get("phase") not in ("done", "aborted"):
        raise ValueError("outcome=empty 时 phase 必须是 done 或 aborted")
    if outcome == "aborted" and result.get("phase") != "aborted":
        raise ValueError("outcome=aborted 时 phase 必须是 aborted")
    if outcome == "dropped" and verification.get("lifted") is not True:
        raise ValueError("outcome=dropped 表示曾抬起后掉落，verification.lifted 必须为 true")
    if normalized["mode"] == "mock" and outcome == "success" and verification.get(
        "visual_evidence_ref"
    ):
        raise ValueError("mock 记录不能引用真实视觉证据")

    normalized.setdefault("notes", "")
    normalized.setdefault("scene_id", None)
    normalized.setdefault("target_id", None)
    normalized.setdefault("operator", None)
    return normalized


def append_record(path: str, record: dict) -> dict:
    """校验后追加一行 JSONL；返回写入的规范化记录。"""

    normalized = validate_record(record)
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(normalized, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return normalized


def load_records(path: str) -> list[dict]:
    """读取 JSONL 并逐条重新校验（外部文件同样不可信）。"""

    if not os.path.isfile(path):
        return []
    records = []
    with open(path, "r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path} 第 {line_no} 行不是合法 JSON: {exc}") from exc
            records.append(validate_record(payload))
    return records


def make_record(*, mode: str, item_id: str, strategy: str, grasp_profile: str,
                phase: str, held: bool | None, opening_m: float | None,
                contact_gap_m: float | None = None, aborted: str | None = None,
                lifted: bool | None = None, placed: bool | None = None,
                outcome: str = "unknown", operator: str | None = None,
                target_id: str | None = None, notes: str = "",
                recorded_at_ms: int | None = None) -> dict:
    """便捷构造器；只是拼字典，校验仍由 validate_record 负责。"""

    return {
        "recorded_at_ms": int(recorded_at_ms if recorded_at_ms is not None
                              else time.time() * 1000),
        "mode": mode,
        "item_id": item_id,
        "target_id": target_id,
        "strategy": strategy,
        "grasp_profile": grasp_profile,
        "operator": operator,
        "result": {
            "phase": phase,
            "held": held,
            "opening_m": opening_m,
            "contact_gap_m": contact_gap_m,
            "aborted": aborted,
        },
        "verification": {"lifted": lifted, "placed": placed,
                         "visual_evidence_ref": None},
        "outcome": outcome,
        "notes": notes,
    }


def _stats(subset: list[dict]) -> dict:
    attempts = len(subset)
    counts = {name: 0 for name in OUTCOMES}
    for record in subset:
        counts[record["outcome"]] = counts.get(record["outcome"], 0) + 1
    gaps = [float(record["result"]["contact_gap_m"]) for record in subset
            if record["result"].get("contact_gap_m") is not None]
    openings = [float(record["result"]["opening_m"]) for record in subset
                if record["result"].get("opening_m") is not None]
    success = counts.get("success", 0)
    return {
        "attempts": attempts,
        "success": success,
        "success_rate": round(success / attempts, 3) if attempts else None,
        "empty": counts.get("empty", 0),
        "aborted": counts.get("aborted", 0),
        "dropped": counts.get("dropped", 0),
        "unknown": counts.get("unknown", 0),
        "median_contact_gap_m": round(statistics.median(gaps), 4) if gaps else None,
        "median_opening_m": round(statistics.median(openings), 4) if openings else None,
    }


def summarize(records: list[dict]) -> dict:
    """按 mode / strategy / 物品分组统计；mock 与 real 永不合并成一个成功率。"""

    checked = [validate_record(record) for record in records]
    summary: dict = {
        "total": len(checked),
        "generated_at_ms": int(time.time() * 1000),
        "modes": {},
        "strategies": {},
        "by_mode_strategy": {},
        "by_item_strategy": {},
    }
    for mode in MODES:
        subset = [record for record in checked if record["mode"] == mode]
        if subset:
            summary["modes"][mode] = _stats(subset)
    for strategy in STRATEGIES:
        subset = [record for record in checked if record["strategy"] == strategy]
        if subset:
            summary["strategies"][strategy] = _stats(subset)
    for mode in MODES:
        for strategy in STRATEGIES:
            subset = [record for record in checked
                      if record["mode"] == mode and record["strategy"] == strategy]
            if subset:
                summary["by_mode_strategy"][f"{mode}|{strategy}"] = _stats(subset)
    for record in checked:
        key = f"{record['item_id']}|{record['strategy']}"
        summary["by_item_strategy"].setdefault(key, []).append(record)
    summary["by_item_strategy"] = {
        key: _stats(value) for key, value in summary["by_item_strategy"].items()
    }
    if not checked:
        summary["note"] = "没有记录：先按 experiments/grasp_compare.md 的流程采集，再统计"
    return summary


def render_markdown(summary: dict, title: str = "抓取策略对比报告") -> str:
    lines = [f"# {title}", ""]
    lines.append(f"- 记录总数：{summary.get('total', 0)}")
    lines.append("- 成功率口径：`phase=contact` + `held=true` + 视觉核验 `lifted=true` 才算 success；"
                 "`held` 是开度启发式，不是力或牢固证明。")
    lines.append("- mock 与 real 分开统计，禁止合并成一个“真机成功率”。")
    lines.append("")
    if not summary.get("total"):
        lines.append(f"> {summary.get('note', '没有记录')}")
        return "\n".join(lines) + "\n"

    lines.append("## 按部署模式（mock / real）")
    lines.append("")
    lines.append("| mode | attempts | success | rate | empty | aborted | dropped | unknown "
                 "| median contact_gap_m | median opening_m |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for mode, stats in summary.get("modes", {}).items():
        lines.append(
            f"| {mode} | {stats['attempts']} | {stats['success']} | "
            f"{stats['success_rate']} | {stats['empty']} | {stats['aborted']} | "
            f"{stats['dropped']} | {stats['unknown']} | "
            f"{stats['median_contact_gap_m']} | {stats['median_opening_m']} |"
        )
    lines.append("")
    lines.append("## 按策略对比（同 mode 内比较）")
    lines.append("")
    lines.append("| mode|strategy | attempts | success | rate | empty | aborted | unknown "
                 "| median opening_m |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for key, stats in summary.get("by_mode_strategy", {}).items():
        lines.append(
            f"| {key.replace('|', ' / ')} | {stats['attempts']} | {stats['success']} | "
            f"{stats['success_rate']} | {stats['empty']} | {stats['aborted']} | "
            f"{stats['unknown']} | {stats['median_opening_m']} |"
        )
    lines.append("")
    lines.append("## 按物品（同一物品不同策略）")
    lines.append("")
    lines.append("| item / strategy | attempts | success | rate | median contact_gap_m |")
    lines.append("|---|---|---|---|---|")
    for key, stats in sorted(summary.get("by_item_strategy", {}).items()):
        lines.append(
            f"| {key.replace('|', ' / ')} | {stats['attempts']} | {stats['success']} | "
            f"{stats['success_rate']} | {stats['median_contact_gap_m']} |"
        )
    lines.append("")
    lines.append("## 结论写法提醒")
    lines.append("")
    lines.append("- 样本量太少（每组 < 10）不要写“策略 A 更好”，写“初步观察，样本不足”。")
    lines.append("- 失败必须分类：空夹（done + 开度≈1 mm）、护栏（aborted）、掉落（lifted 后 placed 失败）。")
    lines.append("- 材料/夹爪/速度改动后旧记录不再可比，记 `grasp_profile` 与 `notes`。")
    return "\n".join(lines) + "\n"


def _cmd_add(args) -> int:
    with open(args.record, "r", encoding="utf-8") as handle:
        record = json.load(handle)
    normalized = append_record(args.records, record)
    print(f"已写入 {args.records}：strategy={normalized['strategy']} "
          f"outcome={normalized['outcome']}")
    return 0


def _cmd_validate(args) -> int:
    records = load_records(args.records)
    print(f"{args.records}: {len(records)} 条记录全部通过校验")
    return 0


def render_digest(summary: dict) -> str:
    """一页摘要：给答辩/交接用；样本不足时明确禁止下结论。"""

    lines = ["## 抓取对比摘要", ""]
    total = summary.get("total", 0)
    if not total:
        return "## 抓取对比摘要\n\n没有记录：先按 `experiments/grasp_compare.md` 采集。\n"

    modes = summary.get("modes", {})
    for mode, stats in modes.items():
        caveat = "（样本 < 10，只能当初步观察）" if stats["attempts"] < 10 else ""
        lines.append(f"- {mode}：共 {stats['attempts']} 次，成功 {stats['success']}"
                     f"（{stats['success_rate']}）{caveat}")

    for mode in modes:
        rows = {key.split("|", 1)[1]: stats
                for key, stats in summary.get("by_mode_strategy", {}).items()
                if key.startswith(mode + "|")}
        if len(rows) < 2:
            continue
        names = sorted(rows, key=lambda name: rows[name]["success_rate"] or 0,
                       reverse=True)
        best, other = names[0], names[-1]
        if all(rows[name]["attempts"] >= 10 for name in names):
            lines.append(
                f"- {mode} 策略：{best} 成功率更高"
                f"（{rows[best]['success_rate']} vs {rows[other]['success_rate']}），"
                "可写“在该样本与条件下更稳”，不要外推到别的物品/夹爪"
            )
        else:
            lines.append(
                f"- {mode} 策略：样本不足"
                f"（{best}={rows[best]['attempts']} 次，{other}={rows[other]['attempts']} 次），"
                "只写“初步观察，不下结论”"
            )

    failure_bits = [
        f"{mode}: empty={stats['empty']} aborted={stats['aborted']} "
        f"dropped={stats['dropped']} unknown={stats['unknown']}"
        for mode, stats in modes.items()
    ]
    lines.append("- 失败构成：" + "；".join(failure_bits))
    lines.append("- 口径：只有 `phase=contact` + `held=true` + 视觉 `lifted=true` 算成功；"
                 "`held` 是开度启发式，不是力或牢固证明；mock 与 real 必须分开说。")
    return "\n".join(lines) + "\n"


def _cmd_summarize(args) -> int:
    records = load_records(args.records)
    summary = summarize(records)
    markdown = render_markdown(summary)
    if args.out:
        out_dir = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(markdown)
        print(f"报告已写入 {args.out}")
    else:
        print(markdown)
    return 0


def _cmd_digest(args) -> int:
    records = load_records(args.records)
    digest = render_digest(summarize(records))
    if args.out:
        out_dir = os.path.dirname(os.path.abspath(args.out))
        os.makedirs(out_dir, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(digest)
        print(f"摘要已写入 {args.out}")
    else:
        print(digest)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="抓取策略对比：记录、校验、统计（不产生运动）")
    parser.add_argument("--records", default=DEFAULT_RECORDS,
                        help="JSONL 记录文件；默认 experiments/records/grasp_records.jsonl")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="校验后追加一条记录")
    add.add_argument("--record", required=True, help="单条记录的 JSON 文件路径")
    add.set_defaults(func=_cmd_add)

    validate = sub.add_parser("validate", help="校验整个记录文件")
    validate.set_defaults(func=_cmd_validate)

    summarize_cmd = sub.add_parser("summarize", help="生成 Markdown 统计报告")
    summarize_cmd.add_argument("--out", default=None, help="输出 md 路径；省略则打印")
    summarize_cmd.set_defaults(func=_cmd_summarize)

    digest_cmd = sub.add_parser("digest", help="生成一页摘要（答辩/交接用）")
    digest_cmd.add_argument("--out", default=None, help="输出 md 路径；省略则打印")
    digest_cmd.set_defaults(func=_cmd_digest)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

