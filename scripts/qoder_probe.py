import rclpy, time, json, sys
from rclpy.node import Node
from sensor_msgs.msg import JointState
from robstride_msgs.msg import JointCommand
from rclpy.qos import QoSProfile, ReliabilityPolicy

dur = float(sys.argv[1]) if len(sys.argv) > 1 else 22.0
target = sys.argv[2] if len(sys.argv) > 2 else 'left_wrist_yaw'

rclpy.init()
n = Node('qoder_trial_probe')
js_names = [None]
cmd = [None]


def js(m):
    if js_names[0] is None:
        js_names[0] = list(m.name)
    if target not in js_names[0]:
        return
    i = js_names[0].index(target)
    print(json.dumps({'t': round(time.time(), 4), 'src': 'joint_states',
                      'pos': m.position[i],
                      'vel': m.velocity[i] if len(m.velocity) > i else None,
                      'eff': m.effort[i] if len(m.effort) > i else None}), flush=True)


def tc(m):
    from robstride_msgs.msg import JointCommand  # noqa
    if target not in list(m.joint_names):
        return
    i = list(m.joint_names).index(target)
    cmd[0] = (list(m.joint_names), [float(x) for x in m.position], time.time())
    print(json.dumps({'t': round(time.time(), 4), 'src': 'track_cmd', 'i': i,
                      'n': len(m.joint_names),
                      'q': m.position[i] if len(m.position) > i else None,
                      'qd': m.velocity[i] if len(m.velocity) > i else None,
                      'tau_ff': m.effort[i] if len(m.effort) > i else None,
                      'kp': m.stiffness[i] if len(m.stiffness) > i else None,
                      'kd': m.damping[i] if len(m.damping) > i else None}), flush=True)


n.create_subscription(JointState, '/joint_states', js,
                      QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT))
n.create_subscription(JointCommand, '/tracking_controller/command', tc,
                      QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE))
t0 = time.time()
while time.time() - t0 < dur:
    rclpy.spin_once(n, timeout_sec=0.01)
print(json.dumps({'t': round(time.time(), 4), 'src': 'summary',
                  'cmd_final': cmd[0][2] if cmd[0] else None,
                  'cmd_names': cmd[0][0] if cmd[0] else None,
                  'cmd_pos': cmd[0][1] if cmd[0] else None,
                  'elapsed': round(time.time() - t0, 2)}), flush=True)
