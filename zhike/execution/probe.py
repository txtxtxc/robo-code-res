"""arm 之前的只读探测清单（可执行版本）。

对应主办方"先只读探针，再人工许可"的顺序：本模块只调用只读工具
（capabilities / tools / get_status / get_joint_state / get_ee_state /
get_gripper_state / get_camera_image / get_depth_image），
**绝不调用 arm / move_* / open_gripper / close_gripper / stop / hold**。

用法：
  python -m zhike.execution.probe --mock           # mock 演示，不需要真机
  python -m zhike.execution.probe --mock --json probe_report.json

真机：txc 注入 gateway 后调用 `RobotAdapter.probe_readonly()`；
la 不自己管理地址/token/重连（那是 gateway 的职责）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import coordinated_motion as cm
from .clock import ManualClock
from .drivers import create_driver
from .drivers.mcp import REQUIRED_TOOLS

READ_ONLY_CALLS = (
    "capabilities", "get_status", "get_joint_state", "get_ee_state",
    "get_gripper_state", "get_camera_image", "get_depth_image",
)
POLICY_TOOLS = ("list_policies", "policy_health", "launch_policy", "stop_policy",
                "set_active_policy", "set_policy_prompt")
STATUS_ORDER = {"pass": 0, "degraded": 1, "block": 2}


def _call(transport, name: str, arguments: dict | None = None,
          timeout_s: float = 5.0) -> tuple[bool, dict, str]:
    result = transport.call(name, dict(arguments or {}), timeout_s=timeout_s)
    return cm.unwrap_tool_result(result)


def _item(item_id: str, title: str, status: str, detail: str,
          evidence: dict | None = None) -> dict:
    return {"id": item_id, "title": title, "status": status, "detail": detail,
            "evidence": evidence or {}}


def _finite(values) -> bool:
    try:
        return all(isinstance(value, (int, float)) and abs(float(value)) < 1e4
                   for value in values)
    except TypeError:
        return False


def run_readonly_probe(driver, config: dict | None = None, now_ms: int | None = None) -> dict:
    """按固定清单检查，返回 {ok, summary, items, recommendations}；不产生任何动作。"""

    cfg = dict(config or {})
    ts = int(now_ms if now_ms is not None else time.time() * 1000)
    transport = driver.transport()
    items: list[dict] = []
    recommendations: list[str] = []

    # 1) 服务可达 + capabilities
    caps_ok, caps_data, caps_message = _call(transport, "capabilities")
    if caps_ok:
        items.append(_item("transport", "服务可达 / capabilities", "pass",
                           "capabilities 返回正常", {"keys": sorted(caps_data.keys())}))
    else:
        items.append(_item("transport", "服务可达 / capabilities", "block",
                           f"调用失败：{caps_message}"))
        recommendations.append("先修网络/地址/token/服务进程，再谈任何控制")
        return _report(driver, cfg, ts, items, recommendations)

    # 2) 工具清单
    caps = {}
    try:
        caps = driver.get_capabilities() or {}
    except Exception as exc:  # noqa: BLE001
        caps = {"available": False, "detail": f"{type(exc).__name__}: {exc}"}
    tools = list(caps.get("tools") or caps_data.get("tools") or [])
    missing = [name for name in REQUIRED_TOOLS if tools and name not in tools]
    missing_policy = [name for name in POLICY_TOOLS if tools and name not in tools]
    if not tools:
        items.append(_item("tools", "工具清单", "degraded",
                           "拿不到工具清单：只能按 capabilities 返回推断"))
    elif missing:
        items.append(_item("tools", "工具清单", "block",
                           f"缺少必需工具：{missing}", {"tools": tools}))
        recommendations.append(f"缺少工具 {missing}：确认部署与启动参数")
    else:
        detail = f"{len(tools)} 个工具；策略组缺失 {len(missing_policy)} 个（正常，取决于 policy_registry_file）"
        items.append(_item("tools", "工具清单", "pass", detail,
                           {"missing_policy": missing_policy}))

    # 3) 模式与坐标帧
    modes = list(caps_data.get("available_modes") or [])
    frame = caps_data.get("pose_frame")
    if not modes:
        items.append(_item("modes", "可用模式与坐标帧", "block",
                           "available_modes 为空：检查启动参数"))
        recommendations.append("available_modes 为空：确认节点是否带 pose 通道启动")
    elif frame != "world_root":
        items.append(_item("modes", "可用模式与坐标帧", "block",
                           f"pose_frame={frame!r} 不是 world_root：位姿接口不可用",
                           {"available_modes": modes}))
        recommendations.append("pose_frame 不是 world_root：三维目标必须先标定/确认坐标系")
    else:
        items.append(_item("modes", "可用模式与坐标帧", "pass",
                           f"modes={modes} frame={frame}",
                           {"available_modes": modes, "pose_frame": frame}))

    # 4) 规划后端
    planning = dict(caps_data.get("planning") or {})
    state = str(planning.get("state") or "unknown")
    interfaces = list(caps_data.get("interfaces") or [])
    if state == "ready" and "pose_global" in interfaces:
        items.append(_item("planning", "规划后端", "pass",
                           "planning=ready 且 interfaces 含 pose_global"))
    elif state == "starting":
        items.append(_item("planning", "规划后端", "degraded",
                           "planning=starting：等它就绪；接口 1、2 仍可用"))
    else:
        items.append(_item("planning", "规划后端", "degraded",
                           f"planning={state}（{planning.get('detail') or '无详情'}）："
                           "大范围移动不可用，接口 1、2 仍可用"))
        recommendations.append("规划后端不可用：先只用 move_joints_linear / move_pose_linear，或启动 move_group")

    # 5) arm 状态
    status_ok, status_data, status_message = _call(transport, "get_status")
    status = status_data.get("status") if status_ok else None
    if isinstance(status, dict) and isinstance(status.get("status"), dict):
        status = status["status"]
    if not status_ok:
        items.append(_item("armed", "arm 状态（应为未 arm）", "degraded",
                           f"get_status 失败：{status_message}"))
    else:
        armed = (status or {}).get("armed")
        stopped = (status or {}).get("stopped")
        if armed is False:
            items.append(_item("armed", "arm 状态（应为未 arm）", "pass",
                               f"armed=false stopped={stopped}", {"armed": armed}))
        elif armed is True:
            items.append(_item("armed", "arm 状态（应为未 arm）", "degraded",
                               "当前已 arm：确认是否有人刚做过确认；探测不动作",
                               {"armed": armed}))
            recommendations.append("探测时已处于 arm 状态：确认现场无人后按流程 disarm")
        else:
            items.append(_item("armed", "arm 状态（应为未 arm）", "degraded",
                               "无法确认 arm 状态"))

    # 6) 关节状态
    joints_ok, joints, joints_message = _call(transport, "get_joint_state")
    if not joints_ok:
        items.append(_item("joint_state", "关节状态", "block", joints_message))
        recommendations.append("关节状态不可读：检查 /joint_states 与状态提供者")
    else:
        positions = joints.get("positions") or []
        age = joints.get("age_s")
        if len(positions) != 16:
            items.append(_item("joint_state", "关节状态", "block",
                               f"positions 长度 {len(positions)} 不等于 16", {"age_s": age}))
            recommendations.append("关节维度不是 16：核对厂商配置")
        elif age is not None and float(age) > 0.2:
            items.append(_item("joint_state", "关节状态", "degraded",
                               f"age_s={age}：反馈偏旧", {"age_s": age}))
        else:
            items.append(_item("joint_state", "关节状态", "pass",
                               f"16 维、age_s={age}", {"age_s": age}))

    # 7) 末端状态
    ee_ok, ee, ee_message = _call(transport, "get_ee_state")
    if not ee_ok:
        items.append(_item("ee_state", "末端状态", "block", ee_message))
    else:
        arms = ee.get("arms") or {}
        bad = []
        for arm in ("left", "right"):
            entry = arms.get(arm) or {}
            position = entry.get("position") or []
            if len(position) != 3 or not _finite(position):
                bad.append(arm)
        if bad:
            items.append(_item("ee_state", "末端状态", "block",
                               f"缺少/非法末端位置：{bad}", {"arms": sorted(arms)}))
        else:
            items.append(_item("ee_state", "末端状态", "pass",
                               "左右臂 position 均可读；速度是差分估计值",
                               {"arms": sorted(arms)}))

    # 8) 夹爪状态
    grip_ok, grip, grip_message = _call(transport, "get_gripper_state")
    if not grip_ok:
        items.append(_item("gripper_state", "夹爪状态", "degraded", grip_message))
        recommendations.append("夹爪状态不可读：先查反馈链路，别盲闭合")
    else:
        travel = grip.get("travel_m")
        command = grip.get("command") or {}
        phases = {arm: (entry or {}).get("phase") for arm, entry in command.items()}
        if travel is not None and abs(float(travel) - cm.GRIPPER_TRAVEL_M) > 0.002:
            items.append(_item("gripper_state", "夹爪状态", "degraded",
                               f"travel_m={travel} 与指南 0.047 不一致，需按实测标定",
                               {"phases": phases}))
        else:
            items.append(_item("gripper_state", "夹爪状态", "pass",
                               f"travel_m={travel} phases={phases}", {"phases": phases}))

    # 9) 头部图像
    cam_ok, cam, cam_message = _call(transport, "get_camera_image",
                                     {"camera": "head", "max_width": 320}, timeout_s=8.0)
    if not cam_ok:
        items.append(_item("camera", "头部图像", "block", cam_message))
        recommendations.append("取图失败：先确认 lite_frame_service 与相机服务")
    else:
        age = cam.get("age_s")
        status_text = "pass" if age is None or float(age) <= 0.5 else "degraded"
        items.append(_item("camera", "头部图像", status_text,
                           f"age_s={age}；camera=all 是三路顺序抓取，不是同步画面",
                           {"age_s": age}))

    # 10) 深度
    depth_ok, depth, depth_message = _call(transport, "get_depth_image",
                                           {}, timeout_s=8.0)
    if depth_ok:
        items.append(_item("depth", "深度（RealSense）", "pass",
                           "深度帧可读", {"mean_m": depth.get("mean_m"),
                                           "valid_ratio": depth.get("valid_ratio")}))
    elif "real sense" in depth_message.lower() or "realsense" in depth_message.lower():
        items.append(_item("depth", "深度（RealSense）", "block",
                           "头部不是 D435i：深度工具已注册但无数据；登记为缺口，"
                           "三维目标在标定前不可执行"))
        recommendations.append("深度不可用：用 get_camera_image 做二维决策；"
                               "三维辅助定位需 RealSense 头部 + 标定")
    else:
        items.append(_item("depth", "深度（RealSense）", "degraded", depth_message))

    # 11) 状态查询延迟（判断轮询可行性）
    latencies = []
    for _ in range(5):
        started = time.time()
        ok, _data, _message = _call(transport, "get_status", timeout_s=5.0)
        if ok:
            latencies.append((time.time() - started) * 1000.0)
        else:
            break
    if len(latencies) < 3:
        items.append(_item("latency", "状态查询延迟", "degraded",
                           "get_status 多次失败，无法评估轮询"))
    else:
        latencies.sort()
        median = latencies[len(latencies) // 2]
        status_text = "pass" if median <= 100 else ("degraded" if median <= 300 else "block")
        items.append(_item("latency", "状态查询延迟", status_text,
                           f"get_status 中位延迟≈{median:.0f} ms（30 Hz 流不依赖客户端轮询）",
                           {"median_ms": round(median, 1)}))

    return _report(driver, cfg, ts, items, recommendations)


def _report(driver, config: dict, ts: int, items: list[dict],
            recommendations: list[str]) -> dict:
    summary = {key: sum(1 for item in items if item["status"] == key)
               for key in STATUS_ORDER}
    ok = summary["block"] == 0
    report = {
        "checked_at_ms": ts,
        "mode": getattr(driver, "mode", "unknown"),
        "ok": ok,
        "summary": summary,
        "items": items,
        "recommendations": recommendations,
        "read_only": True,
        "note": "只读探测：未调用 arm/move/gripper/stop；能力未验证前不要写进演示结论",
    }
    return report


def render_markdown(report: dict) -> str:
    lines = ["# 只读探测报告", ""]
    lines.append(f"- 时间：{report['checked_at_ms']} ms　模式：{report['mode']}　"
                 f"结论：{'可用（无阻塞项）' if report['ok'] else '有阻塞项'}")
    summary = report.get("summary", {})
    lines.append(f"- 统计：pass={summary.get('pass', 0)} "
                 f"degraded={summary.get('degraded', 0)} block={summary.get('block', 0)}")
    lines.append("")
    lines.append("| 检查项 | 状态 | 说明 |")
    lines.append("|---|---|---|")
    for item in report.get("items", []):
        lines.append(f"| {item['title']} | {item['status']} | {item['detail']} |")
    if report.get("recommendations"):
        lines.append("")
        lines.append("## 建议")
        lines.append("")
        for text in report["recommendations"]:
            lines.append(f"- {text}")
    lines.append("")
    lines.append("> 只读探测不改变能力字段；未验证项在真机记录前保持 false。")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="arm 之前的只读探测（不产生动作）")
    parser.add_argument("--mock", action="store_true",
                        help="用 mock 驱动演示（当前唯一无需网关的方式）")
    parser.add_argument("--config", default=None, help="mock 模式下的配置文件")
    parser.add_argument("--json", default=None, help="把报告写成 JSON 文件")
    parser.add_argument("--out", default=None, help="把 Markdown 报告写成文件")
    args = parser.parse_args(argv)

    if not args.mock:
        print("真机探测需要在 txc 注入 gateway 后调用 RobotAdapter.probe_readonly()；"
              "本 CLI 不自己管理地址/token。加 --mock 可先看报告格式。")
        return 2

    config_path = args.config or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "examples", "config.mock.json")
    with open(config_path, "r", encoding="utf-8") as handle:
        config = json.load(handle)
    config["mock"] = dict(config.get("mock") or {}, armed=False)
    clock = ManualClock()
    config["clock"] = clock
    driver = create_driver(config, clock)
    try:
        report = run_readonly_probe(driver, config, clock.now_ms())
    finally:
        driver.close()

    markdown = render_markdown(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        print(f"JSON 报告已写入 {args.json}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(markdown)
        print(f"Markdown 报告已写入 {args.out}")
    if not args.json and not args.out:
        print(markdown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
