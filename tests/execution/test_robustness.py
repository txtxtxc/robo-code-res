"""鲁棒性 fuzz：坏输入只允许结构化拒绝，不许把异常抛给调用方、更不许产生动作。"""

from __future__ import annotations

import json
import os
import random
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import coordinates as co  # noqa: E402
from zhike.execution import skills as skill_mod  # noqa: E402
from zhike.execution.errors import ConfigError, CoordinatesError, ExecutionError  # noqa: E402
from zhike.execution.health import evaluate_alerts  # noqa: E402
from zhike.execution.journal import Journal  # noqa: E402

SEED = 20261210
JUNK_VALUES = [
    None, True, False, 0, -1, 10 ** 12, 1.5, "", "x", [], {}, [1, 2], {"nested": 1},
    "arm=left", "\x00", "S1', DROP TABLE", {"ok": True},
]


def _junk(rng: random.Random):
    return rng.choice(JUNK_VALUES)


def _corrupt(rng: random.Random, base: dict, keep: tuple[str, ...]) -> dict:
    """在保留必要键的前提下，把其它键替换成垃圾值。"""

    command = {}
    for key, value in base.items():
        if key in keep:
            command[key] = value
        elif rng.random() < 0.7:
            command[key] = _junk(rng)
    if rng.random() < 0.5:
        command["unknown_key_" + str(rng.randint(0, 9))] = _junk(rng)
    if rng.random() < 0.3:
        # 删掉一个"必要"键也一样必须是拒绝，不是崩溃
        command.pop(rng.choice(keep), None)
    return command


class CommandFuzzTest(unittest.TestCase):
    def test_random_bad_commands_never_crash(self):
        adapter, clock, config = helpers.make_adapter()
        base = helpers.legacy_command("cmd_fuzz_base", version="1.1")
        rng = random.Random(SEED)
        keep = ("command_id", "session_id", "schema_version", "action", "order_version")
        try:
            accepted = 0
            for index in range(80):
                command = _corrupt(rng, base, keep)
                if rng.random() < 0.5:
                    command["command_id"] = f"cmd_fuzz_{index}"
                try:
                    feedback = adapter.submit(command, 1000)
                except ExecutionError:
                    continue  # 结构化异常也可接受（例如未知 profile）
                self.assertIn(feedback["state"],
                              ("rejected", "unknown", "accepted", "failed"))
                if feedback["state"] == "accepted":
                    accepted += 1
            self.assertEqual(len(adapter.driver.transport().submissions), 0,
                             "垃圾命令不允许产生任何运动提交")
            # 允许极少数垃圾恰好拼成合法命令，但不能是常态
            self.assertLessEqual(accepted, 5)
        finally:
            adapter.close()


class ArtifactFuzzTest(unittest.TestCase):
    def test_random_artifacts_never_raise(self):
        from zhike.execution import inspect_artifact

        rng = random.Random(SEED + 1)
        base = {
            "schema_version": "1.1", "request_id": "r", "session_id": "s",
            "turn_id": "t", "order_version": 1, "scene_id": "sc", "frame_ids": ["f"],
            "task_type": "pose_target", "raw_path": "missing.json",
            "content_sha256": "0" * 64, "media_type": None,
            "format_version": "v1", "coordinate_convention": "world_root",
            "status": "received",
        }
        for _ in range(40):
            artifact = {}
            for key, value in base.items():
                artifact[key] = value if rng.random() < 0.8 else _junk(rng)
            result = inspect_artifact(artifact, {}, helpers.example_config())
            self.assertIn(result["status"], ("mapped", "unsupported", "invalid"))


class CoordinatesFuzzTest(unittest.TestCase):
    def test_random_targets_raise_only_structured_errors(self):
        rng = random.Random(SEED + 2)
        keys = ("coordinate_frame", "position_m", "orientation_xyzw",
                "calibration_revision")
        for _ in range(60):
            target = {}
            for key in keys:
                if rng.random() < 0.8:
                    target[key] = _junk(rng)
            try:
                co.validate_target(target, {}, require_calibration=False)
            except (CoordinatesError, ExecutionError):
                pass  # 结构化拒绝即可


class JournalFuzzTest(unittest.TestCase):
    def test_random_lines_raise_journal_error_only(self):
        from zhike.execution.errors import JournalError

        tmpdir = tempfile.mkdtemp(prefix="zhike-journal-fuzz-")
        path = os.path.join(tmpdir, "j.jsonl")
        rng = random.Random(SEED + 3)
        lines = []
        for _ in range(30):
            lines.append(json.dumps({"type": _junk(rng), "command_id": _junk(rng)}))
        lines.append("{not json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        with self.assertRaises(JournalError):
            Journal(path, fsync=False).load()


class ProfileFuzzTest(unittest.TestCase):
    def test_random_profiles_raise_config_or_skill_errors(self):
        from zhike.execution.errors import SkillProfileUnknown

        rng = random.Random(SEED + 4)
        config = helpers.example_config()
        config["skills"] = dict(config["skills"], profiles={})
        for index in range(20):
            profile = {
                "profile_id": f"fuzz_{index}",
                "skill": _junk(rng),
                "stages": _junk(rng),
            }
            registry = config["skills"]["profiles"]
            registry[profile["profile_id"]] = profile
            try:
                skill_mod.load_skill_profile(profile["profile_id"], config)
            except (ConfigError, SkillProfileUnknown):
                pass


class HealthFuzzTest(unittest.TestCase):
    def test_random_status_never_crashes(self):
        rng = random.Random(SEED + 5)
        for _ in range(40):
            status = {
                "armed": _junk(rng), "stopped": _junk(rng),
                "planning": _junk(rng), "last_plan_error": _junk(rng),
                "plan": _junk(rng), "downstream": _junk(rng),
            }
            grippers = {"arms": {"left": {"phase": _junk(rng), "held": _junk(rng),
                                        "aborted": _junk(rng)}}}
            alerts = evaluate_alerts(status=status, grippers=grippers, in_flight=[],
                                     unknown_commands=0, progress_stalled_s=None,
                                     config={}, now_ms=0)
            self.assertIsInstance(alerts, list)
            for alert in alerts:
                self.assertIs(alert["advisory_only"], True)


if __name__ == "__main__":
    unittest.main()
