"""给 Move 的 ik_query 加负载并量它自己的求解往返时间。

ik_query 是纯查询（服务注释：只解算、不下发、不改状态），所以能在不动机器人的
前提下压 Move 进程内的 pick_ik 路径。若某次 RTT 接近观测到的 330-380 ms 停摆量级，
就说明"同一回调组被长任务占住"这条解释成立。

用法: python3 qoder_ik_load.py <秒> <频率Hz> <left|right> <near|far>
"""
import json
import sys
import time

import rclpy
from rclpy.node import Node
from geometry_msgs.msg import Point, Quaternion
from move_msgs.srv import QueryIk

BASE = {'left': {'p': [0.2013, -0.2922, 0.5459],
                 'q': [0.8102, -0.0334, 0.0435, 0.5835]},
        'right': {'p': [-0.2067, -0.2953, 0.5877],
                  'q': [0.7198, -0.0001, -0.0081, 0.6941]}}


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 20.0
    hz = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
    arm = sys.argv[3] if len(sys.argv) > 3 else 'left'
    mode = sys.argv[4] if len(sys.argv) > 4 else 'near'
    rclpy.init()
    n = Node('qoder_ik_load')
    cli = n.create_client(QueryIk, '/lite_move_controller/ik_query')
    if not cli.wait_for_service(timeout_sec=5.0):
        print(json.dumps({'ev': 'error', 'msg': 'no ik_query service'}), flush=True)
        return
    b = BASE[arm]
    i = 0
    period = 1.0 / hz
    t_end = time.time() + dur
    rtts = []
    while time.time() < t_end and rclpy.ok():
        req = QueryIk.Request()
        req.arm = arm
        req.frame_id = 'world_root'
        dx, dy, dz = 0.02 * ((i % 5) - 2), 0.01 * ((i % 3) - 1), 0.02 * ((i % 7) - 3)
        if mode == 'far':
            dx, dy, dz = 0.9, 0.0, 0.0          # 明显够不着，逼求解器把尝试用满
        req.position = Point(x=b['p'][0] + dx, y=b['p'][1] + dy, z=b['p'][2] + dz)
        req.orientation = Quaternion(x=b['q'][0], y=b['q'][1],
                                    z=b['q'][2], w=b['q'][3])
        req.want_joints = False
        t0 = time.time()
        f = cli.call_async(req)
        while not f.done() and time.time() - t0 < 5.0:
            rclpy.spin_once(n, timeout_sec=0.005)
        rtt = (time.time() - t0) * 1000.0
        rtts.append(rtt)
        r = f.result() if f.done() else None
        print(json.dumps({'ev': 'ik', 'wall': round(t0, 6), 'i': i, 'mode': mode,
                          'rtt_ms': round(rtt, 2),
                          'ok': getattr(r, 'ok', None),
                          'status': getattr(r, 'ik_status_name', None),
                          'resid_mm': (round(getattr(r, 'position_residual_norm', 0)
                                             * 1000.0, 1) if r else None),
                          'sat': len(getattr(r, 'saturated_joints', []) or [])
                          if r else None,
                          'msg': (getattr(r, 'message', '') or '')[:60]
                          if r else 'timeout'},
                     ensure_ascii=False), flush=True)
        i += 1
        time.sleep(max(0.0, period - (time.time() - t0)))
    rt = sorted(rtts)
    if rt:
        print(json.dumps({'ev': 'summary', 'n': len(rt),
                          'min_ms': round(rt[0], 2),
                          'p50_ms': round(rt[len(rt) // 2], 2),
                          'p95_ms': round(rt[int(len(rt) * .95)], 2),
                          'max_ms': round(rt[-1], 2)}), flush=True)
    n.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
