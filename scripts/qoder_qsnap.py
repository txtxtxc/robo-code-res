"""一次性快照 16 个关节位置，输出 JSON（避免文本解析丢符号）。
用法: python3 qoder_qsnap.py <tag>
"""
import json
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import JointState

rclpy.init()
n = Node('qoder_qsnap')
got = []
n.create_subscription(JointState, '/joint_states', lambda m: got.append(m),
                      QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT))
t0 = time.time()
while not got and time.time() - t0 < 10:
    rclpy.spin_once(n, timeout_sec=0.05)
if not got:
    print(json.dumps({'error': 'no joint_states'}))
    sys.exit(1)
m = got[-1]
pos = dict(zip(list(m.name), [round(float(x), 6) for x in m.position]))
eff = dict(zip(list(m.name), [round(float(x), 4) for x in m.effort])) \
    if len(m.effort) == len(m.name) else {}
print(json.dumps({'tag': sys.argv[1] if len(sys.argv) > 1 else 'snap',
                  'wall': round(time.time(), 3), 'n': len(pos),
                  'pos': pos, 'eff': eff}, ensure_ascii=False))
