"""读取官方标定文件（lite_config/calibration.yaml），核对与 16 维关节状态的映射。

官方 VR TeleopStudio 的标定文件是两级 YAML（每个关节一个块），不引入 PyYAML，
按这个固定形状解析；解析失败要给出结构化错误，不能猜。
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from .coordinated_motion import JOINT_STATE_NAMES
from .errors import ConfigError


def _parse_scalar(text: str) -> Any:
    text = text.strip().strip("'\"")
    if text in ("true", "True"):
        return True
    if text in ("false", "False"):
        return False
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


def load_calibration(path: str) -> dict[str, dict[str, Any]]:
    """解析官方 calibration.yaml；只接受“顶级键 + 两级缩进”的平面结构。"""

    if not os.path.isfile(path):
        raise ConfigError(f"标定文件不存在: {path}")
    calibration: dict[str, dict[str, Any]] = {}
    current: str | None = None
    with open(path, "r", encoding="utf-8") as handle:
        for number, raw in enumerate(handle, 1):
            line = raw.rstrip("\n")
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" "))
            if indent == 0:
                if not stripped.endswith(":"):
                    raise ConfigError(f"第 {number} 行不是关节块标题: {stripped!r}")
                current = stripped[:-1].strip()
                if not current:
                    raise ConfigError(f"第 {number} 行关节名为空")
                calibration[current] = {}
                continue
            if current is None:
                raise ConfigError(f"第 {number} 行出现在任何关节块之前")
            if indent < 2 or ":" not in stripped:
                raise ConfigError(f"第 {number} 行不是 key: value: {stripped!r}")
            key, _, value = stripped.partition(":")
            calibration[current][key.strip()] = _parse_scalar(value)
    if not calibration:
        raise ConfigError(f"标定文件没有解析出任何关节: {path}")
    return calibration


def check_mapping(calibration: dict[str, dict]) -> dict[str, Any]:
    """核对标定文件与 JOINT_STATE_NAMES；返回问题列表，不修改输入。"""

    names = list(calibration)
    missing = [name for name in JOINT_STATE_NAMES if name not in calibration]
    extra = [name for name in names if name not in JOINT_STATE_NAMES]
    problems: list[str] = []
    if missing:
        problems.append(f"缺少关节: {missing}")
    if extra:
        problems.append(f"多出未知关节: {extra}")

    for name in names:
        block = calibration[name]
        if "id" not in block:
            problems.append(f"{name} 缺少 id")
        direction = block.get("direction")
        if direction not in (1, -1):
            problems.append(f"{name} direction={direction!r}，应为 1 或 -1")
        if name.endswith("gripper"):
            if block.get("interface_type") != "gripper_opening":
                problems.append(f"{name} interface_type 应为 gripper_opening")
            for key in ("closed_position", "open_position"):
                if key not in block:
                    problems.append(f"{name} 缺少 {key}")
        elif "homing_offset" not in block:
            problems.append(f"{name} 缺少 homing_offset")

    # 官方文件把夹爪紧跟在本臂 7 轴之后；我们的 16 维是“左 7 + 右 7 + 左夹 + 右夹”。
    # 所以必须按名字映射，不能按文件行序当关节矢量。
    file_order_ok = names == list(JOINT_STATE_NAMES)
    return {
        "ok": not problems,
        "problems": problems,
        "file_order_matches_joint_state": file_order_ok,
        "count": len(names),
        "missing": missing,
        "extra": extra,
    }


def render_table(calibration: dict[str, dict]) -> str:
    """按 16 维关节状态顺序输出核对表（markdown）。"""

    lines = ["| 索引 | 关节 | 电机 ID | direction | homing_offset / 夹爪端点 |",
             "|---|---|---|---|---|"]
    for index, name in enumerate(JOINT_STATE_NAMES):
        block = calibration.get(name)
        if block is None:
            lines.append(f"| {index} | {name} | **缺失** |  |  |")
            continue
        if name.endswith("gripper"):
            detail = (f"closed={block.get('closed_position')}，"
                      f"open={block.get('open_position')}")
        else:
            detail = f"{block.get('homing_offset')}"
        lines.append(f"| {index} | {name} | {block.get('id')} | "
                     f"{block.get('direction')} | {detail} |")
    return "\n".join(lines) + "\n"


def summarize(calibration: dict[str, dict]) -> str:
    report = check_mapping(calibration)
    lines = ["## 官方标定文件核对", ""]
    lines.append(f"- 解析到关节数：{report['count']}")
    lines.append(f"- 与 16 维关节状态：{'一致' if report['ok'] else '有问题'}")
    lines.append(f"- 文件行序是否等于关节矢量顺序："
                 f"{'是' if report['file_order_matches_joint_state'] else '否（必须按名字映射）'}")
    if report["problems"]:
        lines.append("")
        lines.append("### 问题")
        lines.extend(f"- {item}" for item in report["problems"])
    lines.append("")
    lines.append(render_table(calibration))
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="calibration_io",
                                     description="读取官方 calibration.yaml 并核对 16 轴映射")
    parser.add_argument("--calibration", required=True,
                        help="lite_config/calibration.yaml 路径")
    parser.add_argument("--out", default=None, help="输出 markdown 路径；省略则打印")
    args = parser.parse_args(argv)
    try:
        calibration = load_calibration(args.calibration)
    except ConfigError as exc:
        print(f"解析失败：{exc}", file=sys.stderr)
        return 2
    text = summarize(calibration)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text)
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0 if check_mapping(calibration)["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
