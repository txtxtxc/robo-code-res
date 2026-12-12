"""Move 停摆取证（只用语义确定的量）。

每 25 ms 采一行：
  cpu_inc   : Move 全进程 utime+stime 增量  -> 这段时间它到底有没有在跑
  n_run     : 处于 R 的线程数               -> >0 且 cpu_inc~0 就是被抢占（就绪却没 CPU）
  n_sleep   : 处于 S 的线程数               -> 全 S 且 cpu_inc~0 就是阻塞在等待点
  status_gap: 外部收到 Move 状态帧的间隔
  frames    : Move 自报 frames_published（100 Hz 计数器）

判读：
  A status_gap 大 + cpu_inc 大          -> 有回调长时间占住进程（同回调组被独占）
  B status_gap 大 + cpu_inc~0 + 全 S     -> 阻塞在同步调用/锁
  C status_gap 大 + cpu_inc~0 + n_run>0  -> 调度饿死
用法: python3 qoder_move_tick_watch.py <秒> [move_pid]
"""
import json
import os
import sys
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from move_msgs.msg import MoveStatus
from sensor_msgs.msg import JointState

CLK = os.sysconf('SC_CLK_TCK')


def rd(p, d=''):
    try:
        with open(p) as f:
            return f.read().strip()
    except OSError:
        return d


def find_move_pid():
    want = 'move_controller_node'
    for d in os.listdir('/proc'):
        if not d.isdigit():
            continue
        c = rd(f'/proc/{d}/comm')
        # comm is truncated to 15 chars: move_controller_node -> move_controller
        if c and (c == want or want.startswith(c)):
            with open(f'/proc/{d}/cmdline', 'rb') as f:
                if b'move_controller_node' in f.read():
                    return int(d)
    return None


def thread_map(pid):
    """tid -> (state, run_ms); also aggregate run_ms and R/S counts."""
    out = {}
    total = 0.0
    n_run = n_sleep = 0
    try:
        tids = os.listdir(f'/proc/{pid}/task')
    except OSError:
        return out, 0.0, 0, 0
    for t in tids:
        s = rd(f'/proc/{pid}/task/{t}/stat')
        if ') ' not in s:
            continue
        state = s.split(') ', 1)[1].split()[0]
        ss = rd(f'/proc/{pid}/task/{t}/schedstat').split()
        rt = int(ss[0]) if ss and ss[0].isdigit() else 0
        total += rt / 1e6
        out[int(t)] = (state, rt / 1e6)
        if state == 'R':
            n_run += 1
        elif state == 'S':
            n_sleep += 1
    return out, total, n_run, n_sleep


class Watch(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        rclpy.init()
        self.n = Node('qoder_move_tick_watch')
        self.last_status = None
        self.last_js = None
        self.status = {}
        self.max_js_gap = 0.0
        self.js_n = 0
        self.n.create_subscription(
            MoveStatus, '/lite_move_controller/status', self.on_status,
            QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
        self.n.create_subscription(
            JointState, '/joint_states', self.on_js,
            QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT))

    def on_status(self, m):
        t = time.time()
        gap = t - self.last_status if self.last_status else 0.0
        self.last_status = t
        self.status = {'wall': round(t, 6), 'gap_s': round(gap, 4),
                       'state': int(m.state), 'name': m.state_name,
                       'detail': m.state_detail, 'auth': bool(m.bridge_authorized),
                       'frames': int(m.frames_published)}
        if gap > 0.15:
            print(json.dumps({'ev': 'STATUS_STALL', **self.status},
                             ensure_ascii=False), flush=True)

    def on_js(self, m):
        t = time.time()
        if self.last_js:
            g = t - self.last_js
            self.js_n += 1
            self.max_js_gap = max(self.max_js_gap, g)
            if g > 0.030:
                print(json.dumps({'ev': 'JS_STALL', 'wall': round(t, 6),
                                  'gap_s': round(g, 4)}), flush=True)
        self.last_js = t

    def run(self):
        while rclpy.ok():
            rclpy.spin_once(self.n, timeout_sec=0.01)


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 120.0
    pid = int(sys.argv[2]) if len(sys.argv) > 2 else find_move_pid()
    if not pid:
        print(json.dumps({'ev': 'error', 'msg': 'move_controller_node not found'}),
              flush=True)
        return
    w = Watch()
    w.start()
    print(json.dumps({'ev': 'begin', 'wall': round(time.time(), 6), 'pid': pid,
                      'dur': dur}), flush=True)
    t_end = time.time() + dur
    prev_total = None
    prev_threads = {}
    prev_t = None
    worst_gap = 0.0
    while time.time() < t_end:
        t0 = time.time()
        win = round(t0 - prev_t, 4) if prev_t else None
        tm, total, n_run, n_sleep = thread_map(pid)
        g = w.status.get('gap_s') or 0.0
        worst_gap = max(worst_gap, g)
        row = {'ev': 'proc', 'wall': round(t0, 6), 'win_s': win, 'pid': pid,
               'threads': len(tm), 'n_run': n_run, 'n_sleep': n_sleep,
               'st_gap': w.status.get('gap_s'), 'frames': w.status.get('frames'),
               'state': w.status.get('name')}
        if prev_total is not None:
            row['cpu_inc'] = round(total - prev_total, 2)
            best = (0.0, None)
            for tid, (st, rt) in tm.items():
                p = prev_threads.get(tid)
                if p is not None and rt - p[1] > best[0]:
                    best = (rt - p[1], tid)
            if best[1] is not None:
                row['top_tid'] = best[1]
                row['top_ms'] = round(best[0], 2)
                row['top_state'] = tm[best[1]][0]
        prev_total = total
        prev_threads = tm
        if (row.get('cpu_inc') or 0) > 5 or n_run > 0 or g > 0.15:
            print(json.dumps(row, ensure_ascii=False), flush=True)
        prev_t = t0
        time.sleep(max(0.0, 0.025 - (time.time() - t0)))
    print(json.dumps({'ev': 'end', 'wall': round(time.time(), 6),
                      'js_frames': w.js_n, 'js_max_gap_s': round(w.max_js_gap, 4),
                      'status_max_gap_s': round(worst_gap, 4)}), flush=True)


if __name__ == '__main__':
    main()
