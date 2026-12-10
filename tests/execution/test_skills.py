"""技能层：白名单、前置条件、联合目标编译、小范围位移限制、阶段编排。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import coordinated_motion as cm  # noqa: E402
from zhike.execution import skills as skill_mod  # noqa: E402
from zhike.execution.errors import (  # noqa: E402
    CapabilityUnsupported,
    InvalidCommand,
    SkillError,
    SkillProfileUnknown,
    SkillProfileUnvalidated,
)


def caps(**overrides) -> dict:
    base = {
        "mode": "mock",
        "supported_actions": ["transfer_one", "execute_task", "execute_batch", "cap_bottle"],
        "supports_stop": True,
        "supports_bimanual_hold": True,
        "supports_dual_transfer": True,
        "supports_cap_bottle": True,
        "routes": [
            {"item_id": "cup", "source_id": "S1", "drop_id": "D_LEFT", "arms": ["left"],
             "grasp_profiles": ["cup_iso_demo"]},
        ],
    }
    base.update(overrides)
    return base


class JointCompileTest(unittest.TestCase):
    def test_unknown_joint_name_is_rejected(self):
        with self.assertRaises(InvalidCommand):
            cm.compile_joint_stage({"arms": ["left"],
                                    "named": {"left_finger_curl": 0.1}})

    def test_arm_declaration_must_match_named_joints(self):
        with self.assertRaises(InvalidCommand):
            cm.compile_joint_stage({"arms": ["left"],
                                    "named": {"right_elbow_pitch": 0.2}})

    def test_both_arms_in_one_named_is_single_target(self):
        compiled = cm.compile_joint_stage({
            "arms": ["both"],
            "named": {"left_elbow_pitch": 0.3, "right_elbow_pitch": 0.4},
            "speed_scale": 0.15,
        })
        self.assertEqual(compiled["tool"], "move_joints_linear")
        self.assertEqual(compiled["arms"], ["left", "right"])
        self.assertEqual(sorted(compiled["arguments"]["named"]),
                         ["left_elbow_pitch", "right_elbow_pitch"])
        self.assertAlmostEqual(compiled["arguments"]["speed_scale"], 0.15)

    def test_speed_is_clamped_and_explained(self):
        limits = {"speed_scale_min": 0.05, "speed_scale_max": 0.5}
        compiled = cm.compile_joint_stage(
            {"arms": ["left"], "named": {"left_elbow_pitch": 0.1}, "speed_scale": 0.9}, limits)
        self.assertAlmostEqual(compiled["arguments"]["speed_scale"], 0.5)
        self.assertTrue(any("上限" in note for note in compiled["notes"]))
        compiled_low = cm.compile_joint_stage(
            {"arms": ["left"], "named": {"left_elbow_pitch": 0.1}, "speed_scale": 0.01}, limits)
        self.assertAlmostEqual(compiled_low["arguments"]["speed_scale"], 0.05)
        self.assertTrue(any("下限" in note for note in compiled_low["notes"]))

    def test_trajectory_duration_limit(self):
        with self.assertRaises(InvalidCommand):
            cm.compile_joint_stage({"arms": ["left"], "named": {"left_elbow_pitch": 0.1},
                                    "duration_s": 45.0})

    def test_pose_global_rejects_dual_arm(self):
        with self.assertRaises(InvalidCommand):
            cm.compile_pose_global_stage({"arms": ["left", "right"],
                                          "pose": {"x": 0.1, "y": 0.1, "z": 0.2}})


class PoseLinearLimitTest(unittest.TestCase):
    current = {"position": [0.30, 0.0, 0.20], "orientation": [0.0, 0.0, 0.0, 1.0]}

    def test_small_move_is_accepted(self):
        compiled = cm.validate_pose_linear(self.current, {
            "arms": ["left"], "pose": {"x": 0.30, "y": 0.0, "z": 0.17}, "speed_scale": 0.15})
        self.assertAlmostEqual(compiled["arguments"]["z"], 0.17)

    def test_far_move_is_rejected(self):
        with self.assertRaises(InvalidCommand):
            cm.validate_pose_linear(self.current, {
                "arms": ["left"], "pose": {"x": 0.30, "y": 0.0, "z": 0.0}})

    def test_large_rotation_is_rejected(self):
        with self.assertRaises(InvalidCommand):
            cm.validate_pose_linear(self.current, {
                "arms": ["left"],
                "pose": {"x": 0.30, "y": 0.0, "z": 0.19,
                         "orientation": [0.0, 0.0, 0.7071, 0.7071]}})

    def test_missing_current_pose_is_rejected(self):
        with self.assertRaises(InvalidCommand):
            cm.validate_pose_linear(None, {"arms": ["left"],
                                           "pose": {"x": 0.3, "y": 0.0, "z": 0.19}})


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.config = helpers.example_config()

    def test_unknown_profile_is_rejected(self):
        with self.assertRaises(SkillProfileUnknown):
            skill_mod.load_skill_profile("transfer_one.not_registered", self.config)

    def test_loads_registered_profile(self):
        profile = skill_mod.load_skill_profile("transfer_one.mock", self.config)
        self.assertEqual(profile["skill"], "deliver")
        self.assertTrue(profile["simulated"])

    def test_simulated_profile_blocked_on_real_robot(self):
        profile = skill_mod.load_skill_profile("transfer_one.mock", self.config)
        with self.assertRaises(SkillProfileUnvalidated):
            skill_mod.validate_preconditions(
                helpers.task("t", "S1", "D_LEFT", "left", profile="transfer_one.mock"),
                profile, caps(mode="real"), self.config, mode="real")

    def test_missing_route_is_capability_error(self):
        profile = skill_mod.load_skill_profile("transfer_one.isolated.mock", self.config)
        with self.assertRaises(CapabilityUnsupported):
            skill_mod.validate_preconditions(
                helpers.task("t", "S2", "D_CENTER", "left",
                             profile="transfer_one.isolated.mock"),
                profile, caps(), self.config, mode="mock")

    def test_missing_drop_is_precondition_error(self):
        profile = skill_mod.load_skill_profile("transfer_one.isolated.mock", self.config)
        with self.assertRaises(SkillError):
            skill_mod.validate_preconditions(
                helpers.task("t", "S1", None, "left",
                             profile="transfer_one.isolated.mock"),
                profile, caps(), self.config, mode="mock")

    def test_quantity_two_must_be_split(self):
        profile = skill_mod.load_skill_profile("transfer_one.isolated.mock", self.config)
        task = helpers.task("t", "S1", "D_LEFT", "left",
                            profile="transfer_one.isolated.mock")
        task["quantity"] = 2
        with self.assertRaises(SkillError):
            skill_mod.validate_preconditions(task, profile, caps(), self.config, mode="mock")

    def test_build_request_resolves_placeholders(self):
        profile = skill_mod.load_skill_profile("transfer_one.mock", self.config)
        task = helpers.task("task_x", "S1", "D_LEFT", "left", profile="transfer_one.mock")
        program = skill_mod.build_execution_request(task, profile, caps(), self.config,
                                                    "mock")
        self.assertEqual(program["arm"], "left")
        self.assertIn("arm:left", program["resources"])
        self.assertIn("source:S1", program["resources"])
        self.assertIn("drop:D_LEFT", program["resources"])
        first = program["stages"][0]
        self.assertIn("left_shoulder_pitch", first["named"])
        self.assertNotIn("{arm}_shoulder_pitch", first["named"])
        self.assertGreaterEqual(len(program["stages"]), 5)

    def test_auto_arm_without_default_is_rejected(self):
        profile = skill_mod.load_skill_profile("transfer_one.isolated.mock", self.config)
        profile = dict(profile)
        profile.pop("default_arm", None)
        task = helpers.task("t", "S1", "D_LEFT", "auto",
                            profile="transfer_one.isolated.mock")
        with self.assertRaises(InvalidCommand):
            skill_mod.resolve_arm(task, profile, self.config)


class StagePlanTest(unittest.TestCase):
    def _program(self, task_id: str, arm: str, resources: list[str]) -> dict:
        return {
            "task_id": task_id,
            "stages": [
                {"name": "pre", "kind": "joint", "arms": [arm],
                 "named": {f"{arm}_elbow_pitch": 0.3}, "resources": resources},
                {"name": "grip", "kind": "gripper_close", "arms": [arm],
                 "resources": resources},
            ],
        }

    def test_coordinated_merges_disjoint_joint_stages(self):
        stages = cm.prepare_stage_list(
            [self._program("a", "left", ["arm:left"]),
             self._program("b", "right", ["arm:right"])], "coordinated")
        merged = [stage for stage in stages if stage["name"].startswith("joint[")]
        self.assertEqual(len(merged), 1)
        self.assertEqual(sorted(merged[0]["named"]),
                         ["left_elbow_pitch", "right_elbow_pitch"])
        self.assertEqual(merged[0]["task_ids"], ["a", "b"])
        self.assertEqual(merged[0]["task_arms"], {"a": ["left"], "b": ["right"]})

    def test_shared_resource_prevents_merge(self):
        stages = cm.prepare_stage_list(
            [self._program("a", "left", ["zone:shared"]),
             self._program("b", "right", ["zone:shared"])], "coordinated")
        self.assertFalse(any(stage["name"].startswith("joint[") for stage in stages))

    def test_same_arm_is_not_merged(self):
        stages = cm.prepare_stage_list(
            [self._program("a", "left", ["arm:left"]),
             self._program("b", "left", ["arm:left"])], "coordinated")
        self.assertFalse(any(stage["name"].startswith("joint[") for stage in stages))

    def test_serial_mode_concatenates(self):
        stages = cm.prepare_stage_list(
            [self._program("a", "left", ["arm:left"]),
             self._program("b", "right", ["arm:right"])], "serial")
        self.assertEqual([stage["name"] for stage in stages],
                         ["pre", "grip", "pre", "grip"])


if __name__ == "__main__":
    unittest.main()
