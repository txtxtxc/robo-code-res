"""teach-in 记录 → 动作包 profile：校验、生成、默认 mock-only。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import skills as skill_mod  # noqa: E402
from zhike.execution import teach_in  # noqa: E402
from zhike.execution.errors import ConfigError  # noqa: E402

RECORD = {
    "profile_id": "pick_cup_left_recorded",
    "skill": "deliver",
    "default_arm": "left",
    "steps": [
        {"name": "pre", "joints": {"left_shoulder_pitch": 0.21,
                                   "left_elbow_pitch": -0.34}},
        {"name": "open", "gripper": {"action": "open"}},
        {"name": "close", "gripper": {"action": "close", "min_opening_m": 0.004}},
        {"name": "lift", "joints": {"left_elbow_pitch": -0.5}},
    ],
}


def write_json(data: dict, suffix: str = ".json") -> str:
    handle = tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8")
    json.dump(data, handle, ensure_ascii=False)
    handle.close()
    return handle.name


class TeachInTest(unittest.TestCase):
    def test_builds_loadable_profile(self):
        profile = teach_in.build_profile(RECORD)
        config = helpers.example_config()
        config["skills"] = {"profiles": {profile["profile_id"]: profile}}
        loaded = skill_mod.load_skill_profile(profile["profile_id"], config)
        self.assertEqual(len(loaded["stages"]), 4)
        self.assertEqual([stage["kind"] for stage in loaded["stages"]],
                         ["joint", "gripper_open", "gripper_close", "joint"])
        self.assertEqual(loaded["stages"][0]["named"]["left_shoulder_pitch"], 0.21)
        self.assertEqual(loaded["stages"][2]["min_opening_m"], 0.004)

    def test_defaults_to_mock_only(self):
        profile = teach_in.build_profile(RECORD)
        self.assertTrue(profile["simulated"])
        self.assertFalse(profile["validated"])
        self.assertTrue(any("simulated=true" in note for note in profile["notes"]))

    def test_real_requires_evidence(self):
        with self.assertRaises(ConfigError):
            teach_in.build_profile(RECORD, real=True)
        profile = teach_in.build_profile(RECORD, real=True,
                                         evidence="2026-12-11 18:40 单臂实测通过")
        self.assertTrue(profile["validated"])
        self.assertFalse(profile["simulated"])
        self.assertTrue(any("18:40" in note for note in profile["notes"]))

    def test_unknown_joint_rejected(self):
        broken = {"profile_id": "p", "skill": "deliver",
                  "steps": [{"joints": {"left_shoulder_rollx": 0.1}}]}
        with self.assertRaises(ConfigError):
            teach_in.build_profile(broken)

    def test_gripper_set_needs_opening(self):
        broken = {"profile_id": "p", "skill": "deliver",
                  "steps": [{"gripper": {"action": "set"}}]}
        with self.assertRaises(ConfigError):
            teach_in.build_profile(broken)

    def test_gripper_negative_and_out_of_range_rejected(self):
        with self.assertRaises(ConfigError):
            teach_in.build_profile({"profile_id": "p", "skill": "deliver",
                                    "steps": [{"gripper": {"action": "close",
                                                           "min_opening_m": -0.1}}]})
        with self.assertRaises(ConfigError):
            teach_in.build_profile({"profile_id": "p", "skill": "deliver",
                                    "steps": [{"gripper": {"action": "set",
                                                           "opening_m": 0.2}}]})

    def test_speed_out_of_range_rejected(self):
        broken = {"profile_id": "p", "skill": "deliver",
                  "steps": [{"joints": {"left_wrist_roll": 0.1}, "speed_scale": 1.5}]}
        with self.assertRaises(ConfigError):
            teach_in.build_profile(broken)

    def test_cli_writes_profile(self):
        record_path = write_json(RECORD)
        out = os.path.join(tempfile.mkdtemp(prefix="zhike-teach-"), "pack.json")
        self.assertEqual(teach_in.main(["--record", record_path, "--out", out]), 0)
        with open(out, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data["profile_id"], RECORD["profile_id"])
        self.assertTrue(data["simulated"])
        self.assertEqual(teach_in.main(["--record", record_path, "--out", out,
                                        "--real"]), 2)


class GeneratedPackRunsTest(unittest.TestCase):
    def test_generated_pack_executes_in_mock(self):
        record = dict(RECORD, requires={"routes": False, "calibration": False})
        profile = teach_in.build_profile(record)
        adapter, clock, config = helpers.make_adapter(
            skills={"profiles": {profile["profile_id"]: profile},
                    "default_transfer_profile": profile["profile_id"]},
        )
        try:
            feedback = adapter.submit(
                helpers.legacy_command("cmd_teach_run", version="1.1",
                                       grasp_profile=None), 1000)
            self.assertEqual(feedback["state"], "accepted", feedback)
            final = helpers.run_until_terminal(adapter, clock, "cmd_teach_run",
                                               max_steps=4000)
            self.assertEqual(final["state"], "completed", final)
            tools = [item["tool"] for item in adapter.driver.transport().submissions]
            self.assertIn("move_joints_linear", tools)
            self.assertIn("close_gripper", tools)
        finally:
            adapter.close()


if __name__ == "__main__":
    unittest.main()
