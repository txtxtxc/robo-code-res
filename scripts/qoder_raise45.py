"""两只手向前抬 45 度：官方 joint_target 通道（MoveTargetArray / TARGET_JOINTS）。

与官方 run_circle_square 的预摆位同一条通道：只发 /lite_move_controller/joint_target，
起点取实测关节角，仅 shoulder_pitch 线性+缓入缓出抬到 +45 deg，其余 6 个关节保持实测值。
安全：Move 进 FAULT / 反馈失鲜 / 起点被人为改动 -> 立刻停发并退出非 0。
不夹爪（MoveTarget.gripper 已废弃，被运控层忽略），不改任何参数文件。

用法: python3 qoder_raise45.py [deg] [duration_s]
"""
import json
import math
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy

from move_msgs.msg import MoveTarget, MoveTargetArray
from sensor_msgs.msg import JointState

JOINTS = {
    'left': ['left_shoulder_pitch', 'left_shoulder_roll', 'left_shoulder_yaw',
             'left_elbow_pitch', 'left_wrist_yaw', 'left_wrist_roll', 'left_wrist_pitch'],
    'right': ['right_shoulder_pitch', 'right_shoulder_roll', 'right_shoulder_yaw',
              'right_elbow_pitch', 'right_wrist_yaw', 'right_wrist_roll', 'right_wrist_pitch'],
}
RATE = 50.0
PITCH_INDEX = 0


class Raise(Node):
    def __init__(self):
        super().__init__('qoder_raise45')
        self.js = None
        self.js_t = 0.0
        self.state_name = ''
        self.state = -1
        self.authorized = False
        self.frames = 0
        self.pub = self.create_publisher(MoveTargetArray, '/lite_move_controller/joint_target',
                                         QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE))
        self.create_subscription(JointState, '/joint_states', self.on_js,
                                 QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT))
        self.create_subscription(
            __import__('move_msgs.msg', fromlist=['MoveStatus']).MoveStatus,
            '/lite_move_controller/status', self.on_st,
            QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT))

    def on_js(self, m):
        self.js = m
        self.js_t = time.time()

    def on_st(self, m):
        self.state = int(m.state)
        self.state_name = str(m.state_name)
        self.authorized = bool(m.bridge_authorized)

    def measured(self):
        if self.js is None or len(self.js.name) < 14:
            return None
        d = dict(zip(list(self.js.name), [float(x) for x in self.js.position]))
        return d

    def spin(self, sec):
        t0 = time.time()
        while time.time() - t0 < sec and rclpy.ok():
            rclpy.spin_once(self, timeout_sec=0.01)


def main():
    deg = float(sys.argv[1]) if len(sys.argv) > 1 else 45.0
    dur = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
    # argv[3]=='abs' 时 deg 是 shoulder_pitch 的绝对目标角，逐臂算自己的余量
    absolute = len(sys.argv) > 3 and sys.argv[3] == 'abs'
    PITCH_LIMIT = 0.785398
    MARGIN = 0.03
    target_abs = min(math.radians(deg), PITCH_LIMIT - MARGIN)

    rclpy.init()
    n = Raise()
    t_wait = time.time()
    while (n.measured() is None or n.state < 0) and time.time() - t_wait < 10.0:
        n.spin(0.5)
    q0 = n.measured()
    if q0 is None:
        print(json.dumps({'ev': 'abort', 'reason': 'no joint_states'}), flush=True)
        return 2
    if n.state == 8 or not n.authorized:
        print(json.dumps({'ev': 'abort', 'reason': 'not authorized / FAULT',
                          'state': n.state_name, 'authorized': n.authorized}), flush=True)
        return 3

    start = {a: [q0[j] for j in JOINTS[a]] for a in JOINTS}
    if absolute:
        d_arm = {a: max(0.0, target_abs - start[a][PITCH_INDEX]) for a in start}
    else:
        d_arm = {a: math.radians(deg) for a in start}
    print(json.dumps({'ev': 'start', 'mode': 'abs' if absolute else 'rel', 'deg': deg,
                      'dur_s': dur, 'state': n.state_name, 'delta_arm': {a: round(v, 4) for a, v in d_arm.items()},
                      'start': {a: [round(v, 4) for v in start[a]] for a in start}}), flush=True)

    t0 = time.time()
    last_report = 0.0
    seq = 0
    while True:
        rclpy.spin_once(n, timeout_sec=0.005)
        t = time.time() - t0
        q = n.measured()
        if q is None or (time.time() - n.js_t) > 0.30:
            print(json.dumps({'ev': 'abort', 'reason': 'feedback stale'}), flush=True)
            return 4
        if n.state == 8:
            print(json.dumps({'ev': 'abort', 'reason': 'Move FAULT', 'state': n.state_name}), flush=True)
            return 5
        if t > dur + 4.0:
            break
        u = min(t / dur, 1.0)
        ease = u * u * (3.0 - 2.0 * u)
        arr = MoveTargetArray()
        for arm in ('left', 'right'):
            mt = MoveTarget()
            mt.header.stamp = n.get_clock().now().to_msg()
            mt.target_type = MoveTarget.TARGET_JOINTS
            mt.arm = arm
            mt.frame_id = 'world_root'
            tgt = list(start[arm])
            tgt[PITCH_INDEX] = start[arm][PITCH_INDEX] + d_arm[arm] * ease
            mt.joint_positions = [float(x) for x in tgt]
            mt.params_valid = False
            mt.sequence = seq
            arr.targets.append(mt)
        n.pub.publish(arr)
        seq += 1
        n.frames += 1
        if t - last_report >= 0.5:
            last_report = t
            dl = q[JOINTS['left'][0]] - start['left'][0]
            dr = q[JOINTS['right'][0]] - start['right'][0]
            print(json.dumps({'ev': 'run', 't': round(t, 2), 'ease': round(ease, 3),
                              'L_pitch_d': round(dl, 4), 'R_pitch_d': round(dr, 4),
                              'want_d': round(d_arm['left'] * ease, 4), 'state': n.state_name,
                              'auth': n.authorized, 'pub_frames': n.frames}), flush=True)

    err = n.measured()
    print(json.dumps({'ev': 'done', 'pub_frames': n.frames, 'state': n.state_name,
                      'auth': n.authorized,
                      'L_pitch_final_d': round(err[JOINTS['left'][0]] - start['left'][0], 4),
                      'R_pitch_final_d': round(err[JOINTS['right'][0]] - start['right'][0], 4),
                      'L_pitch_abs': round(err[JOINTS['left'][0]], 4),
                      'R_pitch_abs': round(err[JOINTS['right'][0]], 4),
                      'want_d': {a: round(v, 4) for a, v in d_arm.items()}}), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
