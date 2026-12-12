import rclpy, time, json, sys
from rclpy.node import Node
from sensor_msgs.msg import JointState
from robstride_msgs.msg import JointCommand
from move_msgs.srv import SetGripperOpening
from rclpy.qos import QoSProfile, ReliabilityPolicy

rclpy.init()
n = Node('qoder_grip_probe')
gcmd = [None]
tcmd = [None]
js = [None]


def pick(m):
    names = list(getattr(m, 'name', None) or m.joint_names)
    d = dict(zip(names, [round(float(x), 5) for x in m.position]))
    return {k: d.get(k) for k in ('left_gripper', 'right_gripper')}


n.create_subscription(JointState, '/lite_move_controller/gripper_command',
                      lambda m: gcmd.__setitem__(0, pick(m)),
                      QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT))
n.create_subscription(JointCommand, '/tracking_controller/command',
                      lambda m: tcmd.__setitem__(0, pick(m)),
                      QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE))
n.create_subscription(JointState, '/joint_states',
                      lambda m: js.__setitem__(0, pick(m)),
                      QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT))
cli = n.create_client(SetGripperOpening, '/gripper/set_opening')


def spin(sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        rclpy.spin_once(n, timeout_sec=0.02)


def dump(ev, **kw):
    print(json.dumps({'ev': ev, 'grip_cmd': gcmd[0], 'track_cmd': tcmd[0],
                      'js': js[0], **kw}), flush=True)


spin(1.0)
dump('baseline')

val = float(sys.argv[1]) if len(sys.argv) > 1 else 0.047
arm = sys.argv[2] if len(sys.argv) > 2 else 'left'
while rclpy.ok() and not cli.wait_for_service(timeout_sec=1.0):
    print(json.dumps({'ev': 'wait_service'}), flush=True)
req = SetGripperOpening.Request()
req.opening_m = val
req.arm = arm
f = cli.call_async(req)
t0 = time.time()
while not f.done() and time.time() - t0 < 5:
    rclpy.spin_once(n, timeout_sec=0.05)
r = f.result() if f.done() else None
dump('service_call', val=val, arm=arm,
     accepted=getattr(r, 'accepted', None), message=getattr(r, 'message', None))

for w in (1, 4, 8):
    spin(w)
    dump('after', secs=w)
