"""一键巡检：能力 + 探测 + health + 样例任务 + 账本，结论可复核。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import selfcheck  # noqa: E402


class SelfcheckTest(unittest.TestCase):
    def _config(self, **overrides) -> dict:
        config = helpers.example_config()
        config["mock"] = dict(config.get("mock") or {}, **overrides)
        return config

    def test_example_config_passes_end_to_end(self):
        report = selfcheck.run_selfcheck(
            self._config(head_camera="realsense", armed=False))
        self.assertTrue(report["ok"], report["blockers"])
        steps = {step["step"]: step for step in report["steps"]}
        for name in ("capabilities", "probe", "submit", "execute", "health", "journal"):
            self.assertIn(name, steps)
        self.assertEqual(report["command"]["feedback"]["state"], "completed")
        self.assertGreaterEqual(report["journal"]["commands"], 1)
        self.assertEqual(report["journal"]["unknown"], 0)
        self.assertEqual(report["probe"]["summary"]["block"], 0)

    def test_depth_gap_becomes_blocker(self):
        report = selfcheck.run_selfcheck(self._config(head_camera="usb_cam",
                                                      armed=False))
        self.assertFalse(report["ok"])
        self.assertTrue(any("探测" in text or "深度" in text
                            for text in report["blockers"]))
        depth = [item for item in report["probe"]["items"] if item["id"] == "depth"][0]
        self.assertEqual(depth["status"], "block")

    def test_single_arm_when_dual_disabled(self):
        config = self._config(head_camera="realsense", armed=False)
        config["capabilities"] = dict(config.get("capabilities") or {},
                                      supports_dual_transfer=False)
        report = selfcheck.run_selfcheck(config)
        self.assertTrue(report["ok"], report["blockers"])
        command = report["command"]
        self.assertEqual(command["accepted"]["state"], "accepted")
        self.assertEqual(len(command["feedback"]["task_results"]), 1)

    def test_task_failure_is_reported(self):
        config = self._config(head_camera="realsense", armed=False)
        config["mock"] = dict(config["mock"], injections=[
            {"effect": "reject", "stage_kind": "gripper_close", "task_id": "selfcheck_red",
             "reason": "mock: selfcheck 注入失败"},
        ])
        report = selfcheck.run_selfcheck(config)
        self.assertFalse(report["ok"])
        execute = [step for step in report["steps"] if step["step"] == "execute"][0]
        self.assertEqual(execute["status"], "blocked")
        self.assertIn("失败", execute["detail"])

    def test_markdown_report_has_sections(self):
        report = selfcheck.run_selfcheck(self._config(head_camera="realsense",
                                                      armed=False))
        markdown = selfcheck.render_markdown(report)
        self.assertIn("执行版块离线巡检报告", markdown)
        self.assertIn("# 只读探测报告", markdown)
        self.assertIn("能力清单（未验证项保持 false）", markdown)
        self.assertIn("mock 巡检通过不代表真机可用", markdown)

    def test_cli_writes_json_and_markdown(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-selfcheck-cli-")
        config_path = os.path.join(tmpdir, "config.json")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(self._config(head_camera="realsense", armed=False), handle)
        json_out = os.path.join(tmpdir, "report.json")
        md_out = os.path.join(tmpdir, "report.md")
        code = selfcheck.main(["--config", config_path, "--json", json_out,
                               "--out", md_out])
        self.assertEqual(code, 0)
        with open(json_out, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        self.assertTrue(payload["ok"])
        with open(md_out, "r", encoding="utf-8") as handle:
            self.assertIn("执行版块离线巡检报告", handle.read())

    def test_cli_exit_code_nonzero_when_blocked(self):
        tmpdir = tempfile.mkdtemp(prefix="zhike-selfcheck-cli2-")
        config_path = os.path.join(tmpdir, "config.json")
        with open(config_path, "w", encoding="utf-8") as handle:
            json.dump(self._config(head_camera="usb_cam"), handle)
        code = selfcheck.main(["--config", config_path, "--out",
                               os.path.join(tmpdir, "r.md")])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
