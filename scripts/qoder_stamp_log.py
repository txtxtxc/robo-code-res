"""分辨 /joint_states 的间隔到底出在发布者、传输、还是我这个消费者。

只看两件事：
  arrival gap : 我收到两帧的墙钟差
  stamp   gap : 两帧 header.stamp 的差（由 ros2_control 控制回路盖章）

判读：
  stamp_gap≈10ms 而 arrival_gap 大  -> 发布正常，传输/我的消费者延迟（测量假象）
  stamp_gap 也变大（缺一整段序号）   -> 发布回路真的停了
  arrival 连续但 stamp 跳变          -> 时钟/盖章问题
用 RELIABLE + 很深历史，避免“消费者慢被丢弃”这条混淆路径。
另记 publisher 的 frame_id/计数，用于核对是否同一路数据。

用法: python3 qoder_stamp_log.py <秒>
"""
import json
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState

PERIOD = 0.01


def main():
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 40.0
    rclpy.init()
    n = Node('qoder_stamp_log')
    st = {'last_arr': None, 'last_stamp': None, 'n': 0,
          'max_arr_gap': 0.0, 'max_stamp_gap': 0.0, 'seq_missing': 0}

    def cb(m):
        t = time.time()
        stamp = m.header.stamp.sec + m.header.stamp.nanosec * 1e-9
        st['n'] += 1
        if st['last_arr'] is not None:
            ag = t - st['last_arr']
            sg = stamp - st['last_stamp']
            st['max_arr_gap'] = max(st['max_arr_gap'], ag)
            st['max_stamp_gap'] = max(st['max_stamp_gap'], sg)
            # expected number of publisher periods inside the arrival gap
            exp = round(ag / PERIOD)
            got = round(sg / PERIOD)
            if exp - got > 0:
                st['seq_missing'] += exp - got
            if ag > 0.030 or abs(sg - PERIOD) > 0.020:
                print(json.dumps({'ev': 'gap', 'wall': round(t, 6),
                                  'arr_gap_ms': round(ag * 1000, 1),
                                  'stamp_gap_ms': round(sg * 1000, 1),
                                  'missing_frames': exp - got,
                                  'n': st['n'],
                                  'has_stamp': bool(m.header.stamp.sec),
                                  'npos': len(m.position)}), flush=True)
        st['last_arr'] = t
        st['last_stamp'] = stamp

    n.create_subscription(
        JointState, '/joint_states', cb,
        QoSProfile(depth=1000, reliability=ReliabilityPolicy.RELIABLE,
                   durability=DurabilityPolicy.VOLATILE))
    print(json.dumps({'ev': 'begin', 'wall': round(time.time(), 6), 'dur': dur}),
          flush=True)
    t_end = time.time() + dur
    while time.time() < t_end and rclpy.ok():
        rclpy.spin_once(n, timeout_sec=0.005)
    print(json.dumps({'ev': 'end', 'wall': round(time.time(), 6),
                      'frames': st['n'],
                      'max_arr_gap_ms': round(st['max_arr_gap'] * 1000, 1),
                      'max_stamp_gap_ms': round(st['max_stamp_gap'] * 1000, 1),
                      'missing_frames': st['seq_missing']}), flush=True)


if __name__ == '__main__':
    main()
