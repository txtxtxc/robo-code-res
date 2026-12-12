#!/usr/bin/env python3
"""Compute upright placement poses for a bottle already held in the gripper.

The tool orientation must stay unchanged from the grasp (bottle axis vertical).
Output is JSON on stdout, world_root metres.
"""

import argparse
import json
import math
import sys

GRASP_Z_MIN = 0.24
PRE_Z_MAX = 0.66
DEFAULT_BOTTLE_H = 0.227   # standard 550 ml Nongfu
DEFAULT_BITE = 0.055


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--x", type=float, required=True, help="target bottle axis x (m)")
    ap.add_argument("--y", type=float, required=True, help="target bottle axis y (m)")
    ap.add_argument("--plane-z", type=float, required=True,
                    help="destination surface z (m)")
    ap.add_argument("--bottle-height", type=float, default=DEFAULT_BOTTLE_H,
                    help="bottle total height (m), default 0.227")
    ap.add_argument("--bite", type=float, default=DEFAULT_BITE,
                    help="grasp point below bottle top (m), default 0.055")
    ap.add_argument("--clearance", type=float, default=0.08,
                    help="pre-place height above place tip (m), default 0.08")
    ap.add_argument("--settle", type=float, default=0.003,
                    help="bottle bottom above plane at release (m), default 0.003")
    ap.add_argument("--step", type=float, default=0.04,
                    help="vertical descend step (m), default 0.04")
    args = ap.parse_args()

    bottom_offset = args.bottle_height - args.bite
    if bottom_offset <= 0 or bottom_offset > args.bottle_height:
        print(json.dumps({"error": "invalid bite/bottle-height"}))
        return 2
    if not (0.0 <= args.settle <= 0.010):
        print(json.dumps({"error": "settle outside 0-10 mm; refusing"}))
        return 2

    place_z = args.plane_z + bottom_offset + args.settle
    pre_z = place_z + args.clearance
    bottom_clear = args.clearance + args.settle
    steps = max(1, math.ceil(args.clearance / args.step))

    checks = {
        "place_z_ok": place_z >= GRASP_Z_MIN,
        "pre_z_ok": pre_z <= PRE_Z_MAX,
        "bottom_offset_ok": 0.10 <= bottom_offset <= 0.25,
    }
    warnings = []
    if not checks["place_z_ok"]:
        warnings.append("place tip z %.3f < %.2f: destination too low"
                        % (place_z, GRASP_Z_MIN))
    if not checks["pre_z_ok"]:
        warnings.append("pre-place tip z %.3f > %.2f: raise target or lower "
                        "transport clearance" % (pre_z, PRE_Z_MAX))
    if abs(args.bottle_height - DEFAULT_BOTTLE_H) > 1e-6:
        warnings.append("non-default bottle height %.3f m assumed" % args.bottle_height)

    out = {
        "target": {"x": round(args.x, 4), "y": round(args.y, 4)},
        "pre_place": {"x": round(args.x, 4), "y": round(args.y, 4),
                      "z": round(pre_z, 4)},
        "place": {"x": round(args.x, 4), "y": round(args.y, 4),
                  "z": round(place_z, 4)},
        "geometry": {
            "plane_z": round(args.plane_z, 4),
            "bottle_height": round(args.bottle_height, 4),
            "grasp_bite": round(args.bite, 4),
            "bottom_below_tip": round(bottom_offset, 4),
            "release_bottom_above_plane": round(args.settle, 4),
            "bottom_clearance_at_pre": round(bottom_clear, 4),
            "descend_steps": steps,
        },
        "checks": checks,
        "warnings": warnings,
        "note": "reuse the current grasp quaternion; keep the bottle vertical; "
                "never open the gripper above place height",
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
