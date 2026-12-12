import json
from pathlib import Path
import tempfile
import unittest

from ubuntu_edition.config import ConfigError, load_config, public_config


class ConfigTests(unittest.TestCase):
    def test_defaults_are_dry_run(self):
        config = load_config()
        self.assertEqual(config.camera.backend, "ros2_service")
        self.assertEqual(config.camera.camera, "head")
        self.assertTrue(config.physbrain.dry_run)

    def test_example_config_loads(self):
        path = Path(__file__).resolve().parents[2] / "ubuntu_edition" / "config.example.json"
        config = load_config(path)
        self.assertTrue(config.physbrain.dry_run)
        self.assertEqual(config.physbrain.token, "")

    def test_unknown_top_level_field_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"camera": {"backend": "none"}, "extra": 1}), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_file_backend_requires_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"camera": {"backend": "file"}}), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_bad_backend_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"camera": {"backend": "usb"}}), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_bad_timeout_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"camera": {"backend": "none", "timeout_s": 0}}), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_mcp_camera_backend_loads(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"camera": {
                "backend": "mcp", "camera": "head", "max_width": 640,
                "quality": 90, "max_age_s": 2.5,
                "mcp_url": "http://127.0.0.1:8765/mcp",
            }}), encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.camera.backend, "mcp")
            self.assertEqual(config.camera.max_width, 640)
            self.assertEqual(config.camera.quality, 90)
            self.assertEqual(config.camera.max_age_s, 2.5)

    def test_bad_camera_mcp_fields_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            for camera in ({"backend": "mcp", "max_width": -1},
                           {"backend": "mcp", "quality": 0},
                           {"backend": "mcp", "max_age_s": 0},
                           {"backend": "mcp", "mcp_url": "127.0.0.1:8765"}):
                path.write_text(json.dumps({"camera": camera}), encoding="utf-8")
                with self.assertRaises(ConfigError):
                    load_config(path)

    def test_bad_url_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "config.json"
            path.write_text(json.dumps({"physbrain": {"url": "127.0.0.1:8800"}}), encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_public_config_redacts_token(self):
        config = load_config()
        config = config.__class__(camera=config.camera,
                                  physbrain=config.physbrain.__class__(token="secret"),
                                  frame_save_dir=config.frame_save_dir)
        self.assertEqual(public_config(config)["physbrain"]["token"], "***")
        self.assertNotIn("secret", json.dumps(public_config(config)))


if __name__ == "__main__":
    unittest.main()
