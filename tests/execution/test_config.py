"""配置与构造错误：未配置就明确报错，参数非法抛 ValueError，绝不静默降级。"""

from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

import helpers  # noqa: E402

from zhike.execution import RobotAdapter  # noqa: E402
from zhike.execution.drivers import create_driver  # noqa: E402
from zhike.execution.drivers.organizer import OrganizerDriver  # noqa: E402
from zhike.execution.errors import ConfigError, DriverNotConfigured  # noqa: E402


class ConfigTest(unittest.TestCase):
    def test_real_mode_without_gateway_is_explicit_error(self):
        config = helpers.example_config()
        config["mode"] = "mcp"
        config["driver"] = "mcp"
        config.pop("gateway", None)
        with self.assertRaises(ConfigError):
            RobotAdapter(config)

    def test_organizer_without_gateway_is_driver_not_configured(self):
        config = helpers.example_config()
        config["driver"] = "organizer"
        with self.assertRaises(DriverNotConfigured) as ctx:
            create_driver(config)
        self.assertIn("organizer", str(ctx.exception))

    def test_unknown_driver_is_rejected(self):
        config = helpers.example_config()
        config["driver"] = "ros1_serial"
        with self.assertRaises(ConfigError):
            create_driver(config)

    def test_missing_skill_whitelist_is_rejected(self):
        config = helpers.example_config()
        config["skills"] = {"dir": config["skills"]["dir"]}
        config.pop("skill_profiles", None)
        with self.assertRaises(ConfigError):
            RobotAdapter(config)

    def test_bad_protocol_version_is_rejected(self):
        config = helpers.example_config()
        config["protocol_version"] = "2.0"
        with self.assertRaises(ConfigError):
            RobotAdapter(config)

    def test_bad_submission_mode_is_rejected(self):
        config = helpers.example_config()
        config["motion_submission_mode"] = "two_threads"
        config["journal"] = {"path": os.path.join(HERE, "_tmp_cfg.jsonl")}
        with self.assertRaises(ConfigError):
            RobotAdapter(config)

    def test_bad_speed_limits_are_rejected(self):
        config = helpers.example_config()
        config["limits"] = {"speed_scale_min": 0.6, "speed_scale_max": 0.2}
        with self.assertRaises(ConfigError):
            RobotAdapter(config)


class ArgumentTest(unittest.TestCase):
    def setUp(self):
        self.adapter, self.clock, self.config = helpers.make_adapter()

    def tearDown(self):
        self.adapter.close()

    def test_submit_requires_dict(self):
        with self.assertRaises(ValueError):
            self.adapter.submit("not a command")

    def test_poll_requires_command_id(self):
        with self.assertRaises(ValueError):
            self.adapter.poll("")
        with self.assertRaises(ValueError):
            self.adapter.poll("cmd", now_ms="soon")

    def test_request_stop_requires_command_id(self):
        with self.assertRaises(ValueError):
            self.adapter.request_stop(None)

    def test_inspect_requires_dict(self):
        with self.assertRaises(ValueError):
            self.adapter.inspect_artifact("raw.json")

    def test_arm_requires_human_confirm(self):
        result = self.adapter.arm(False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "NOT_ARMED")
        ok = self.adapter.arm(True)
        self.assertTrue(ok["ok"])
        self.assertTrue(ok["armed"])

    def test_recovered_commands_empty_on_fresh_journal(self):
        self.assertEqual(self.adapter.recovered_commands(), [])

    def test_context_manager_closes(self):
        adapter, clock, config = helpers.make_adapter()
        with adapter:
            caps = adapter.capabilities()
            self.assertEqual(caps["mode"], "mock")


if __name__ == "__main__":
    unittest.main()
