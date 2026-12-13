#!/usr/bin/env python3
"""Reference-only plan and trigger check for prime-lite-left-bottle-cycle.

This script never connects to ROS or moves the robot. The agent must recompute
relative targets from fresh EE feedback before every motion command.
"""
import argparse
import json
import math

START_XYZ = (0.0773931242, -0.3672194352, 0.7359459753)
START_QUAT = (0.7016067913, 0.0278225699, -0.0123864719, 0.7119131901)
POSITION_TOLERANCE_M = 0.025
ORIENTATION_TOLERANCE_RAD = 0.10


def pose(x, y, z, q):
    return {
        "x": round(x, 7), "y": round(y, 7), "z": round(z, 7),
        "qx": round(q[0], 10), "qy": round(q[1], 10),
        "qz": round(q[2], 10), "qw": round(q[3], 10),
    }


def quaternion_angle(a, b):
    dot = abs(sum(x * y for x, y in zip(a, b)))
    dot = min(1.0, max(-1.0, dot))
    return 2.0 * math.acos(dot)


def start_error(xyz, quat):
    position_error = math.dist(xyz, START_XYZ)
    orientation_error = quaternion_angle(quat, START_QUAT)
    return {
        "ready": position_error <= POSITION_TOLERANCE_M and orientation_error <= ORIENTATION_TOLERANCE_RAD,
        "position_error_m": round(position_error, 6),
        "orientation_error_rad": round(orientation_error, 6),
        "position_tolerance_m": POSITION_TOLERANCE_M,
        "orientation_tolerance_rad": ORIENTATION_TOLERANCE_RAD,
    }


def build_plan(xyz, quat):
    x, y, z = xyz
    grasp_z = z - 0.14
    lifted_z = grasp_z + 0.15
    return {
        "reference_only": True,
        "instruction": "Recompute every relative target from fresh EE feedback; do not replay these absolute poses blindly.",
        "initial": pose(x, y, z, quat),
        "stages": [
            {"stage": "open", "tool": "open_gripper", "arm": "left"},
            {"stage": "down_100", "tool": "move_pose_linear", "delta_m": [0.0, 0.0, -0.10], "target": pose(x, y, z - 0.10, quat)},
            {"stage": "down_040", "tool": "move_pose_linear", "delta_m": [0.0, 0.0, -0.04], "target": pose(x, y, z - 0.14, quat)},
            {"stage": "forward_030", "tool": "move_pose_linear", "delta_m": [0.0, -0.03, 0.0], "target": pose(x, y - 0.03, grasp_z, quat)},
            {"stage": "close", "tool": "close_gripper", "arm": "left", "contact_gap_range_m": [0.048, 0.055]},
            {"stage": "lift_040_a", "tool": "move_pose_linear", "delta_m": [0.0, 0.0, 0.04], "target": pose(x, y - 0.03, grasp_z + 0.04, quat)},
            {"stage": "lift_040_b", "tool": "move_pose_linear", "delta_m": [0.0, 0.0, 0.04], "target": pose(x, y - 0.03, grasp_z + 0.08, quat)},
            {"stage": "lift_to_150", "tool": "move_pose_global", "target_z_from_grasp_m": grasp_z + 0.15, "target": pose(x, y - 0.03, lifted_z, quat)},
            {"stage": "left_100", "tool": "move_pose_global", "delta_m": [0.10, 0.0, 0.0], "target": pose(x + 0.10, y - 0.03, lifted_z, quat)},
            {"stage": "down_130", "tool": "move_pose_global", "delta_m": [0.0, 0.0, -0.13], "target": pose(x + 0.10, y - 0.03, lifted_z - 0.13, quat)},
            {"stage": "release", "tool": "open_gripper", "arm": "left"},
            {"stage": "back_100", "tool": "move_pose_global", "delta_m": [0.0, 0.10, 0.0], "target": pose(x + 0.10, y + 0.07, lifted_z - 0.13, quat)},
        ],
        "speed_scale": 0.2,
        "contact_gap_range_m": [0.048, 0.055],
        "max_gap_variation_m": 0.002,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--x", type=float, default=START_XYZ[0])
    parser.add_argument("--y", type=float, default=START_XYZ[1])
    parser.add_argument("--z", type=float, default=START_XYZ[2])
    parser.add_argument("--qx", type=float, default=START_QUAT[0])
    parser.add_argument("--qy", type=float, default=START_QUAT[1])
    parser.add_argument("--qz", type=float, default=START_QUAT[2])
    parser.add_argument("--qw", type=float, default=START_QUAT[3])
    parser.add_argument("--check-start", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    xyz = (args.x, args.y, args.z)
    quat = (args.qx, args.qy, args.qz, args.qw)
    norm = math.sqrt(sum(v * v for v in quat))
    if not math.isfinite(norm) or norm < 1e-9:
        print(json.dumps({"ok": False, "reason": "invalid quaternion"}))
        return 2
    quat = tuple(v / norm for v in quat)
    if args.self_test:
        plan = build_plan(START_XYZ, START_QUAT)
        assert plan["stages"][1]["target"]["z"] == round(START_XYZ[2] - 0.10, 7)
        assert plan["stages"][3]["target"]["y"] == round(START_XYZ[1] - 0.03, 7)
        assert plan["stages"][7]["target"]["z"] == round(START_XYZ[2] + 0.01, 7)
        assert start_error(START_XYZ, START_QUAT)["ready"]
        assert not start_error((1.0, 0.0, 0.0), START_QUAT)["ready"]
        print("SELF-TEST OK: trigger, quaternion, relative waypoints")
        return 0
    result = {"ok": True, "plan": build_plan(xyz, quat)}
    if args.check_start:
        result["start_check"] = start_error(xyz, quat)
        result["ok"] = result["start_check"]["ready"]
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
