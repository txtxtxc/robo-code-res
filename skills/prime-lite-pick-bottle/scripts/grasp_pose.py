#!/usr/bin/env python3
"""Compute side-grasp poses for a 550 ml Nongfu bottle on the Prime Lite.

Output is JSON on stdout. Coordinates are world_root metres, quaternion is
[x, y, z, w] as required by the prime-lite MCP tools.

Tool frame convention: z = approach direction, x = jaw opening axis, y = a x x.
tilt 90 deg = pure horizontal approach (pads vertical, level).
"""

import argparse
import json
import math
import sys

TRAVEL_M = 0.047            # per finger
GAP_FULL_M = 2.0 * TRAVEL_M  # 0.094
BOTTLE_OD_M = 0.064
HARD_MIN_TARGET_M = 0.0285  # per finger, never go below
PRE_Z_MAX = 0.66            # lite-grasp safe travel envelope
GRASP_Z_MIN = 0.24


def norm(v):
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-9:
        raise ValueError("zero-length vector")
    return [c / n for c in v]


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0]]


def mat_to_quat(m):
    """m[i][j]: i = world row, j = tool column. Returns [x, y, z, w], w >= 0."""
    tr = m[0][0] + m[1][1] + m[2][2]
    if tr > 0.0:
        s = math.sqrt(tr + 1.0) * 2.0
        w = 0.25 * s
        x = (m[2][1] - m[1][2]) / s
        y = (m[0][2] - m[2][0]) / s
        z = (m[1][0] - m[0][1]) / s
    elif m[0][0] > m[1][1] and m[0][0] > m[2][2]:
        s = math.sqrt(1.0 + m[0][0] - m[1][1] - m[2][2]) * 2.0
        w = (m[2][1] - m[1][2]) / s
        x = 0.25 * s
        y = (m[0][1] + m[1][0]) / s
        z = (m[0][2] + m[2][0]) / s
    elif m[1][1] > m[2][2]:
        s = math.sqrt(1.0 + m[1][1] - m[0][0] - m[2][2]) * 2.0
        w = (m[0][2] - m[2][0]) / s
        x = (m[0][1] + m[1][0]) / s
        y = 0.25 * s
        z = (m[1][2] + m[2][1]) / s
    else:
        s = math.sqrt(1.0 + m[2][2] - m[0][0] - m[1][1]) * 2.0
        w = (m[1][0] - m[0][1]) / s
        x = (m[0][2] + m[2][0]) / s
        y = (m[1][2] + m[2][1]) / s
        z = 0.25 * s
    q = [x, y, z, w]
    qn = math.sqrt(sum(c * c for c in q))
    q = [c / qn for c in q]
    if q[3] < 0:
        q = [-c for c in q]
    return [round(c, 6) for c in q]


def rot_matrix(oa_deg, tilt_deg, sign):
    oa = math.radians(oa_deg)
    tilt = math.radians(tilt_deg)
    x = norm([math.cos(oa), math.sin(oa), 0.0])
    d = [-x[1] * sign, x[0] * sign, 0.0]  # horizontal direction away from oa
    a = norm([math.cos(tilt) * 0.0 + math.sin(tilt) * d[0],
              math.cos(tilt) * 0.0 + math.sin(tilt) * d[1],
              math.cos(tilt) * -1.0])
    y = cross(a, x)
    # columns: x, y, a
    m = [[x[0], y[0], a[0]],
         [x[1], y[1], a[1]],
         [x[2], y[2], a[2]]]
    return x, y, a, m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--x", type=float, required=True, help="bottle axis world x (m)")
    ap.add_argument("--y", type=float, required=True, help="bottle axis world y (m)")
    ap.add_argument("--top-z", type=float, required=True, help="bottle top world z (m)")
    ap.add_argument("--bite", type=float, default=0.055,
                    help="grasp depth below bottle top (m), default 0.055")
    ap.add_argument("--grasp-z", type=float, default=None,
                    help="override grasp height instead of top-z - bite")
    ap.add_argument("--oa-deg", type=float, default=0.0,
                    help="opening-axis yaw in world deg, default 0 = +world x")
    ap.add_argument("--tilt-deg", type=float, default=90.0,
                    help="approach tilt from vertical, default 90 = horizontal")
    ap.add_argument("--sign", type=int, default=-1, choices=[-1, 1],
                    help="approach side along d; default -1")
    ap.add_argument("--pre-back", type=float, default=0.13)
    ap.add_argument("--pre-up", type=float, default=0.05)
    args = ap.parse_args()

    gz = args.grasp_z if args.grasp_z is not None else args.top_z - args.bite
    if args.tilt_deg < 60.0:
        print(json.dumps({"error": "tilt < 60 deg risks tipping the bottle; "
                                   "use 60-90 for this action"}))
        return 2
    if gz < GRASP_Z_MIN:
        print(json.dumps({"error": "grasp z %.3f below %.2f; bottle too low "
                                   "for a side grasp" % (gz, GRASP_Z_MIN)}))
        return 2

    x, y, a, m = rot_matrix(args.oa_deg, args.tilt_deg, args.sign)
    quat = mat_to_quat(m)

    grasp = [args.x, args.y, gz]
    pre = [grasp[i] - a[i] * args.pre_back for i in range(3)]
    pre[2] = max(pre[2], gz + args.pre_up)

    pad_diff = abs(x[2]) * GAP_FULL_M
    checks = {
        "grasp_z_ok": gz >= GRASP_Z_MIN,
        "pre_z_ok": pre[2] <= PRE_Z_MAX,
        "pre_gap_m": round(math.dist(pre, grasp), 4),
        "pad_height_diff_m": round(pad_diff, 4),
        "opening_axis_horizontal": pad_diff < 0.002,
    }
    warnings = []
    if pre[2] > PRE_Z_MAX:
        warnings.append("pre z %.3f > %.2f: approach may exceed travel envelope, "
                        "lower the target or re-check platform height"
                        % (pre[2], PRE_Z_MAX))
    if not checks["opening_axis_horizontal"]:
        warnings.append("opening axis not horizontal; jaws will squeeze at an angle")
    if gz > args.top_z:
        warnings.append("grasp z above bottle top")

    expected_contact = round(BOTTLE_OD_M / 2.0, 4)
    out = {
        "grasp": {"x": round(grasp[0], 4), "y": round(grasp[1], 4),
                  "z": round(grasp[2], 4), "quat": quat},
        "pre": {"x": round(pre[0], 4), "y": round(pre[1], 4),
                "z": round(pre[2], 4), "quat": quat},
        "vectors": {
            "approach": [round(c, 4) for c in a],
            "opening_axis": [round(c, 4) for c in x],
            "tool_y": [round(c, 4) for c in y],
        },
        "gripper": {
            "travel_m": TRAVEL_M,
            "gap_full_m": GAP_FULL_M,
            "bottle_od_m": BOTTLE_OD_M,
            "open_command_m": TRAVEL_M,
            "expected_contact_per_finger_m": expected_contact,
            "expected_contact_gap_m": round(BOTTLE_OD_M, 4),
            "squeeze_step_m": 0.0005,
            "squeeze_steps": 4,
            "aim_deform_gap_m": 0.004,
            "max_deform_gap_m": 0.006,
            "hard_min_target_m": HARD_MIN_TARGET_M,
            "squeeze_targets_from_contact_m": [
                round(max(expected_contact - 0.0005 * k, HARD_MIN_TARGET_M), 4)
                for k in range(1, 5)
            ],
        },
        "checks": checks,
        "warnings": warnings,
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
