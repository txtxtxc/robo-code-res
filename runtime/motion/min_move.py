"""真机最小化验证：硬闸门 + 单步执行 + 每步反馈核对。一次性脚本，不入库。

安全设计（对应 QODER-AGENT.md §5 与 lite_move_controller 文档）：
  * 工具白名单：只有列出的 11 个能发出去，其余本地拒绝；
  * speed_scale 一律夹到 ≤ 0.10，单关节 |Δ| 夹到 ≤ 0.65 rad，且只允许 14 个臂关节；
  * 移动前置条件：Move 在 STANDBY/RUNNING、armed=true、/joint_states age_s ≤ 0.2；
  * 任一步非 ok 立刻退出（不重试、不绕过），保持 Move 的 100 Hz 目标流不动；
  * 暂停用 hold()，不用 stop()——stop 会切断下发，无制动臂会在自重下沉。
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import time

REPO = pathlib.Path("/home/txc/Documents/Qoder/2026-12-11/e862a34d/robo-code-res-ctl")
sys.path.insert(0, str(REPO))
from zhike.infrastructure.mcp_gateway import McpGateway  # noqa: E402

URL = "http://127.0.0.1:8765/mcp"
LOG = pathlib.Path("/home/txc/lite-community/.work/qoder_min_move.jsonl")
FRAME = REPO / "runtime" / "motion" / "frame.jpg"

ALLOW = {"capabilities", "get_status", "get_joint_state", "get_ee_state",
         "get_gripper_state", "get_camera_image", "arm", "disarm", "hold", "stop",
         "move_joints_linear"}
ARM_JOINTS = {f"{side}_{j}" for side in ("left", "right") for j in
              ("shoulder_pitch", "shoulder_roll", "shoulder_yaw", "elbow_pitch",
               "wrist_yaw", "wrist_roll", "wrist_pitch")}
MAX_SPEED = 0.10
MAX_DELTA = 0.65
MAX_AGE = 0.2


class Bot:
    def __init__(self):
        self.gw = McpGateway(url=URL, timeout_s=15.0)

    def call(self, name, args=None):
        if name not in ALLOW:
            raise SystemExit(f"本地拒绝：{name} 不在白名单")
        payload = self.gw.call_tool(name, dict(args or {}))
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.strftime("%H:%M:%S"), "tool": name,
                                 "args": args, "ok": payload.get("ok"),
                                 "error": payload.get("error")}, ensure_ascii=False) + "\n")
        return payload

    def must(self, name, args=None):
        payload = self.call(name, args)
        if not payload.get("ok"):
            err = payload.get("error") or {}
            raise SystemExit(f"{name} 失败：{err.get('kind')} {err.get('message')}")
        return payload.get("data") or {}

    # ------------------------------------------------------------ 只读基线
    def joints(self):
        d = self.must("get_joint_state")
        return dict(zip(d.get("names") or [], d.get("positions") or [])), d.get("age_s")

    def status(self):
        return (self.must("get_status") or {}).get("status") or {}

    def bridge_state(self):
        """桥自己的仲裁状态——Move 自称 authorized=true 不算数。

        SourceStatus 的字段注释写死了规则：**只有 ACTIVE(1) 才"命令被转发到驱动"**；
        SAFE_HOLD(3)/IDLE(0)/PREEMPTING(2)/FAULT(4) 下 Move 发得再欢也是丢帧。
        P1/P2 两次"ok=true 但臂不动"就是只查了 Move 的 downstream 视图造成的。
        """
        import subprocess
        env = dict(os.environ)
        try:
            out = subprocess.run(
                ["ros2", "topic", "echo", "/lite_bridge/source_status", "--once"],
                capture_output=True, text=True, timeout=25, env=env).stdout
        except Exception as exc:  # noqa: BLE001
            return {"state_name": f"读取失败 {type(exc).__name__}", "active_source": ""}
        d = {}
        for line in out.splitlines():
            if ": " in line:
                k, v = line.split(": ", 1)
                d.setdefault(k.strip(), v.strip())
        return {"state_name": d.get("state_name", "?"),
                "active_source": d.get("active_source", "").strip("'"),
                "ms_since_last": d.get("ms_since_last", ""),
                "rejected": d.get("rejected_commands", "")}

    def precheck(self):
        pos, age = self.joints()
        st = self.status()
        armed = st.get("armed")
        print(f"  armed={armed} stopped={st.get('stopped')} mode={st.get('mode')} "
              f"joint_age_s={age} joints={len(pos)}")
        print(f"  counters={st.get('counters')}")
        print(f"  downstream={st.get('downstream')} planner={(st.get('planner') or {}).get('state')}")
        if age is None or float(age) > MAX_AGE:
            raise SystemExit(f"反馈不新鲜（age_s={age} > {MAX_AGE}），不动")
        if not armed:
            raise SystemExit("armed=false —— 先跑 arm 子命令（需要现场确认）")
        # P1 空放的教训：STANDBY 是"就绪但未接管"，指令会被接收但臂不动。
        ds = st.get("downstream") or {}
        if ds.get("state") != "RUNNING" or not ds.get("authorized"):
            raise SystemExit(f"Move 未接管（state={ds.get('state')} "
                             f"authorized={ds.get('authorized')}）—— 先 ~/enable，别发指令")
        bs = self.bridge_state()
        print(f"  bridge: state={bs['state_name']} active={bs['active_source']!r} "
              f"ms_since_last={bs['ms_since_last']} rejected={bs['rejected']}")
        if bs["state_name"] != "ACTIVE" or bs["active_source"] != "lite_move_controller":
            raise SystemExit(f"桥未转发（state={bs['state_name']} "
                             f"active={bs['active_source']!r}）—— 只有 ACTIVE 才转发到驱动，别发指令")
        return pos, st

    # ------------------------------------------------------------ 单步运动
    def move(self, named, speed=MAX_SPEED, timeout=60.0, tol=0.02):
        pos, _ = self.precheck()
        target = {}
        for name, value in named.items():
            if name not in ARM_JOINTS:
                raise SystemExit(f"本地拒绝：{name} 不是 14 个臂关节之一")
            delta = float(value) - float(pos[name])
            if abs(delta) > MAX_DELTA:
                raise SystemExit(f"本地拒绝：{name} Δ={delta:+.3f} rad 超过 {MAX_DELTA}")
            target[name] = (pos[name], float(value), delta)
            print(f"  {name:22s} {pos[name]:+.4f} -> {float(value):+.4f}  "
                  f"Δ={delta:+.4f} rad ({delta * 57.3:+.1f}°)")
        speed = min(float(speed), MAX_SPEED)
        print(f"  speed_scale={speed}（上限 {MAX_SPEED}）")
        if os.environ.get("GO") != "1":
            raise SystemExit("未设 GO=1，只打印不执行")
        t0 = time.time()
        out = self.must("move_joints_linear", {"named": {k: v[1] for k, v in target.items()},
                                               "speed_scale": speed})
        print(f"  submit -> {json.dumps(out, ensure_ascii=False)[:200]}")
        self.wait(t0, target, timeout=timeout, tol=tol, baseline=pos)
        pos2, age2 = self.joints()
        for name, (_a, want, _d) in target.items():
            err = pos2[name] - want
            flag = "OK " if abs(err) < 0.05 else "!! "
            print(f"  {flag}{name:22s} 目标 {want:+.4f} 实测 {pos2[name]:+.4f} "
                  f"残差 {err:+.4f} rad ({err * 57.3:+.1f}°)")
        print(f"  age_s={age2} 用时 {time.time() - t0:.1f}s")

    def wait(self, t0, target=None, timeout=60.0, tol=0.02, baseline=None):
        """走 /lite_move_controller/status：关节直通没有 plan 对象，只能按实测位判定。

        FAULT / authorized=false 立刻退出；到位判据是 14 个目标关节全部进 tol。
        """
        wants = {k: v[1] for k, v in (target or {}).items()}
        while time.time() - t0 < timeout:
            st = self.status()
            ds = st.get("downstream") or {}
            state = ds.get("state")
            pos, age = self.joints()
            resid = {k: abs(pos[k] - wants[k]) for k in wants if k in pos}
            worst = max(resid.values()) if resid else None
            frames = (ds.get("counters") or {}).get("frames_published")
            print(f"    move_state={state} authorized={ds.get('authorized')} "
                  f"active={ds.get('active_source')} frames={frames} "
                  f"worst_resid={worst} age_s={age}", flush=True)
            if age is None or float(age) > MAX_AGE:
                raise SystemExit(f"运动中反馈失鲜（age_s={age} > {MAX_AGE}），停")
            if baseline:
                others = {k: abs(pos[k] - v) for k, v in baseline.items()
                          if k in ARM_JOINTS and k not in wants and k in pos}
                if others and max(others.values()) > 0.02:
                    name = max(others, key=others.get)
                    raise SystemExit(f"非目标关节异常位移：{name} Δ={others[name]:+.4f} rad，停")
                for name, (start, want, delta) in (target or {}).items():
                    value = pos[name]
                    if (delta > 0 and (value < start - 0.005 or value > want + 0.01)) or \
                       (delta < 0 and (value > start + 0.005 or value < want - 0.01)):
                        raise SystemExit(f"目标关节反向或超调：{name} 实测 {value:+.4f}，停")
            if state == "FAULT":
                raise SystemExit(f"Move FAULT，停：{st.get('last_plan_error')}")
            if not ds.get("authorized"):
                raise SystemExit("Move 失去仲裁授权，停")
            if worst is not None and worst <= tol:
                return
            time.sleep(0.2)
        raise SystemExit(f"超过 {timeout}s 未进入 {tol} rad，停在这里并汇报")

    def close(self):
        try:
            self.gw.close()
        except Exception:  # noqa: BLE001
            pass


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "base"
    bot = Bot()
    try:
        if cmd == "base":
            caps = bot.must("capabilities")
            print("capabilities:", json.dumps(caps, ensure_ascii=False)[:600])
            st = bot.status()
            print("status:", {k: st.get(k) for k in ("armed", "stopped", "mode", "interfaces")})
            print("limits:", st.get("limits"))
            pos, age = bot.joints()
            print(f"joints age_s={age}")
            for k in sorted(pos):
                print(f"  {k:22s} {pos[k]:+.4f}")
            cam = bot.call("get_camera_image")
            imgs = cam.get("images") or []
            if imgs and imgs[0].get("data"):
                import base64
                FRAME.parent.mkdir(parents=True, exist_ok=True)
                FRAME.write_bytes(base64.b64decode(imgs[0]["data"]))
                print("frame ->", FRAME)
        elif cmd == "arm":
            out = bot.call("arm", {"confirm": True})
            print("arm:", json.dumps(out.get("data") or out.get("error"), ensure_ascii=False))
            print("status:", {k: bot.status().get(k) for k in ("armed", "stopped", "mode")})
        elif cmd == "status":
            st = bot.status()
            print(json.dumps({k: st.get(k) for k in ("armed", "stopped", "mode", "plan",
                                                    "planning", "counters", "downstream",
                                                    "last_plan_error")}, ensure_ascii=False))
        elif cmd == "move":
            named = {}
            for pair in sys.argv[2:]:
                if pair.startswith("speed="):
                    continue
                key, value = pair.split("=")
                named[key] = float(value)
            speed = next((float(a.split("=")[1]) for a in sys.argv[2:]
                          if a.startswith("speed=")), MAX_SPEED)
            bot.move(named, speed)
        elif cmd == "hold":
            print("hold:", bot.must("hold"))
        elif cmd == "stop":
            print("stop:", bot.must("stop"))
        else:
            raise SystemExit(f"未知子命令 {cmd}")
    finally:
        bot.close()


if __name__ == "__main__":
    main()
