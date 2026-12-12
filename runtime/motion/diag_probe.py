"""只读诊断探针：/joint_states 流、桥仲裁、Move 状态、MCP 反馈一致性。

不发 arm、不发运动、不改任何参数；只做订阅 + 只读 get_joint_state。
写这个脚本的原因：`ros2 topic hz` 在"没流量"和"探针自己失败"两种情况下都只打印空，
之前把 /lite_bridge/motion_command 判成"无发布"就是被它误导的。

用法：python3 runtime/motion/diag_probe.py [秒数，默认 30]
"""

from __future__ import annotations

import math
import pathlib
import sys
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

import rclpy  # noqa: E402
from rclpy.node import Node  # noqa: E402
from sensor_msgs.msg import JointState  # noqa: E402
from move_msgs.msg import MoveStatus  # noqa: E402
from robstride_msgs.msg import SourceStatus  # noqa: E402

ARM = [f"{s}_{j}" for s in ("left", "right") for j in
       ("shoulder_pitch", "shoulder_roll", "shoulder_yaw", "elbow_pitch",
        "wrist_yaw", "wrist_roll", "wrist_pitch")]


class Probe(Node):
    def __init__(self):
        super().__init__("qoder_diag_probe")
        self.js = []          # (monotonic, stamp_ns, names_len, {name: pos})
        self.bridge = []      # (monotonic, active_source, state_name, source_states, ms_since_last, rejected)
        self.move = []        # (monotonic, state_name, bridge_authorized, bridge_active_source)
        self.create_subscription(JointState, "/joint_states", self.on_js, 50)
        self.create_subscription(SourceStatus, "/lite_bridge/source_status", self.on_bs, 10)
        self.create_subscription(MoveStatus, "/lite_move_controller/status", self.on_ms, 10)

    def on_js(self, m):
        pos = dict(zip(m.name, m.position))
        ns = m.header.stamp.sec * 10**9 + m.header.stamp.nanosec
        self.js.append((time.monotonic(), ns, len(m.name), pos))

    def on_bs(self, m):
        self.bridge.append((time.monotonic(), m.active_source, m.state_name,
                           list(m.source_state_names), list(m.ms_since_last),
                           m.rejected_commands))

    def on_ms(self, m):
        self.move.append((time.monotonic(), m.state_name, m.bridge_authorized,
                         m.bridge_active_source))


def pct(vals, q):
    if not vals:
        return float("nan")
    s = sorted(vals)
    return s[min(len(s) - 1, int(len(s) * q))]


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 30.0
    rclpy.init()
    p = Probe()
    t0 = time.monotonic()
    while time.monotonic() - t0 < dur:
        rclpy.spin_once(p, timeout_sec=0.05)

    # ---- /joint_states
    gaps = [p.js[i][0] - p.js[i - 1][0] for i in range(1, len(p.js))]
    stamp_gaps = [(p.js[i][1] - p.js[i - 1][1]) / 1e6 for i in range(1, len(p.js))]
    bad_len = [n for (_t, _s, n, _v) in p.js if n != 16]
    nan = sum(1 for (_t, _s, _n, v) in p.js for x in v.values() if isinstance(x, float) and math.isnan(x))
    zero_elbow = sum(1 for (_t, _s, _n, v) in p.js if abs(v.get("left_elbow_pitch", 1.0)) < 1e-9)
    print(f"[/joint_states] n={len(p.js)} over {dur:.0f}s rate={len(p.js)/dur:.1f} Hz")
    if gaps:
        print(f"  gap ms  p50={pct(gaps,0.5)*1e3:.1f} p95={pct(gaps,0.95)*1e3:.1f} "
              f"p99={pct(gaps,0.99)*1e3:.1f} max={max(gaps)*1e3:.1f} "
              f">100ms={sum(1 for g in gaps if g>0.1)} >200ms={sum(1 for g in gaps if g>0.2)}")
        print(f"  话题内时间戳间隔 max={max(stamp_gaps):.1f} ms（>200 即 Move 会判失鲜）")
    print(f"  names!=16 的帧：{len(bad_len)}  NaN：{nan}  left_elbow 恰好 0.0 的帧：{zero_elbow}")
    if p.js:
        v = p.js[-1][3]
        print("  末帧：" + " ".join(f"{k.split('_')[0][0]}{k.split('_')[1][:4]}={v.get(k,float('nan')):+.3f}"
                                   for k in ARM[:4] + ARM[7:11]))

    # ---- 桥仲裁
    print(f"[/lite_bridge/source_status] n={len(p.bridge)} rate={len(p.bridge)/dur:.1f} Hz")
    if p.bridge:
        act = [b for b in p.bridge if b[1] == "lite_move_controller"]
        rej0, rej1 = p.bridge[0][5], p.bridge[-1][5]
        print(f"  active_source=lite_move_controller 的帧：{len(act)}/{len(p.bridge)}")
        print(f"  末帧 state={p.bridge[-1][2]} src_states={p.bridge[-1][3]} "
              f"ms_since_last={[round(x) for x in p.bridge[-1][4]]}")
        print(f"  rejected_commands {rej0} -> {rej1}（本次窗口增量 {rej1-rej0}）")

    # ---- Move
    print(f"[/lite_move_controller/status] n={len(p.move)} rate={len(p.move)/dur:.1f} Hz")
    if p.move:
        st = {}
        for m in p.move:
            st[m[1]] = st.get(m[1], 0) + 1
        print(f"  状态分布 {st}  末帧 authorized={p.move[-1][2]} active={p.move[-1][3]!r}")

    # ---- MCP 反馈 vs 原始话题
    try:
        from zhike.infrastructure.mcp_gateway import McpGateway
        g = McpGateway(url="http://127.0.0.1:8765/mcp", timeout_s=10.0)
        worst = (0.0, None)
        miss = 0
        for _ in range(6):
            d = g.call_tool("get_joint_state", {}).get("data") or {}
            pos = dict(zip(d.get("names") or [], d.get("positions") or []))
            raw = p.js[-1][3]
            for k in ARM:
                if k not in pos:
                    miss += 1
                    continue
                if k in raw:
                    e = abs(float(pos[k]) - float(raw[k]))
                    if e > worst[0]:
                        worst = (e, k)
            time.sleep(0.2)
        g.close()
        print(f"[MCP get_joint_state vs raw] 最大偏差 {worst[0]*57.3:.2f}° @ {worst[1]}"
              f"（同一瞬间差是正常延迟；>5° 说明网关取到的不是同一帧）  缺关节次数 {miss}")
    except Exception as exc:  # noqa: BLE001
        print(f"[MCP 对照] 失败：{type(exc).__name__}: {exc}")

    p.destroy_node()
    rclpy.shutdown()


if __name__ == "__main__":
    main()
