"""头相机（RealSense 栈）取深度 + 像素反投影到 world_root。

外参取静态 TF world_root -> head_camera_link：
  P_world = R * P_cam + C,  C = (0, -0.1035, 1.0)
用法:
  python3 qoder_cam.py snap
  python3 qoder_cam.py plane
  python3 qoder_cam.py pt --u 620 --v 300
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np

D = '/home/txc/lite-community/.work'
C = np.array([0.0, -0.1035, 1.0])
R = np.array([[-1.0, 0.0, 0.0],
              [0.0, 0.8191520, -0.5735764],
              [0.0, -0.5735764, -0.8191520]])
DEPTH = os.path.join(D, 'qoder_depth.npy')
COLOR = os.path.join(D, 'qoder_color.png')
INFO = os.path.join(D, 'qoder_info.json')


def snap():
    import cv2
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
    from sensor_msgs.msg import Image, CameraInfo
    from cv_bridge import CvBridge

    rclpy.init()
    n = Node('qoder_cam_snap')
    q = QoSProfile(depth=2, reliability=ReliabilityPolicy.RELIABLE,
                   durability=DurabilityPolicy.TRANSIENT_LOCAL)
    st = {'d': None, 'c': None, 'i': None}
    br = CvBridge()
    qv = QoSProfile(depth=2, reliability=ReliabilityPolicy.RELIABLE,
                    durability=DurabilityPolicy.VOLATILE)
    n.create_subscription(Image, '/camera/camera/aligned_depth_to_color/image_raw',
                          lambda m: st.__setitem__('d', m), q)
    n.create_subscription(Image, '/camera/camera/color/image_raw',
                          lambda m: st.__setitem__('c', m), q)
    n.create_subscription(CameraInfo, '/camera/camera/color/camera_info',
                          lambda m: st.__setitem__('i', m), qv)
    t0 = time.time()
    while (st['d'] is None or st['c'] is None or st['i'] is None) and time.time() - t0 < 15:
        rclpy.spin_once(n, timeout_sec=0.05)
    if st['d'] is None or st['c'] is None:
        print(json.dumps({'error': 'no frames'}))
        return 1
    d = br.imgmsg_to_cv2(st['d'], desired_encoding='passthrough').astype(np.float32)
    c = br.imgmsg_to_cv2(st['c'], desired_encoding='bgr8')
    k = np.array(st['i'].k, dtype=np.float64).reshape(3, 3)
    np.save(DEPTH, d)
    cv2.imwrite(COLOR, c)
    info = {'fx': float(k[0, 0]), 'fy': float(k[1, 1]), 'cx': float(k[0, 2]),
            'cy': float(k[1, 2]), 'h': int(st['i'].height), 'w': int(st['i'].width),
            'dstamp': st['d'].header.stamp.sec + st['d'].header.stamp.nanosec * 1e-9,
            'cstamp': st['c'].header.stamp.sec + st['c'].header.stamp.nanosec * 1e-9,
            'dframe': st['d'].header.frame_id, 'encoding': st['d'].encoding}
    with open(INFO, 'w') as f:
        json.dump(info, f)
    print(json.dumps(info))
    return 0


def to_world(u, v, dz):
    p = np.array([(u - IF['cx']) * dz / IF['fx'], (v - IF['cy']) * dz / IF['fy'], dz])
    return R @ p + C, p


def plane():
    d = np.load(DEPTH) / 1000.0
    h, w = d.shape
    pts = []
    for v in range(int(h * 0.55), h - 4, 3):
        for u in range(8, w - 8, 3):
            z = d[v, u]
            if not np.isfinite(z) or z <= 0.05 or z > 4.0:
                continue
            p, _ = to_world(u, v, z)
            pts.append(p)
    P = np.array(pts)
    keep = P[P[:, 2] < 0.9]
    for _ in range(4):
        cen = keep.mean(0)
        U, S, Vt = np.linalg.svd(keep - cen, full_matrices=False)
        nrm = Vt[2]
        if nrm[2] < 0:
            nrm = -nrm
        dist = (keep - cen) @ nrm
        keep = keep[np.abs(dist) < 0.012]
    cen = keep.mean(0)
    U, S, Vt = np.linalg.svd(keep - cen, full_matrices=False)
    nrm = Vt[2]
    if nrm[2] < 0:
        nrm = -nrm
    rms = float(np.sqrt(np.mean(((keep - cen) @ nrm) ** 2)))
    # 平面法线换算到相机坐标系，和静态 TF 名义值比对
    ncam = R.T @ nrm
    up_cam = R.T @ np.array([0.0, 0.0, 1.0])
    ang = math.degrees(math.acos(float(np.clip(ncam @ up_cam / (np.linalg.norm(ncam) * np.linalg.norm(up_cam)), -1, 1))))
    print(json.dumps({'n_world': [round(float(x), 4) for x in nrm],
                      'table_z_world': round(float(cen[2]), 4),
                      'n_cam': [round(float(x), 4) for x in ncam],
                      'up_cam_nominal': [round(float(x), 4) for x in up_cam],
                      'tilt_err_deg': round(ang, 2), 'rms_m': round(rms, 4),
                      'inliers': int(len(keep))}, ensure_ascii=False))
    return 0


def pt(u, v, win):
    d = np.load(DEPTH) / 1000.0
    h, w = d.shape
    vals = []
    for vv in range(max(0, v - win), min(h, v + win + 1)):
        for uu in range(max(0, u - win), min(w, u + win + 1)):
            z = d[vv, uu]
            if np.isfinite(z) and z > 0.05:
                vals.append(z)
    if not vals:
        print(json.dumps({'error': 'no depth', 'u': u, 'v': v}))
        return 1
    a = np.array(vals)
    pw, pc = to_world(u, v, float(np.median(a)))
    print(json.dumps({'u': u, 'v': v, 'depth_m': round(float(np.median(a)), 4),
                      'depth_min': round(float(a.min()), 4), 'depth_max': round(float(a.max()), 4),
                      'n_valid': int(len(a)),
                      'cam': [round(float(x), 4) for x in pc],
                      'world': [round(float(x), 4) for x in pw]}, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode')
    ap.add_argument('--u', type=int, default=0)
    ap.add_argument('--v', type=int, default=0)
    ap.add_argument('--win', type=int, default=4)
    a = ap.parse_args()
    global IF
    if os.path.exists(INFO):
        IF = json.load(open(INFO))
    else:
        IF = None
    if a.mode == 'snap':
        return snap()
    if IF is None:
        print(json.dumps({'error': 'run snap first'}))
        return 1
    if a.mode == 'plane':
        return plane()
    if a.mode == 'pt':
        return pt(a.u, a.v, a.win)
    return 2


if __name__ == '__main__':
    sys.exit(main())
