"""联调样例包：命令必须能跑到终态，Scene fixture 结构不脱节。"""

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

from zhike.execution import coordinates as co  # noqa: E402

FIXTURES = os.path.join(REPO, "zhike", "execution", "examples", "integration")


def load(name: str) -> dict:
    with open(os.path.join(FIXTURES, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


class CommandFixtureTest(unittest.TestCase):
    def _run(self, name: str, protocol_version: str) -> dict:
        command = load(name)
        adapter, clock, config = helpers.make_adapter(protocol_version=protocol_version)
        try:
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "accepted", feedback)
            final = helpers.run_until_terminal(adapter, clock, command["command_id"],
                                               max_steps=8000)
            return final
        finally:
            adapter.close()

    def test_red_green_batch_completes(self):
        final = self._run("cmd_red_green_1_1.json", "1.1")
        self.assertEqual(final["state"], "completed", final)
        results = {item["task_id"]: item["state"] for item in final["task_results"]}
        self.assertEqual(results, {"task_red": "completed", "task_green": "completed"})

    def test_cap_bottle_fixture_accepts_profile(self):
        final = self._run("cmd_cap_bottle_1_1.json", "1.1")
        self.assertEqual(final["state"], "completed", final)
        self.assertIn("不代表物品或组装已核验", final["task_results"][0]["detail"])

    def test_1_0_dual_transfer_completes(self):
        final = self._run("cmd_red_green_1_0.json", "1.0")
        self.assertEqual(final["state"], "completed", final)

    def test_1_1_command_rejected_by_1_0_adapter(self):
        command = load("cmd_red_green_1_1.json")
        adapter, clock, config = helpers.make_adapter(protocol_version="1.0")
        try:
            feedback = adapter.submit(command, 1000)
            self.assertEqual(feedback["state"], "rejected")
            self.assertEqual(feedback["error_code"], "PROTOCOL_VERSION_MISMATCH")
        finally:
            adapter.close()


class SceneFixtureTest(unittest.TestCase):
    def setUp(self):
        self.scene = load("scene_red_green_1_1.json")

    def test_required_fields(self):
        for key in ("scene_id", "ts_ms", "frame_refs", "sources", "drops", "quality",
                    "objects", "pointing_candidates", "mode"):
            self.assertIn(key, self.scene)
        self.assertIn(self.scene["quality"], ("valid", "degraded", "invalid"))
        self.assertIn(self.scene["mode"], ("replay", "camera", "mock"))

    def test_three_sources_and_drops(self):
        self.assertEqual(sorted(item["source_id"] for item in self.scene["sources"]),
                         ["S1", "S2", "S3"])
        self.assertEqual(sorted(item["drop_id"] for item in self.scene["drops"]),
                         ["D_CENTER", "D_LEFT", "D_RIGHT"])

    def test_objects_have_attributes_and_frames(self):
        frame_ids = {ref["frame_id"] for ref in self.scene["frame_refs"]}
        for obj in self.scene["objects"]:
            self.assertIn(obj["target_id"], ("cup_red_01", "cup_green_01"))
            self.assertEqual(obj["item_id"], "cup")
            self.assertIn(obj["attributes"]["color"], ("red", "green"))
            for observation in obj["observations"]:
                self.assertIn(observation["frame_id"], frame_ids)
                self.assertEqual(len(observation["bbox_norm"]), 4)

    def test_pose_is_null_or_valid_world_target(self):
        for obj in self.scene["objects"]:
            pose = obj.get("pose")
            if pose is None:
                continue
            validated = co.validate_target(pose, {}, require_calibration=False)
            self.assertEqual(validated["coordinate_frame"], "world_root")

    def test_no_fake_depth_claimed(self):
        for ref in self.scene["frame_refs"]:
            if ref["depth_path"] is None:
                self.assertIsNone(ref["calibration_revision"])
            self.assertIn("depth_unit_m", ref)

    def test_pointing_candidates_have_reference_and_target(self):
        for candidate in self.scene["pointing_candidates"]:
            self.assertIn("reference_id", candidate)
            self.assertIn("target_id", candidate)
            self.assertGreaterEqual(candidate["ended_at_ms"], candidate["started_at_ms"])

    def test_notes_admit_fixture_provenance(self):
        joined = " ".join(self.scene["notes"])
        self.assertIn("fixture", joined.lower())
        self.assertIn("不是真机证据", joined)


if __name__ == "__main__":
    unittest.main()
