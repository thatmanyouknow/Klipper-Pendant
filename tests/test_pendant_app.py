from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "src" / "pendant_app.py"


def load_app(config_path: Path):
    evdev = types.ModuleType("evdev")

    class DummyInputDevice:
        pass

    class DummyEcodes:
        LED_NUML = 0
        EV_LED = 17
        EV_KEY = 1

    evdev.InputDevice = DummyInputDevice
    evdev.categorize = lambda event: event
    evdev.ecodes = DummyEcodes()

    module_name = f"pendant_app_test_{id(config_path)}"
    spec = importlib.util.spec_from_file_location(module_name, APP_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)

    with mock.patch.dict(
        os.environ,
        {
            "KLIPPER_PENDANT_CONFIG": str(config_path),
            "KLIPPER_PENDANT_INDEX": str(ROOT / "web" / "index.html"),
        },
        clear=False,
    ), mock.patch.dict(sys.modules, {"evdev": evdev}):
        spec.loader.exec_module(module)
    return module


class PendantTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.config_path = Path(self.tempdir.name) / "config.json"
        self.app = load_app(self.config_path)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_migrate_creates_complete_default_config(self):
        self.app.migrate_config()
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data["pendant_config_version"], self.app.CONFIG_VERSION)
        self.assertEqual(set(data["buttons"]), set(self.app.LAYOUT_KEYS))
        self.assertEqual(data["jog_steps"], [0.1, 1.0, 10.0])
        self.assertRegex(data["screen_pin"], r"^\d{6}$")

    def test_public_config_hides_pin(self):
        self.app.migrate_config()
        public = self.app.public_config()
        self.assertNotIn("screen_pin", public)

    def test_v6_migration_preserves_custom_buttons(self):
        old = self.app.normalize_config(self.app.DEFAULT_CONFIG, preserve_pin="246810")
        old["pendant_config_version"] = 6
        old.pop("display", None)
        old["buttons"]["KEY_KP8"]["label"] = "CUSTOM UP"
        self.config_path.write_text(json.dumps(old), encoding="utf-8")
        self.app.migrate_config()
        migrated = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(migrated["buttons"]["KEY_KP8"]["label"], "CUSTOM UP")
        self.assertIn("display", migrated)
        self.assertFalse(migrated["display"]["enabled"])

    def test_normalize_clamps_unsafe_values(self):
        raw = {
            "port": 1,
            "confirmation_seconds": 99,
            "jog_steps": [-4, 0, 0.01, 500, "bad"],
            "buttons": {
                "KEY_KP6": {
                    "label": "Right",
                    "action_type": "jog",
                    "jog": {"x": 20, "y": -20, "z": 0},
                    "feedrate": 999999,
                }
            },
        }
        normalized = self.app.normalize_config(raw, preserve_pin="246810")
        self.assertEqual(normalized["port"], 1025)
        self.assertEqual(normalized["confirmation_seconds"], 10.0)
        self.assertEqual(normalized["jog_steps"], [0.01])
        self.assertEqual(normalized["screen_pin"], "246810")
        right = normalized["buttons"]["KEY_KP6"]
        self.assertEqual(right["jog"]["x"], 1.0)
        self.assertEqual(right["jog"]["y"], -1.0)
        self.assertEqual(right["feedrate"], 30000)

    def test_confirmation_requires_same_key_and_source_twice(self):
        self.app.atomic_save_config(self.app.normalize_config(self.app.DEFAULT_CONFIG))
        self.assertFalse(self.app.confirmation_passed("KEY_ESC", "physical", "Home", True))
        self.assertFalse(self.app.confirmation_passed("KEY_ESC", "screen", "Home", True))
        self.assertTrue(self.app.confirmation_passed("KEY_ESC", "screen", "Home", True))

    def test_tm1637_step_format(self):
        self.assertEqual(self.app.format_jog_step(0.01), "00:01")
        self.assertEqual(self.app.format_jog_step(0.1), "00:10")
        self.assertEqual(self.app.format_jog_step(1.0), "01:00")
        self.assertEqual(self.app.format_jog_step(10.0), "10:00")
        self.assertEqual(self.app.format_jog_step(1.0, colon=False), "0100")

    def test_display_config_is_validated(self):
        normalized = self.app.normalize_config({
            "display": {
                "enabled": True,
                "clk_gpio": 99,
                "dio_gpio": 99,
                "brightness": 42,
                "test_seconds": 99,
            }
        }, preserve_pin="246810")
        display = normalized["display"]
        self.assertTrue(display["enabled"])
        self.assertEqual(display["clk_gpio"], 27)
        self.assertEqual(display["dio_gpio"], 17)
        self.assertEqual(display["brightness"], 7)
        self.assertEqual(display["test_seconds"], 10.0)

    def test_dangerous_commands_are_marked_for_confirmation(self):
        confirm, safety = self.app.command_safety("M112", "Emergency stop")
        self.assertTrue(confirm)
        self.assertEqual(safety, "dangerous")


if __name__ == "__main__":
    unittest.main()
