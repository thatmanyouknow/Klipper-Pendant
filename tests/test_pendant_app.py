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
    evdev.list_devices = lambda: []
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

    def _status(self, print_state, printer_state="ready", homed="xyz"):
        return {
            "webhooks": {"state": printer_state},
            "print_stats": {"state": print_state},
            "toolhead": {"homed_axes": homed},
        }

    def test_idle_buttons_work_after_print_complete_or_cancelled(self):
        jog = self.app.DEFAULT_BUTTONS["KEY_KP8"]
        for state in ("standby", "complete", "cancelled"):
            ok, reason = self.app.verify_common_safety(jog, self._status(state), "Up")
            self.assertTrue(ok, f"{state}: {reason}")

    def test_idle_buttons_still_blocked_while_printing_paused_or_error(self):
        jog = self.app.DEFAULT_BUTTONS["KEY_KP8"]
        for state in ("printing", "paused", "error"):
            ok, _ = self.app.verify_common_safety(jog, self._status(state), "Up")
            self.assertFalse(ok, state)

    def test_print_only_buttons_not_widened_by_idle_states(self):
        pause = self.app.DEFAULT_BUTTONS["KEY_KPSLASH"]
        cancel = self.app.DEFAULT_BUTTONS["KEY_KPENTER"]
        for state in ("standby", "complete", "cancelled"):
            self.assertFalse(self.app.verify_common_safety(pause, self._status(state), "Pause")[0], state)
            self.assertFalse(self.app.verify_common_safety(cancel, self._status(state), "Cancel")[0], state)

    def test_button_that_names_complete_explicitly_still_works(self):
        action = {"allowed_states": ["complete"]}
        self.assertTrue(self.app.verify_common_safety(action, self._status("complete"), "X")[0])
        self.assertFalse(self.app.verify_common_safety(action, self._status("standby"), "X")[0])

    def test_homed_and_klipper_ready_checks_still_apply_when_idle(self):
        qgl = self.app.DEFAULT_BUTTONS["KEY_TAB"]
        self.assertFalse(self.app.verify_common_safety(qgl, self._status("complete", homed="xy"), "QGL")[0])
        self.assertFalse(self.app.verify_common_safety(qgl, self._status("complete", printer_state="shutdown"), "QGL")[0])

    def test_zero_burst_detector(self):
        det = self.app.ZeroBurstDetector()
        self.assertFalse(det.feed(0.00))
        self.assertFalse(det.feed(0.05))
        self.assertTrue(det.feed(0.10))
        # resets after firing, so two more presses are not enough
        self.assertFalse(det.feed(0.15))
        self.assertFalse(det.feed(0.20))
        self.assertTrue(det.feed(0.25))

    def test_zero_burst_detector_ignores_slow_or_single_presses(self):
        det = self.app.ZeroBurstDetector()
        self.assertFalse(det.feed(0.0))
        self.assertFalse(det.feed(5.0))
        self.assertFalse(det.feed(10.0))
        self.assertFalse(det.feed(10.1))
        self.assertTrue(det.feed(10.2))

    def test_find_companion_keyboard_path(self):
        devices = [
            ("/dev/input/event0", "DaKai 2.4G RX"),
            ("/dev/input/event1", "DaKai 2.4G RX Mouse"),
            ("/dev/input/event3", "DaKai 2.4G RX Consumer Control"),
            ("/dev/input/event5", "DaKai 2.4G RX Keyboard"),
            ("/dev/input/event6", "UVC Camera (046d:081b)"),
        ]
        self.assertEqual(
            self.app.find_companion_keyboard_path("DaKai 2.4G RX", devices),
            "/dev/input/event5",
        )
        self.assertIsNone(self.app.find_companion_keyboard_path("Other Pad", devices))

    def _run_companion(self, events):
        """Replay events through companion_worker; return (registered keys, led writes)."""
        app = self.app

        class Ev:
            def __init__(self, type_, code, value, keycode=None):
                self.type, self.code, self.value = type_, code, value
                self.keystate = value
                self.key_down = 1
                self.keycode = keycode

        class Stop(BaseException):
            pass

        led_writes = []

        class FakeDevice:
            name = "DaKai 2.4G RX Keyboard"

            def __init__(self, path):
                self.path = path

            def set_led(self, code, value):
                led_writes.append((code, value))

            def grab(self):
                pass

            def ungrab(self):
                pass

            def close(self):
                pass

            def read_loop(self):
                for item in events:
                    yield Ev(*item)
                raise Stop()

        registered = []
        app._state["device_name"] = "DaKai 2.4G RX"
        with mock.patch.object(app, "InputDevice", FakeDevice), \
                mock.patch.object(app, "list_devices", lambda: ["/dev/input/event5"]), \
                mock.patch.object(app, "register_key_event", lambda key, source, execute=True: registered.append((key, source, execute))):
            try:
                app.companion_worker()
            except Stop:
                pass
        return registered, led_writes

    def test_companion_turns_000_burst_into_y_home(self):
        K = self.app.ecodes.EV_KEY
        # What the pad really sent with Num Lock on: KEY_NUMLOCK, then 3 x KEY_KP0.
        registered, _ = self._run_companion([
            (K, 69, 1, "KEY_NUMLOCK"),
            (K, 82, 1, "KEY_KP0"),
            (K, 82, 1, "KEY_KP0"),
            (K, 82, 1, "KEY_KP0"),
        ])
        self.assertEqual(registered, [("KEY_COMMA", "physical", True)])

    def test_companion_ignores_num_lock_and_lone_zero(self):
        K = self.app.ecodes.EV_KEY
        registered, _ = self._run_companion([
            (K, 69, 1, "KEY_NUMLOCK"),
            (K, 82, 1, "KEY_KP0"),
            (K, 82, 0, "KEY_KP0"),  # release is ignored
        ])
        self.assertEqual(registered, [])

    def test_companion_keeps_num_lock_led_off(self):
        L = self.app.ecodes.EV_LED
        _, led_writes = self._run_companion([(L, self.app.ecodes.LED_NUML, 1, None)])
        # once at start-up, once in response to the LED turning on
        self.assertEqual(led_writes, [(self.app.ecodes.LED_NUML, 0)] * 2)

    def test_dangerous_commands_are_marked_for_confirmation(self):
        confirm, safety = self.app.command_safety("M112", "Emergency stop")
        self.assertTrue(confirm)
        self.assertEqual(safety, "dangerous")


if __name__ == "__main__":
    unittest.main()
