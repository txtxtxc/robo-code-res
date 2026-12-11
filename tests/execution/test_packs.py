"""动作包骨架：必须能按白名单加载、阶段类型合法、默认不可用于真机。"""

from __future__ import annotations

import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import skills as skill_mod  # noqa: E402

PACKS_DIR = os.path.join(REPO, "zhike", "execution", "examples", "packs")
PACK_IDS = ("pick_cup_left", "place_cup_left", "cap_place", "drawer_pick_left")
ALLOWED_KINDS = {"joint", "pose_linear", "pose_global", "gripper_open",
                 "gripper_close", "gripper_set", "hold", "sleep"}


def _config() -> dict:
    config = helpers.example_config()
    config["skills"] = {
        "dir": "zhike/execution/examples/packs",
        "profiles": {name: f"{name}.json" for name in PACK_IDS},
    }
    # 占位位姿只用于渲染测试；真机必须用标定后的值替换。
    config["poses"] = {
        "pick_above": {"x": 0.32, "y": 0.10, "z": 0.20,
                       "orientation": [1.0, 0.0, 0.0, 0.0],
                       "calibration_revision": "fixture-cal-0"},
        "drop_above": {"x": 0.30, "y": -0.10, "z": 0.20,
                       "orientation": [1.0, 0.0, 0.0, 0.0],
                       "calibration_revision": "fixture-cal-0"},
    }
    return config


class ActionPackTest(unittest.TestCase):
    def test_each_pack_loads_from_whitelist(self):
        config = _config()
        for name in PACK_IDS:
            with self.subTest(pack=name):
                profile = skill_mod.load_skill_profile(name, config)
                self.assertEqual(profile["profile_id"], name)
                self.assertIn(profile["skill"], ("deliver", "cap_bottle"))
                self.assertGreaterEqual(len(profile["stages"]), 4)

    def test_packs_are_mock_only_until_validated(self):
        config = _config()
        for name in PACK_IDS:
            profile = skill_mod.load_skill_profile(name, config)
            self.assertTrue(profile.get("simulated"),
                            f"{name} 骨架必须标 simulated=true")
            self.assertFalse(profile.get("validated"),
                             f"{name} 在真机验证前必须 validated=false")

    def test_stage_kinds_are_supported(self):
        config = _config()
        for name in PACK_IDS:
            profile = skill_mod.load_skill_profile(name, config)
            for stage in profile["stages"]:
                self.assertIn(stage["kind"], ALLOWED_KINDS, f"{name}/{stage.get('name')}")
                self.assertTrue(stage.get("arms"), f"{name}/{stage.get('name')} 缺 arms")
                self.assertGreater(float(stage.get("timeout_s") or 0), 0)

    def test_pack_placeholders_render_for_left_arm(self):
        config = _config()
        profile = skill_mod.load_skill_profile("pick_cup_left", config)
        ctx = {"arm": "left", "source_id": "S1", "drop_id": "D_LEFT",
               "target_id": "cup_red_01", "item_id": "cup"}
        rendered = [skill_mod.render_stage(stage, ctx, config)
                    for stage in profile["stages"]]
        for stage in rendered:
            self.assertEqual(stage["arms"], ["left"])
        self.assertEqual(rendered[0]["named"]["left_shoulder_pitch"], 0.2)
        # pose_linear 的 pose_ref 必须被渲染成 world_root 三维目标
        self.assertIn("z", rendered[2]["pose"])
        self.assertEqual(rendered[2]["resources"], ["arm:left"])

    def test_pack_json_is_plain_json(self):
        for name in PACK_IDS:
            path = os.path.join(PACKS_DIR, f"{name}.json")
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["profile_id"], name)
            self.assertIn("notes", data)


if __name__ == "__main__":
    unittest.main()
