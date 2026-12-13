#!/usr/bin/env python3
"""安全门（工作区入侵）—— 独立可运行入口，默认只判定、不发任何指令。

核心思路：**不是"视野里有人就停"，而是"机器人要经过的空间里有人才停"。**

三道门
    运动门  机器人确实要动/正在动（MCP get_status：armed、plan 进度）
    阶段门  当前处于取货/运送/放置这些"会动"的阶段
    走廊门  手是否落在**本阶段机器人要扫过的那条带**里
三者同时成立才算危险。访客站着指卡片（在访客区）永不触发；取件阶段判据反转，
只要求"机器人确实静止"。

阶段从哪来（C 方案）
    1. 优先：调度写入 --phase-file（可选接口，形如 {"phase":"HANDOVER","ttl_s":5}）
    2. 兜底：从 MCP get_status 快照推断（armed / planning / plan 进度）
    两条都不给也能跑，只是退化到 IDLE（不判入侵）。

用法
    # 离线回放：一批帧 + 一份状态快照
    python3 zhike/vision/guard.py --session s.json --frames 帧目录 --status status.json

    # 单帧试算（最常用）
    python3 zhike/vision/guard.py --session s.json --image now.jpg --status status.json

    # 调度驱动：他写阶段、我们写决策
    python3 zhike/vision/guard.py --session s.json --frames 帧目录 \\
        --status-cmd 'cat /tmp/mcp_status.json' \\
        --phase-file /tmp/guard_phase.json --decision-file /tmp/guard_decision.json

    # 自测（不需要相机、不需要图片、不需要机器人）
    python3 zhike/vision/guard.py --selfcheck

契约（schema = "guard/1"，每帧一个 JSON）
    {"ok": true, "schema": "guard/1", "ts": 1.7e9,
     "phase": "MOVING", "phase_source": "mcp|override|default",
     "gate": "CLEAR|CAUTION|BLOCK", "action": "none|slow|hold|disarm",
     "speed_scale": 1.0,
     "reason": "...",
     "evidence": {"n_hands": 1, "intrusion_frac": 0.08, "corridor": "CARRY",
                  "hand_box": [..], "robot_still": false},
     "counters": {"over": 3, "clear": 0, "cooldown_s": 0.0},
     "warnings": []}
    退出码：0 正常判定（gate 是 CLEAR 也一样）；2 参数/输入错误；3 依赖缺失。

安全红线（写在代码里，别改）
    - **永不调用 stop()**：它解除 armed，无刹车时关节因重力下垂（官方实测 ±1.5 rad）。
    - **默认不执行任何动作**：要真发指令必须显式给 --exec-cmd。
    - **看不见 ≠ 安全**：检测失败/读图失败一律 FAULT → BLOCK，不是 CLEAR。
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.dirname(os.path.dirname(HERE))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    from menu_locator import (          # noqa: E402
        DEFAULT_OCCLUSION, _IMPORT_ERROR, _load_downscaled, resolve_session_path,
    )
    from hand_vis import detect_np, _to_contract  # noqa: E402
except Exception as _exc:
    print(json.dumps({"ok": False, "schema": "guard/1",
                      "reason": f"无法加载视觉模块: {type(_exc).__name__}: {_exc}"},
                     ensure_ascii=False))
    raise SystemExit(3)

if _IMPORT_ERROR:
    print(json.dumps({"ok": False, "schema": "guard/1",
                      "reason": f"依赖缺失（{_IMPORT_ERROR}）。先跑 bash zhike/vision/setup_linux.sh"},
                     ensure_ascii=False))
    raise SystemExit(3)

SCHEMA = "guard/1"
ZONES_SCHEMA = "zones/1"

PHASES = ("IDLE", "PREFLIGHT", "MOVING", "HOLD", "HANDOVER", "FAULT")

DEFAULT_CFG = {
    "confirm_frames": 3,        # 连续越界多少帧才升级（10 Hz 下 0.3 s）
    "release_frames": 15,       # 连续离开多少帧才降级（1.5 s）
    "cooldown_s": 2.0,          # 一次 hold 后多久内不重复发
    "dwell_escalate_s": 3.0,    # 在走廊里驻留多久升到 disarm
    "caution_frac": 0.01,       # 手框与走廊的交集比例 ≥ 它 → CAUTION（下次降速）
    "block_frac": 0.03,         # ≥ 它 → 危险（连续 confirm_frames 帧后 BLOCK）
}


# --------------------------------------------------------------------------- 区域

def derive_zones(sess: dict | None, img_size: tuple[int, int]) -> dict:
    """从会话几何推出各阶段的走廊（归一化坐标，换分辨率不用改）。

    没会话时给一份"只保护画面中上带"的保守默认，保证模块能独立跑。
    """
    W, H = img_size

    def norm(b):
        return [round(b[0] / W, 4), round(b[1] / H, 4), round(b[2] / W, 4), round(b[3] / H, 4)]

    if not sess or not sess.get("ok") or not (sess.get("cards") or sess.get("slots")):
        return {"schema": ZONES_SCHEMA, "source": "default",
                "phases": {
                    "PICK":    {"corridor": [[0.0, 0.0, 1.0, 0.35]]},
                    "CARRY":   {"corridor": [[0.0, 0.30, 1.0, 0.62]]},
                    "PLACE":   {"corridor": [[0.0, 0.55, 1.0, 0.72]]},
                    "HANDOVER": {"allowed": [[0.0, 0.62, 1.0, 1.0]],
                                 "require_robot_still": True},
                },
                "cfg": dict(DEFAULT_CFG),
                "note": "没有会话几何，用保守默认分区"}

    cards = sess.get("cards") or []
    slots = sess.get("slots") or []
    card_top = min(c["bbox"][1] for c in cards) if cards else H * 0.35
    card_bot = max(c["bbox"][3] for c in cards) if cards else H * 0.48
    band_h = max(1.0, card_bot - card_top)

    if slots:
        sx0 = min(s["bbox"][0] for s in slots)
        sy0 = min(s["bbox"][1] for s in slots)
        sx1 = max(s["bbox"][2] for s in slots)
        sy1 = max(s["bbox"][3] for s in slots)
        place = norm([sx0, sy0, sx1, sy1])
    else:
        place = [0.05, round(min(0.95, (card_bot + band_h * 0.4) / H), 4),
                 0.95, round(min(0.99, (card_bot + band_h * 1.2) / H), 4)]

    # 机器人一侧（画面更上方）＝ 取货/运送；卡片带以下＝访客区
    pick = [0.0, 0.0, 1.0, round(max(0.02, (card_top - band_h * 0.9) / H), 4)]
    carry = [0.0, pick[3], 1.0, round(max(pick[3] + 0.02, card_top / H), 4)]
    handover_y = round(min(0.98, (card_bot + band_h * 0.15) / H), 4)
    return {"schema": ZONES_SCHEMA, "source": "derived-from-session",
            "phases": {
                "PICK":     {"corridor": [pick]},
                "CARRY":    {"corridor": [carry]},
                "PLACE":    {"corridor": [place]},
                "HANDOVER": {"allowed": [[0.0, handover_y, 1.0, 1.0],
                                         place],
                             "require_robot_still": True},
            },
            "cfg": dict(DEFAULT_CFG),
            "note": "走廊按卡片带/放物区推导；现场可换 --zones 覆盖"}


def _inter(a: list[float], b: list[float]) -> float:
    x0 = max(a[0], b[0]); y0 = max(a[1], b[1])
    x1 = min(a[2], b[2]); y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def _frac_inside(box: list[float], regions: list[list[float]]) -> float:
    """手框落在区域里的面积占手框面积的比例（0–1）。"""
    area = max(1e-9, (box[2] - box[0]) * (box[3] - box[1]))
    inside = 0.0
    for r in regions:
        inside += _inter(box, r)
    return min(1.0, inside / area)


def _to_norm_box(box: list[float], img_size: tuple[int, int]) -> list[float]:
    W, H = img_size
    return [box[0] / W, box[1] / H, box[2] / W, box[3] / H]


# --------------------------------------------------------------------------- 阶段推断

def infer_phase(status: dict | None, prev_status: dict | None) -> tuple[str, str, str]:
    """从 MCP get_status 快照推阶段。返回 (phase, source, note)。

    只读 get_status，不发任何指令；字段缺失就退化，不报错。
    """
    if not status:
        return "IDLE", "default", "没有机器人状态快照：退化到 IDLE（不判入侵）"
    payload = status.get("status", status)
    armed = bool(payload.get("armed"))
    planning = bool(payload.get("planning"))
    plan = payload.get("plan") or {}
    if isinstance(plan, dict):
        progress = plan.get("progress", plan.get("fraction", plan.get("elapsed")))
        finished = bool(plan.get("finished") or plan.get("done"))
    else:
        progress, finished = None, False

    if armed and planning:
        return "PREFLIGHT", "mcp", "planning=true：即将运动，先做前置检查"
    if armed:
        prev = (prev_status or {})
        prev_payload = prev.get("status", prev)
        prev_plan = prev_payload.get("plan") or {}
        prev_progress = prev_plan.get("progress", prev_plan.get("fraction",
                                        prev_plan.get("elapsed"))) if isinstance(prev_plan, dict) else None
        if progress is not None and prev_progress is not None and progress != prev_progress:
            return "MOVING", "mcp", "armed 且轨迹进度在变化"
        if progress is not None and prev_progress is None:
            return "MOVING", "mcp", "首次观测到未完成轨迹：按运动中处理（保守，宁可多拦一帧）"
        if plan and not finished and progress is None:
            return "MOVING", "mcp", "armed 且存在未完成轨迹（无进度字段，按运动中处理）"
        if plan and not finished:
            return "HOLD", "mcp", "armed 但进度未变：疑似冻结/到位"
        return "IDLE", "mcp", "armed 但没有活动轨迹"
    return "IDLE", "mcp", "未 armed：不判入侵（此时人才可以靠近）"


# --------------------------------------------------------------------------- 判定核心

class Guard:
    """带迟滞/冷却/驻留计数的判定器。纯逻辑，不碰文件、不碰网络。"""

    def __init__(self, zones: dict, cfg: dict | None = None):
        self.zones = zones
        self.cfg = {**DEFAULT_CFG, **(zones.get("cfg") or {}), **(cfg or {})}
        self.over = 0           # 连续越界帧数
        self.clear = 0          # 连续干净帧数
        self.last_hold_ts = 0.0
        self.block_since: float | None = None
        self.prev_status: dict | None = None
        self.last_gate = "CLEAR"

    # --- 阶段
    def resolve_phase(self, status: dict | None, override: dict | None,
                      now: float) -> tuple[str, str, str]:
        if override:
            ph = str(override.get("phase", "")).upper()
            ttl = float(override.get("ttl_s", 5.0))
            ts = float(override.get("ts", now))
            if ph in PHASES and (now - ts) <= ttl:
                return ph, "override", "调度指定的阶段"
        phase, source, note = infer_phase(status, self.prev_status)
        if status is not None:
            self.prev_status = status
        return phase, source, note

    # --- 主判定
    def evaluate(self, *, hand: dict | None, status: dict | None,
                 override: dict | None = None, img_size: tuple[int, int] = (0, 0),
                 ts: float | None = None) -> dict:
        now = time.time() if ts is None else ts
        phase, phase_source, phase_note = self.resolve_phase(status, override, now)
        warnings: list[str] = []
        payload = (status or {}).get("status", status) or {}
        robot_still = (not payload.get("armed")) and not (payload.get("plan") or {})
        evidence: dict = {"robot_still": bool(robot_still)}
        action, gate, speed, reason = "none", "CLEAR", 1.0, ""

        # 1) fail-safe：拿不到检测结果，绝不当作安全
        if hand is None or hand.get("ok") is False:
            self.over = self.over + 1
            return self._out(now, "FAULT", phase_source, "BLOCK", "hold", 1.0,
                             f"无法获得手部检测（{((hand or {}).get('reason') or '无输入')}）："
                             "看不见不等于安全，按危险处理",
                             {"robot_still": bool(robot_still)}, warnings)

        hands = hand.get("hands") or []
        evidence["n_hands"] = len(hands)

        # 2) 取件阶段：判据反转——只要机器人确实停稳，人就可以伸手
        if phase == "HANDOVER":
            conf = self.zones["phases"].get("HANDOVER") or {}
            if conf.get("require_robot_still", True) and not robot_still:
                gate, action, reason = "BLOCK", "hold", "取件阶段机器人未停稳，不允许人靠近"
            else:
                allowed = conf.get("allowed") or []
                worst = 0.0
                for h in hands:
                    box = _to_norm_box(h["bbox"], img_size) if img_size[0] else h["bbox"]
                    worst = max(worst, _frac_inside(box, allowed))
                evidence["in_handover_zone_frac"] = round(worst, 3)
                if hands and worst == 0.0:
                    gate, action, reason = "CAUTION", "none", "取件阶段但手不在取件区（可能伸向别处）"
                else:
                    reason = "取件阶段：机器人已静止，允许人伸手取件"
            return self._out(now, phase, phase_source, gate, action, speed, reason,
                             evidence, warnings)

        # 3) 不动（IDLE）：不判入侵
        if phase == "IDLE":
            self.over = 0
            self.clear += 1
            return self._out(now, phase, phase_source, "CLEAR", "none", 1.0,
                             phase_note or "机器人不动：不判入侵", evidence, warnings)

        # 4) PREFLIGHT / MOVING / HOLD：判"手是否落在本阶段走廊里"
        name = {"PREFLIGHT": "PICK", "MOVING": None, "HOLD": None}.get(phase)
        corridors = []
        corridor_name = name
        if phase == "PREFLIGHT":
            # 动之前同时看取货/运送/放置三带（保守）
            for key in ("PICK", "CARRY", "PLACE"):
                corridors += (self.zones["phases"].get(key) or {}).get("corridor") or []
            corridor_name = "ALL(preflight)"
        else:
            # 运动中：三段走廊都算（我们不知道当前走哪段，宁可保守）
            for key in ("PICK", "CARRY", "PLACE"):
                corridors += (self.zones["phases"].get(key) or {}).get("corridor") or []
            corridor_name = "ALL(moving)"

        worst, worst_box = 0.0, None
        for h in hands:
            box = _to_norm_box(h["bbox"], img_size) if img_size[0] else h["bbox"]
            f = _frac_inside(box, corridors)
            if f > worst:
                worst, worst_box = f, [round(v, 1) for v in h["bbox"]]
        evidence["intrusion_frac"] = round(worst, 3)
        evidence["corridor"] = corridor_name
        if worst_box:
            evidence["hand_box"] = worst_box

        if worst >= float(self.cfg["block_frac"]):
            self.over += 1
            self.clear = 0
            # 前置检查是"动之前"看的，一帧就够，不需要多帧确认
            need = 1 if phase == "PREFLIGHT" else int(self.cfg["confirm_frames"])
            if self.over >= need:
                dwell = 0.0 if self.block_since is None else now - self.block_since
                if self.block_since is None:
                    self.block_since = now
                if dwell >= float(self.cfg["dwell_escalate_s"]):
                    gate, action = "BLOCK", "disarm"
                    reason = (f"手在运动走廊内驻留 {dwell:.1f}s（交集 {worst:.1%}）："
                              "升级为交人处理，不自动恢复")
                elif now - self.last_hold_ts < float(self.cfg["cooldown_s"]):
                    gate, action = "BLOCK", "none"
                    reason = f"仍在冷却期（{now - self.last_hold_ts:.1f}s），保持 BLOCK 不重发指令"
                else:
                    gate, action = "BLOCK", "hold"
                    self.last_hold_ts = now
                    reason = (f"手进入运动走廊（交集 {worst:.1%} ≥ {self.cfg['block_frac']:.0%}，"
                              f"连续 {self.over} 帧）")
            else:
                gate, action = "CAUTION", "none"
                reason = f"疑似越界 {self.over}/{self.cfg['confirm_frames']} 帧，继续观察"
        else:
            self.over = 0
            self.clear += 1
            if self.last_gate == "BLOCK" and self.clear < int(self.cfg["release_frames"]):
                gate, action = "BLOCK", "none"
                reason = (f"已越界消失，但仍在释放迟滞里（{self.clear}/"
                          f"{self.cfg['release_frames']} 帧），不自动恢复")
            elif worst >= float(self.cfg["caution_frac"]):
                gate, action, speed = "CAUTION", "slow", 0.3
                reason = (f"手接近运动走廊（交集 {worst:.1%}）：下一次指令降速到 "
                          f"{speed}，当前动作不动")
                self.block_since = None
            else:
                gate, action = "CLEAR", "none"
                reason = "运动走廊干净"
                self.block_since = None

        return self._out(now, phase, phase_source, gate, action, speed, reason,
                         evidence, warnings)

    def _out(self, now, phase, phase_source, gate, action, speed, reason,
             evidence, warnings) -> dict:
        self.last_gate = gate
        return {"ok": True, "schema": SCHEMA, "ts": round(now, 3),
                "phase": phase, "phase_source": phase_source,
                "gate": gate, "action": action, "speed_scale": speed,
                "reason": reason, "evidence": evidence,
                "counters": {"over": self.over, "clear": self.clear,
                             "cooldown_s": round(max(0.0, now - self.last_hold_ts), 2)
                             if self.last_hold_ts else 0.0},
                "warnings": warnings}


# --------------------------------------------------------------------------- 自测

def selfcheck() -> int:
    """全部用注入的检测结果与状态快照验证逻辑，不需要相机/图片/机器人。"""
    img_size = (960, 540)
    zones = {"schema": ZONES_SCHEMA, "source": "selfcheck",
             "phases": {
                 "PICK":     {"corridor": [[0.0, 0.0, 1.0, 0.3]]},
                 "CARRY":    {"corridor": [[0.0, 0.28, 1.0, 0.55]]},
                 "PLACE":    {"corridor": [[0.0, 0.55, 1.0, 0.7]]},
                 "HANDOVER": {"allowed": [[0.0, 0.7, 1.0, 1.0]],
                              "require_robot_still": True},
             },
             "cfg": dict(DEFAULT_CFG)}

    def hand_at(box):
        return {"ok": True, "schema": "hand/1", "hands": [{"index": 0, "bbox": box}]}

    def px(x0, y0, x1, y1):   # 归一化 → 像素框
        return [x0 * img_size[0], y0 * img_size[1], x1 * img_size[0], y1 * img_size[1]]

    in_carry = hand_at(px(0.40, 0.35, 0.55, 0.50))     # 落在 CARRY 走廊里
    far_away = hand_at(px(0.40, 0.80, 0.55, 0.95))     # 访客区，安全
    in_handover = hand_at(px(0.40, 0.75, 0.55, 0.90))  # 取件区

    status_idle = {"status": {"armed": False}}
    status_moving = {"status": {"armed": True, "plan": {"progress": 0.5}}}
    status_moving2 = {"status": {"armed": True, "plan": {"progress": 0.7}}}
    status_planning = {"status": {"armed": True, "planning": True}}

    cases: list[tuple[str, bool, str]] = []

    g = Guard(zones)
    r = g.evaluate(hand=hand_at(px(0.4, 0.35, 0.55, 0.5)), status=status_idle,
                   img_size=img_size, ts=1000.0)
    cases.append(("IDLE + 手在走廊 → CLEAR（不动不判）", r["gate"] == "CLEAR", r["phase"]))

    g = Guard(zones)
    r = g.evaluate(hand=in_carry, status=status_planning, img_size=img_size, ts=1000.0)
    cases.append(("PREFLIGHT + 手在走廊 → BLOCK（动之前先看）",
                  r["gate"] == "BLOCK" and r["action"] == "hold", r["phase"]))

    g = Guard(zones)
    g.evaluate(hand=in_carry, status=status_moving, img_size=img_size, ts=1000.0)  # 建 prev
    r1 = g.evaluate(hand=in_carry, status=status_moving2, img_size=img_size, ts=1000.1)
    r2 = g.evaluate(hand=in_carry, status=status_moving2, img_size=img_size, ts=1000.2)
    cases.append(("MOVING 第 1 帧越界 → CAUTION（不立刻停）", r1["gate"] == "CAUTION", r1["reason"]))
    cases.append(("MOVING 连续 3 帧越界 → BLOCK + hold",
                  r2["gate"] == "BLOCK" and r2["action"] == "hold", f"over={r2['counters']['over']}"))

    g = Guard(zones)
    g.evaluate(hand=in_carry, status=status_moving, img_size=img_size, ts=2000.0)
    for i in range(3):          # 先打到 BLOCK
        rb = g.evaluate(hand=in_carry, status=status_moving2, img_size=img_size,
                        ts=2000.1 + i * 0.1)
    for i in range(3):          # 再让手离开，但不足以释放
        r = g.evaluate(hand=far_away, status=status_moving2, img_size=img_size,
                       ts=2001.0 + i * 0.1)
    cases.append(("BLOCK 后手刚离开 → 仍 BLOCK（不自动恢复）",
                  rb["gate"] == "BLOCK" and r["gate"] == "BLOCK",
                  f"clear={r['counters']['clear']}"))

    g = Guard(zones)
    g.evaluate(hand=in_carry, status=status_moving, img_size=img_size, ts=3000.0)
    for i in range(int(DEFAULT_CFG["release_frames"]) + 2):
        r = g.evaluate(hand=far_away, status=status_moving2, img_size=img_size, ts=3000.1 + i * 0.1)
    cases.append(("连续离开超过释放帧数 → CLEAR", r["gate"] == "CLEAR", r["reason"]))

    g = Guard(zones)
    r = g.evaluate(hand=in_handover, status=status_moving, img_size=img_size, ts=4000.0,
                   override={"phase": "HANDOVER", "ts": 4000.0, "ttl_s": 5})
    cases.append(("HANDOVER + 机器人仍在动 → BLOCK",
                  r["gate"] == "BLOCK" and r["phase"] == "HANDOVER", r["reason"]))

    g = Guard(zones)
    r = g.evaluate(hand=in_handover, status=status_idle, img_size=img_size, ts=5000.0,
                   override={"phase": "HANDOVER", "ts": 5000.0, "ttl_s": 5})
    cases.append(("HANDOVER + 已停稳 + 手在取件区 → CLEAR（判据反转）",
                  r["gate"] == "CLEAR" and r["phase_source"] == "override", r["reason"]))

    g = Guard(zones)
    r = g.evaluate(hand={"ok": False, "reason": "读图失败"}, status=status_idle,
                   img_size=img_size, ts=6000.0)
    cases.append(("检测失败 → FAULT + BLOCK（看不见≠安全）",
                  r["gate"] == "BLOCK" and r["phase"] == "FAULT", r["reason"][:30]))

    g = Guard(zones)
    g.evaluate(hand=in_carry, status=status_moving, img_size=img_size, ts=7000.0)
    r = None
    for i in range(40):     # 一直越界，跨过驻留阈值
        r = g.evaluate(hand=in_carry, status=status_moving2, img_size=img_size,
                       ts=7000.1 + i * 0.1)
        if r["action"] == "disarm":
            break
    cases.append(("驻留超过阈值 → 升级 disarm",
                  r is not None and r["action"] == "disarm", r["reason"][:30] if r else ""))

    fails = 0
    print(f"安全门逻辑自测（{len(cases)} 项，全部注入数据，不碰相机/机器人）")
    for name, ok, extra in cases:
        if not ok:
            fails += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<40s} {extra}")
    print(f"\n自测结果：{'全部通过' if fails == 0 else f'{fails} 项失败'}")
    return 0 if fails == 0 else 1


# --------------------------------------------------------------------------- CLI

def _load_status(args) -> dict | None:
    if args.status_cmd:
        try:
            out = subprocess.run(args.status_cmd, shell=True, capture_output=True,
                                 text=True, timeout=5)
            return json.loads(out.stdout) if out.stdout.strip() else None
        except Exception:
            return None
    if args.status:
        try:
            with open(args.status, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    return None


def _load_phase(args) -> dict | None:
    if not args.phase_file or not os.path.isfile(args.phase_file):
        return None
    try:
        with open(args.phase_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("ts", os.path.getmtime(args.phase_file))
        return data
    except Exception:
        return None


def _write_decision(path: str, payload: dict) -> None:
    """原子写：先写临时文件再改名，调度侧不会读到半截 JSON。"""
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(description="安全门（工作区入侵）—— 独立入口，默认不发指令")
    ap.add_argument("--image", help="单帧图片")
    ap.add_argument("--frames", help="帧目录（离线回放，按文件名排序）")
    ap.add_argument("--session", help="会话配置（推走廊）；也可用 --zones")
    ap.add_argument("--zones", help="zones.json（阶段 → 走廊），优先于 --session")
    ap.add_argument("--status", help="MCP get_status 的 JSON 快照")
    ap.add_argument("--status-cmd", help="每次判定前执行该命令取状态（stdout 为 JSON）")
    ap.add_argument("--phase-file", help="调度写阶段覆盖的文件（C 方案接口）")
    ap.add_argument("--decision-file", help="把每帧判定原子写到该文件，供调度轮询")
    ap.add_argument("--exec-cmd", help="判定为 hold/disarm 时要执行的外部命令（默认不执行）")
    ap.add_argument("--compact", action="store_true", help="单行 JSON")
    ap.add_argument("--max-width", type=int, default=0)
    ap.add_argument("--confirm-frames", type=int, default=None,
                    help="连续越界多少帧才 BLOCK（默认 3）；单张图调试时可设 1")
    ap.add_argument("--release-frames", type=int, default=None,
                    help="连续离开多少帧才降级（默认 15）")
    ap.add_argument("--cooldown-s", type=float, default=None, help="hold 冷却秒数（默认 2.0）")
    ap.add_argument("--selfcheck", action="store_true", help="自测，不需要任何数据")
    a = ap.parse_args(argv)

    if a.selfcheck:
        return selfcheck()
    if not a.image and not a.frames:
        ap.error("至少给 --image 或 --frames（或用 --selfcheck）")

    # 区域
    zones = None
    if a.zones:
        try:
            with open(a.zones, "r", encoding="utf-8") as f:
                zones = json.load(f)
        except Exception as e:
            print(json.dumps({"ok": False, "schema": SCHEMA, "reason": f"zones 读取失败: {e}"},
                             ensure_ascii=False))
            return 2
    if zones is None:
        sess = None
        if a.session:
            try:
                with open(a.session, "r", encoding="utf-8") as f:
                    sess = json.load(f)
                if sess.get("blank_image"):
                    sess["blank_image"] = resolve_session_path(sess["blank_image"])
            except Exception as e:
                print(json.dumps({"ok": False, "schema": SCHEMA,
                                  "reason": f"会话读取失败: {e}"}, ensure_ascii=False))
                return 2
        zones = None    # 先留空，等第一帧拿到尺寸再推

    paths = [a.image] if a.image else sorted(
        glob.glob(os.path.join(a.frames, "*.jpg")) + glob.glob(os.path.join(a.frames, "*.png")))
    if not paths:
        print(json.dumps({"ok": False, "schema": SCHEMA, "reason": "没有找到图片"},
                         ensure_ascii=False))
        return 2

    cfg_override = {k: v for k, v in (("confirm_frames", a.confirm_frames),
                                      ("release_frames", a.release_frames),
                                      ("cooldown_s", a.cooldown_s)) if v is not None}
    # zones 由 --zones 给出时立刻建；否则等第一帧拿到尺寸再推。
    # 注意：整个回放共用同一个 Guard 实例，否则每帧都会把 over/clear 计数清零。
    guard = Guard(zones, cfg_override or None) if zones else None
    rc = 0
    for path in paths:
        status = _load_status(a)
        override = _load_phase(a)
        try:
            pil, img = _load_downscaled(path, int(a.max_width or DEFAULT_OCCLUSION["max_width"]))
        except Exception as e:
            out = {"ok": False, "schema": SCHEMA, "gate": "BLOCK", "action": "hold",
                   "reason": f"读图失败: {e}", "image": os.path.abspath(path)}
        else:
            h, w = img.shape[:2]
            if guard is None:
                sess = None
                if a.session:
                    with open(a.session, "r", encoding="utf-8") as f:
                        sess = json.load(f)
                guard = Guard(derive_zones(sess, (w, h)), cfg_override or None)
            try:
                det = detect_np(img, conf=float(DEFAULT_OCCLUSION.get("mp_min_conf", 0.10)))
                hand = _to_contract(det, h, w)
            except Exception as e:
                hand = {"ok": False, "reason": f"{type(e).__name__}: {e}"}
            out = guard.evaluate(hand=hand, status=status, override=override,
                                 img_size=(w, h))
            out["image"] = os.path.abspath(path)
            out["zones_source"] = guard.zones.get("source")

        if a.decision_file:
            try:
                _write_decision(a.decision_file, out)
            except Exception as e:
                out.setdefault("warnings", []).append(f"决策文件写入失败: {e}")
        if a.exec_cmd and out.get("action") in ("hold", "disarm"):
            try:
                subprocess.run(a.exec_cmd, shell=True, timeout=5,
                               env={**os.environ, "GUARD_GATE": str(out.get("gate")),
                                    "GUARD_ACTION": str(out.get("action")),
                                    "GUARD_PHASE": str(out.get("phase"))})
            except Exception as e:
                out.setdefault("warnings", []).append(f"exec 失败: {e}")
        print(json.dumps(out, ensure_ascii=False,
                         separators=(",", ":") if a.compact else None,
                         indent=None if a.compact else 2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
