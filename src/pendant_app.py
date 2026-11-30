#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
import os
import secrets
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from evdev import InputDevice, categorize, ecodes, list_devices

SOURCE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SOURCE_DIR.parent
APP_VERSION = "1.2.0"
CONFIG_PATH = Path(
    os.environ.get("KLIPPER_PENDANT_CONFIG", PROJECT_ROOT / "config.json")
).expanduser()
INDEX_PATH = Path(
    os.environ.get("KLIPPER_PENDANT_INDEX", PROJECT_ROOT / "web" / "index.html")
).expanduser()
CONFIG_VERSION = 7

LAYOUT_KEYS = [
    "KEY_ESC", "KEY_TAB", "KEY_EQUAL", "FN",
    "NUMLOCK", "KEY_KPSLASH", "KEY_KPASTERISK", "KEY_BACKSPACE",
    "KEY_KP7", "KEY_KP8", "KEY_KP9", "KEY_KPMINUS",
    "KEY_KP4", "KEY_KP5", "KEY_KP6", "KEY_KPPLUS",
    "KEY_KP1", "KEY_KP2", "KEY_KP3", "KEY_KPENTER",
    "KEY_KP0", "KEY_COMMA", "KEY_KPDOT",
]

ALLOWED_ACTIONS = {
    "none", "jog", "step", "home", "gcode", "park",
    "pause", "resume", "cancel", "emergency_stop",
}
ALLOWED_PRINT_STATES = {"standby", "printing", "paused", "complete", "cancelled", "error", "any"}
IDLE_AFTER_PRINT_STATES = {"complete", "cancelled"}


def button(
    label: str,
    action_type: str,
    *,
    command: str = "",
    allowed_states: list[str] | None = None,
    require_homed: str = "",
    confirm: bool = False,
    jog: dict[str, float] | None = None,
    axis: str = "",
    feedrate: int | None = None,
    physical_available: bool = True,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "label": label,
        "action_type": action_type,
        "command": command,
        "allowed_states": allowed_states or ["standby"],
        "require_homed": require_homed,
        "confirm": confirm,
        "jog": jog or {"x": 0.0, "y": 0.0, "z": 0.0},
        "axis": axis,
        "physical_available": physical_available,
    }
    if feedrate is not None:
        data["feedrate"] = feedrate
    return data


DEFAULT_BUTTONS: dict[str, dict[str, Any]] = {
    "KEY_ESC": button("Home All ×2", "gcode", command="G28", confirm=True),
    "KEY_TAB": button(
        "QGL ×2",
        "gcode",
        command="QUAD_GANTRY_LEVEL\nG28 Z",
        require_homed="xyz",
        confirm=True,
    ),
    "KEY_EQUAL": button("Park", "park", require_homed="xy"),
    "FN": button("Fn (screen)", "none", physical_available=False),

    "NUMLOCK": button("Num (screen)", "none", physical_available=False),
    "KEY_KPSLASH": button("Pause", "pause", allowed_states=["printing"]),
    "KEY_KPASTERISK": button("Resume", "resume", allowed_states=["paused"]),
    "KEY_BACKSPACE": button("Z+", "jog", jog={"x": 0.0, "y": 0.0, "z": 1.0}, feedrate=600),

    "KEY_KP7": button("↖", "jog", jog={"x": -1.0, "y": 1.0, "z": 0.0}, feedrate=3000),
    "KEY_KP8": button("↑", "jog", jog={"x": 0.0, "y": 1.0, "z": 0.0}, feedrate=3000),
    "KEY_KP9": button("↗", "jog", jog={"x": 1.0, "y": 1.0, "z": 0.0}, feedrate=3000),
    "KEY_KPMINUS": button("Z−", "jog", jog={"x": 0.0, "y": 0.0, "z": -1.0}, feedrate=600),

    "KEY_KP4": button("←", "jog", jog={"x": -1.0, "y": 0.0, "z": 0.0}, feedrate=3000),
    "KEY_KP5": button("STEP", "step", allowed_states=["any"]),
    "KEY_KP6": button("→", "jog", jog={"x": 1.0, "y": 0.0, "z": 0.0}, feedrate=3000),
    "KEY_KPPLUS": button("E-STOP ×2", "emergency_stop", allowed_states=["any"], confirm=True),

    "KEY_KP1": button("↙", "jog", jog={"x": -1.0, "y": -1.0, "z": 0.0}, feedrate=3000),
    "KEY_KP2": button("↓", "jog", jog={"x": 0.0, "y": -1.0, "z": 0.0}, feedrate=3000),
    "KEY_KP3": button("↘", "jog", jog={"x": 1.0, "y": -1.0, "z": 0.0}, feedrate=3000),
    "KEY_KPENTER": button(
        "Cancel ×2", "cancel", allowed_states=["printing", "paused"], confirm=True
    ),

    "KEY_KP0": button("Home X ×2", "home", axis="X", confirm=True),
    "KEY_COMMA": button("Home Y ×2", "home", axis="Y", confirm=True),
    "KEY_KPDOT": button("Home Z ×2", "home", axis="Z", confirm=True),
}

DEFAULT_CONFIG: dict[str, Any] = {
    "pendant_config_version": CONFIG_VERSION,
    "device_path": "/dev/input/by-id/usb-DaKai_2.4G_RX-event-kbd",
    "port": 7127,
    "moonraker_url": "http://127.0.0.1:7125",
    "jog_steps": [0.1, 1.0, 10.0],
    "jog_step_index": 0,
    "confirmation_seconds": 3.0,
    "screen_controls_enabled": True,
    "screen_pin": "",
    "display": {
        "enabled": False,
        "driver": "tm1637",
        "clk_gpio": 17,
        "dio_gpio": 27,
        "brightness": 4,
        "colon": True,
        "test_seconds": 2.0,
    },
    "buttons": DEFAULT_BUTTONS,
}

_state_lock = threading.RLock()
_command_lock = threading.Lock()
_auth_lock = threading.Lock()
_auth_tokens: dict[str, tuple[float, str]] = {}
_command_catalog_lock = threading.Lock()
_command_catalog_cache: dict[str, Any] | None = None
_command_catalog_cached_at = 0.0
COMMAND_CATALOG_TTL = 60.0
_display_wake = threading.Event()
_display_test_lock = threading.Lock()
_display_test_until = 0.0

DANGEROUS_COMMANDS = {
    "M112", "RESTART", "FIRMWARE_RESTART", "SAVE_CONFIG",
    "SHUTDOWN_MACHINE", "REBOOT", "POWEROFF", "FORCE_MOVE",
    "SET_KINEMATIC_POSITION", "SET_STEPPER_ENABLE",
}
CONFIRM_RECOMMENDED_COMMANDS = {
    "G28", "QUAD_GANTRY_LEVEL", "Z_TILT_ADJUST", "BED_MESH_CALIBRATE",
    "PID_CALIBRATE", "PROBE_CALIBRATE", "DELTA_CALIBRATE",
    "SCREWS_TILT_CALCULATE", "CANCEL_PRINT",
}

_state: dict[str, Any] = {
    "sequence": 0,
    "result_sequence": 0,
    "last_key": None,
    "last_label": None,
    "last_command": None,
    "last_source": None,
    "last_time": None,
    "device_connected": False,
    "device_name": None,
    "error": None,
    "printer_state": "unknown",
    "print_state": "unknown",
    "homed_axes": "",
    "position": [0.0, 0.0, 0.0, 0.0],
    "axis_minimum": [0.0, 0.0, 0.0, 0.0],
    "axis_maximum": [0.0, 0.0, 0.0, 0.0],
    "printer_error": None,
    "last_live_result": None,
    "jog_step": 0.1,
    "jog_steps": [0.1, 1.0, 10.0],
    "pending_key": None,
    "pending_source": None,
    "pending_until": 0.0,
    "action_busy": False,
    "action_name": None,
    "display_enabled": False,
    "display_connected": False,
    "display_text": "",
    "display_error": None,
}


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("buttons"), dict):
        raise ValueError("config.json must contain a buttons object")
    return data


def atomic_save_config(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = CONFIG_PATH.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(CONFIG_PATH)
    try:
        CONFIG_PATH.chmod(0o640)
    except OSError:
        pass


def normalize_button(key: str, raw: Any) -> dict[str, Any]:
    base = copy.deepcopy(DEFAULT_BUTTONS.get(key, button(key, "none")))
    if not isinstance(raw, dict):
        return base

    label = str(raw.get("label", base["label"]))[:40]
    action_type = str(raw.get("action_type", base["action_type"]))
    if action_type not in ALLOWED_ACTIONS:
        action_type = "none"

    command = str(raw.get("command", base.get("command", "")))[:5000]
    allowed_raw = raw.get("allowed_states", base.get("allowed_states", ["standby"]))
    if not isinstance(allowed_raw, list):
        allowed_raw = ["standby"]
    allowed_states = [str(state) for state in allowed_raw if str(state) in ALLOWED_PRINT_STATES]
    if not allowed_states:
        allowed_states = ["standby"]

    require_homed = "".join(axis for axis in "xyz" if axis in str(raw.get("require_homed", "")).lower())
    axis = str(raw.get("axis", base.get("axis", ""))).upper()
    if axis not in {"", "X", "Y", "Z"}:
        axis = ""

    jog_raw = raw.get("jog", base.get("jog", {}))
    if not isinstance(jog_raw, dict):
        jog_raw = {}
    jog: dict[str, float] = {}
    for axis_name in ("x", "y", "z"):
        try:
            value = float(jog_raw.get(axis_name, 0.0))
        except (TypeError, ValueError):
            value = 0.0
        jog[axis_name] = max(-1.0, min(1.0, value))

    result = {
        "label": label,
        "action_type": action_type,
        "command": command,
        "allowed_states": allowed_states,
        "require_homed": require_homed,
        "confirm": bool(raw.get("confirm", base.get("confirm", False))),
        "jog": jog,
        "axis": axis,
        "physical_available": bool(base.get("physical_available", True)),
    }

    try:
        result["feedrate"] = max(60, min(30000, int(raw.get("feedrate", base.get("feedrate", 3000)))))
    except (TypeError, ValueError):
        result["feedrate"] = int(base.get("feedrate", 3000))
    return result


def generate_screen_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def normalize_config(raw: Any, *, preserve_pin: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}

    data = copy.deepcopy(DEFAULT_CONFIG)
    data["device_path"] = str(raw.get("device_path", data["device_path"]))[:500]
    data["moonraker_url"] = str(raw.get("moonraker_url", data["moonraker_url"]))[:500]

    try:
        data["port"] = max(1025, min(65535, int(raw.get("port", data["port"]))))
    except (TypeError, ValueError):
        pass

    steps: list[float] = []
    raw_steps = raw.get("jog_steps", data["jog_steps"])
    if isinstance(raw_steps, list):
        for value in raw_steps[:10]:
            try:
                step = float(value)
            except (TypeError, ValueError):
                continue
            if 0.001 <= step <= 100.0:
                steps.append(step)
    data["jog_steps"] = steps or [0.1, 1.0, 10.0]

    try:
        data["jog_step_index"] = int(raw.get("jog_step_index", 0)) % len(data["jog_steps"])
    except (TypeError, ValueError):
        data["jog_step_index"] = 0

    try:
        data["confirmation_seconds"] = max(1.0, min(10.0, float(raw.get("confirmation_seconds", 3.0))))
    except (TypeError, ValueError):
        pass

    data["screen_controls_enabled"] = bool(raw.get("screen_controls_enabled", True))
    candidate_pin = str(preserve_pin if preserve_pin is not None else raw.get("screen_pin", ""))
    data["screen_pin"] = candidate_pin if 4 <= len(candidate_pin) <= 12 and candidate_pin.isdigit() else generate_screen_pin()

    display_raw = raw.get("display", {})
    if not isinstance(display_raw, dict):
        display_raw = {}
    display = copy.deepcopy(DEFAULT_CONFIG["display"])
    display["enabled"] = bool(display_raw.get("enabled", display["enabled"]))
    display["driver"] = "tm1637"

    def normalized_gpio(name: str, fallback: int) -> int:
        try:
            value = int(display_raw.get(name, fallback))
        except (TypeError, ValueError):
            return fallback
        return max(0, min(27, value))

    display["clk_gpio"] = normalized_gpio("clk_gpio", 17)
    display["dio_gpio"] = normalized_gpio("dio_gpio", 27)
    if display["clk_gpio"] == display["dio_gpio"]:
        display["dio_gpio"] = 27 if display["clk_gpio"] != 27 else 17
    try:
        display["brightness"] = max(0, min(7, int(display_raw.get("brightness", 4))))
    except (TypeError, ValueError):
        display["brightness"] = 4
    display["colon"] = bool(display_raw.get("colon", True))
    try:
        display["test_seconds"] = max(0.5, min(10.0, float(display_raw.get("test_seconds", 2.0))))
    except (TypeError, ValueError):
        display["test_seconds"] = 2.0
    data["display"] = display
    data["pendant_config_version"] = CONFIG_VERSION

    raw_buttons = raw.get("buttons", {})
    if not isinstance(raw_buttons, dict):
        raw_buttons = {}
    data["buttons"] = {
        key: normalize_button(key, raw_buttons.get(key, DEFAULT_BUTTONS[key]))
        for key in LAYOUT_KEYS
    }
    return data


def migrate_config() -> None:
    if not CONFIG_PATH.exists():
        fresh = normalize_config(copy.deepcopy(DEFAULT_CONFIG))
        atomic_save_config(fresh)
        print(f"Created {CONFIG_PATH} with initial screen PIN {fresh['screen_pin']}")
        return

    current = load_config()
    version = int(current.get("pendant_config_version", 0) or 0)
    if version < CONFIG_VERSION:
        backup = CONFIG_PATH.with_name(f"config.before_v{CONFIG_VERSION}.json")
        if not backup.exists():
            shutil.copy2(CONFIG_PATH, backup)

        if version < 6:
            # Version 6 established the complete, known-safe default map.
            upgraded = copy.deepcopy(DEFAULT_CONFIG)
            for field in ("device_path", "port", "moonraker_url", "jog_steps", "jog_step_index", "screen_pin"):
                if field in current:
                    upgraded[field] = current[field]
        else:
            # Newer migrations preserve the user's complete button map and settings.
            upgraded = current
        atomic_save_config(normalize_config(upgraded, preserve_pin=current.get("screen_pin")))
    else:
        atomic_save_config(normalize_config(current, preserve_pin=current.get("screen_pin")))


def public_config() -> dict[str, Any]:
    data = load_config()
    data.pop("screen_pin", None)
    return data



SEGMENTS: dict[str, int] = {
    " ": 0x00, "-": 0x40,
    "0": 0x3F, "1": 0x06, "2": 0x5B, "3": 0x4F, "4": 0x66,
    "5": 0x6D, "6": 0x7D, "7": 0x07, "8": 0x7F, "9": 0x6F,
    "A": 0x77, "B": 0x7C, "C": 0x39, "D": 0x5E, "E": 0x79,
    "F": 0x71, "G": 0x3D, "H": 0x76, "I": 0x06, "J": 0x1E,
    "L": 0x38, "N": 0x54, "O": 0x5C, "P": 0x73, "R": 0x50,
    "S": 0x6D, "T": 0x78, "U": 0x3E,
}


def format_jog_step(step: float, *, colon: bool = True) -> str:
    """Format millimetres as four hundredths digits, for example 0.1 -> 00:10."""
    scaled = int(round(float(step) * 100.0))
    scaled = max(0, min(9999, scaled))
    digits = f"{scaled:04d}"
    return f"{digits[:2]}:{digits[2:]}" if colon else digits


class TM1637Display:
    """Minimal TM1637 driver using BCM-numbered Raspberry Pi GPIO pins."""

    def __init__(self, clk_gpio: int, dio_gpio: int, brightness: int = 4) -> None:
        try:
            import RPi.GPIO as GPIO  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "RPi.GPIO is unavailable; install the optional Raspberry Pi GPIO package"
            ) from exc

        self.GPIO = GPIO
        self.clk = int(clk_gpio)
        self.dio = int(dio_gpio)
        self.brightness = max(0, min(7, int(brightness)))
        self._delay = 0.00001
        GPIO.setwarnings(False)
        GPIO.setmode(GPIO.BCM)
        GPIO.setup(self.clk, GPIO.OUT, initial=GPIO.HIGH)
        GPIO.setup(self.dio, GPIO.OUT, initial=GPIO.HIGH)
        self.clear()

    def _sleep(self) -> None:
        time.sleep(self._delay)

    def _start(self) -> None:
        gpio = self.GPIO
        gpio.output(self.clk, gpio.HIGH)
        gpio.output(self.dio, gpio.HIGH)
        self._sleep()
        gpio.output(self.dio, gpio.LOW)
        self._sleep()
        gpio.output(self.clk, gpio.LOW)

    def _stop(self) -> None:
        gpio = self.GPIO
        gpio.output(self.clk, gpio.LOW)
        gpio.output(self.dio, gpio.LOW)
        self._sleep()
        gpio.output(self.clk, gpio.HIGH)
        self._sleep()
        gpio.output(self.dio, gpio.HIGH)
        self._sleep()

    def _write_byte(self, value: int) -> None:
        gpio = self.GPIO
        for bit in range(8):
            gpio.output(self.clk, gpio.LOW)
            gpio.output(self.dio, gpio.HIGH if value & (1 << bit) else gpio.LOW)
            self._sleep()
            gpio.output(self.clk, gpio.HIGH)
            self._sleep()
        gpio.output(self.clk, gpio.LOW)
        gpio.setup(self.dio, gpio.IN, pull_up_down=gpio.PUD_UP)
        self._sleep()
        gpio.output(self.clk, gpio.HIGH)
        self._sleep()
        gpio.output(self.clk, gpio.LOW)
        gpio.setup(self.dio, gpio.OUT, initial=gpio.HIGH)

    def _command(self, value: int) -> None:
        self._start()
        self._write_byte(value)
        self._stop()

    def show_segments(self, values: list[int]) -> None:
        data = (values + [0, 0, 0, 0])[:4]
        self._command(0x40)
        self._start()
        self._write_byte(0xC0)
        for value in data:
            self._write_byte(value & 0xFF)
        self._stop()
        self._command(0x88 | self.brightness)

    def show_text(self, value: str, *, colon: bool = False) -> None:
        cleaned = value.replace(":", "").upper()[:4].ljust(4)
        data = [SEGMENTS.get(char, 0x00) for char in cleaned]
        if colon:
            data[1] |= 0x80
        self.show_segments(data)

    def show_step(self, step: float, *, colon: bool = True) -> None:
        shown = format_jog_step(step, colon=False)
        self.show_text(shown, colon=colon)

    def clear(self) -> None:
        self.show_segments([0, 0, 0, 0])

    def close(self) -> None:
        try:
            self.clear()
        except Exception:
            pass
        try:
            self.GPIO.cleanup([self.clk, self.dio])
        except Exception:
            pass


def request_display_refresh() -> None:
    _display_wake.set()


def request_display_test(seconds: float) -> None:
    global _display_test_until
    with _display_test_lock:
        _display_test_until = time.monotonic() + max(0.5, min(10.0, float(seconds)))
    request_display_refresh()


def display_worker() -> None:
    driver: TM1637Display | None = None
    signature: tuple[int, int, int] | None = None
    last_payload: tuple[str, bool] | None = None

    while True:
        try:
            cfg = load_config()
            display = cfg.get("display", {})
            enabled = bool(display.get("enabled", False))
            with _state_lock:
                _state["display_enabled"] = enabled

            if not enabled:
                if driver is not None:
                    driver.close()
                driver = None
                signature = None
                last_payload = None
                with _state_lock:
                    _state["display_connected"] = False
                    _state["display_text"] = ""
                    _state["display_error"] = None
                _display_wake.wait(1.0)
                _display_wake.clear()
                continue

            new_signature = (
                int(display.get("clk_gpio", 17)),
                int(display.get("dio_gpio", 27)),
                int(display.get("brightness", 4)),
            )
            if driver is None or signature != new_signature:
                if driver is not None:
                    driver.close()
                driver = TM1637Display(*new_signature)
                signature = new_signature
                last_payload = None

            colon = bool(display.get("colon", True))
            with _display_test_lock:
                testing = time.monotonic() < _display_test_until

            if testing:
                text_value = "8888"
                shown_value = "88:88" if colon else "8888"
            else:
                steps = [float(value) for value in cfg.get("jog_steps", [0.1, 1.0, 10.0])]
                index = int(cfg.get("jog_step_index", 0)) % len(steps)
                step = steps[index]
                text_value = format_jog_step(step, colon=False)
                shown_value = format_jog_step(step, colon=colon)

            payload = (text_value, colon)
            if payload != last_payload:
                driver.show_text(text_value, colon=colon)
                last_payload = payload

            with _state_lock:
                _state["display_connected"] = True
                _state["display_text"] = shown_value
                _state["display_error"] = None

            _display_wake.wait(0.25 if testing else 1.0)
            _display_wake.clear()
        except Exception as exc:
            if driver is not None:
                driver.close()
            driver = None
            signature = None
            last_payload = None
            with _state_lock:
                _state["display_connected"] = False
                _state["display_error"] = str(exc)
            _display_wake.wait(2.0)
            _display_wake.clear()

def set_result(message: str, error: str | None = None) -> None:
    with _state_lock:
        _state["result_sequence"] += 1
        _state["last_live_result"] = message
        _state["printer_error"] = error


def clear_confirmation() -> None:
    with _state_lock:
        _state["pending_key"] = None
        _state["pending_source"] = None
        _state["pending_until"] = 0.0


def confirmation_passed(key: str, source: str, label: str, required: bool) -> bool:
    if not required:
        clear_confirmation()
        return True

    cfg = load_config()
    window = float(cfg.get("confirmation_seconds", 3.0))
    now = time.monotonic()
    with _state_lock:
        if (
            _state.get("pending_key") == key
            and _state.get("pending_source") == source
            and now <= float(_state.get("pending_until", 0.0))
        ):
            _state["pending_key"] = None
            _state["pending_source"] = None
            _state["pending_until"] = 0.0
            return True

        _state["pending_key"] = key
        _state["pending_source"] = source
        _state["pending_until"] = now + window

    set_result(f"{label} armed: press it again within {window:g} seconds")
    return False


def get_jog_step() -> float:
    cfg = load_config()
    steps = [float(value) for value in cfg.get("jog_steps", [0.1, 1.0, 10.0])]
    index = int(cfg.get("jog_step_index", 0)) % len(steps)
    step = steps[index]
    with _state_lock:
        _state["jog_steps"] = steps
        _state["jog_step"] = step
    return step


def cycle_jog_step() -> None:
    cfg = load_config()
    steps = [float(value) for value in cfg.get("jog_steps", [0.1, 1.0, 10.0])]
    index = (int(cfg.get("jog_step_index", 0)) + 1) % len(steps)
    cfg["jog_step_index"] = index
    atomic_save_config(normalize_config(cfg, preserve_pin=cfg.get("screen_pin")))
    step = steps[index]
    with _state_lock:
        _state["jog_steps"] = steps
        _state["jog_step"] = step
    request_display_refresh()
    set_result(f"Jog step changed to {step:g} mm")


def moonraker_request(path: str, method: str = "GET", payload: dict[str, Any] | None = None, timeout: float = 5.0) -> Any:
    cfg = load_config()
    base_url = str(cfg.get("moonraker_url", "http://127.0.0.1:7125")).rstrip("/")
    body = None
    headers: dict[str, str] = {}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(base_url + path, data=body, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    return json.loads(raw) if raw else None


def unwrap_moonraker_result(reply: Any) -> Any:
    if isinstance(reply, dict) and "result" in reply:
        return reply["result"]
    return reply


def command_category(name: str, description: str, *, is_macro: bool) -> str:
    upper = name.upper()
    combined = f"{upper} {description.upper()}"
    if is_macro:
        return "My macros"
    if upper in DANGEROUS_COMMANDS or any(word in combined for word in ("SHUTDOWN", "RESTART", "FORCE MOVE")):
        return "Dangerous / restart"
    if upper in {"PAUSE", "RESUME", "CANCEL_PRINT", "BASE_PAUSE", "BASE_RESUME", "BASE_CANCEL_PRINT"}:
        return "Print controls"
    if any(word in combined for word in (
        "HOME", "GANTRY", "TILT", "MESH", "PROBE", "CALIBRAT",
        "ENDSTOP", "INPUT_SHAPER", "PID", "SCREWS_TILT",
    )):
        return "Homing and calibration"
    return "Klipper commands"


def command_safety(name: str, description: str) -> tuple[bool, str]:
    upper = name.upper()
    combined = f"{upper} {description.upper()}"
    dangerous = (
        upper in DANGEROUS_COMMANDS
        or any(word in combined for word in ("SHUTDOWN", "FIRMWARE RESTART", "FORCE MOVE"))
    )
    confirm_recommended = (
        dangerous
        or upper in CONFIRM_RECOMMENDED_COMMANDS
        or any(word in combined for word in ("HOME", "CALIBRAT", "GANTRY", "BED MESH"))
    )
    safety = "dangerous" if dangerous else ("confirm" if confirm_recommended else "normal")
    return confirm_recommended, safety


def fetch_command_catalog(*, refresh: bool = False) -> dict[str, Any]:
    """Fetch loaded macros and described commands from Moonraker on demand."""
    global _command_catalog_cache, _command_catalog_cached_at

    now = time.monotonic()
    with _command_catalog_lock:
        if (
            not refresh
            and _command_catalog_cache is not None
            and now - _command_catalog_cached_at < COMMAND_CATALOG_TTL
        ):
            cached = copy.deepcopy(_command_catalog_cache)
            cached["cached"] = True
            return cached

        status = get_live_status()
        printer_state = status.get("webhooks", {}).get("state", "unknown")
        if printer_state != "ready":
            raise RuntimeError(f"Klipper is {printer_state}; fetch after it reports ready")

        object_reply = unwrap_moonraker_result(
            moonraker_request("/printer/objects/list", timeout=10.0)
        )
        help_reply = unwrap_moonraker_result(
            moonraker_request("/printer/gcode/help", timeout=10.0)
        )

        if isinstance(object_reply, dict):
            object_names = object_reply.get("objects", [])
        else:
            object_names = []
        if not isinstance(object_names, list):
            object_names = []
        help_map = help_reply if isinstance(help_reply, dict) else {}

        entries: list[dict[str, Any]] = []
        macro_names: set[str] = set()
        prefix = "gcode_macro "
        for object_name in object_names:
            raw = str(object_name)
            if not raw.lower().startswith(prefix):
                continue
            macro_name = raw[len(prefix):].strip().upper()
            if not macro_name or macro_name in macro_names:
                continue
            macro_names.add(macro_name)
            description = str(help_map.get(macro_name, "G-Code macro"))
            confirm, safety = command_safety(macro_name, description)
            entries.append({
                "name": macro_name,
                "description": description,
                "category": command_category(macro_name, description, is_macro=True),
                "is_macro": True,
                "confirm_recommended": confirm,
                "safety": safety,
            })

        for raw_name, raw_description in help_map.items():
            name = str(raw_name).strip().upper()
            if not name or name in macro_names:
                continue
            description = str(raw_description or "Registered Klipper command")
            confirm, safety = command_safety(name, description)
            entries.append({
                "name": name,
                "description": description,
                "category": command_category(name, description, is_macro=False),
                "is_macro": False,
                "confirm_recommended": confirm,
                "safety": safety,
            })

        category_order = {
            "My macros": 0,
            "Print controls": 1,
            "Homing and calibration": 2,
            "Klipper commands": 3,
            "Dangerous / restart": 4,
        }
        entries.sort(key=lambda item: (
            category_order.get(str(item["category"]), 99),
            str(item["name"]),
        ))

        catalog = {
            "ok": True,
            "entries": entries,
            "macro_count": len(macro_names),
            "command_count": len(entries) - len(macro_names),
            "fetched_at": time.time(),
            "cached": False,
            "note": (
                "Moonraker's G-code help list is not exhaustive; commands without help "
                "descriptions can still be entered manually."
            ),
        }
        _command_catalog_cache = copy.deepcopy(catalog)
        _command_catalog_cached_at = now
        return catalog


def get_live_status() -> dict[str, Any]:
    reply = moonraker_request(
        "/printer/objects/query?webhooks=state,message"
        "&print_stats=state,filename"
        "&toolhead=homed_axes,position,axis_minimum,axis_maximum"
    )
    return reply["result"]["status"]


def refresh_printer_status() -> None:
    try:
        status = get_live_status()
        toolhead = status.get("toolhead", {})
        with _state_lock:
            _state["printer_state"] = status.get("webhooks", {}).get("state", "unknown")
            _state["print_state"] = status.get("print_stats", {}).get("state", "unknown")
            _state["homed_axes"] = toolhead.get("homed_axes", "")
            _state["position"] = toolhead.get("position", [0.0, 0.0, 0.0, 0.0])
            _state["axis_minimum"] = toolhead.get("axis_minimum", [0.0, 0.0, 0.0, 0.0])
            _state["axis_maximum"] = toolhead.get("axis_maximum", [0.0, 0.0, 0.0, 0.0])
            _state["printer_error"] = status.get("webhooks", {}).get("message")
    except Exception as exc:
        with _state_lock:
            _state["printer_state"] = "unreachable"
            _state["printer_error"] = str(exc)


def status_worker() -> None:
    while True:
        refresh_printer_status()
        time.sleep(0.75)


def verify_common_safety(action: dict[str, Any], status: dict[str, Any], label: str) -> tuple[bool, str]:
    printer_state = status.get("webhooks", {}).get("state", "unknown")
    print_state = status.get("print_stats", {}).get("state", "unknown")
    homed_axes = str(status.get("toolhead", {}).get("homed_axes", ""))

    if printer_state != "ready":
        return False, f"{label} blocked: Klipper is {printer_state}"

    allowed = action.get("allowed_states", ["standby"])
    # Klipper leaves print_stats.state at "complete" or "cancelled" after a
    # print ends, until the next print starts or Klipper restarts. The printer
    # is idle at that point, so treat it as "standby" unless the button lists
    # that state itself.
    effective_state = print_state
    if (
        print_state in IDLE_AFTER_PRINT_STATES
        and print_state not in allowed
        and "standby" in allowed
    ):
        effective_state = "standby"
    if "any" not in allowed and effective_state not in allowed:
        return False, f"{label} blocked: print state is {print_state}"

    required = str(action.get("require_homed", "")).lower()
    missing = [axis.upper() for axis in required if axis not in homed_axes]
    if missing:
        return False, f"{label} blocked: {' and '.join(missing)} not homed"

    return True, ""


def run_safe_jog(action: dict[str, Any], label: str) -> None:
    status = get_live_status()
    ok, reason = verify_common_safety(action, status, label)
    if not ok:
        set_result(reason)
        return

    step = get_jog_step()
    jog = action.get("jog", {})
    dx = float(jog.get("x", 0.0)) * step
    dy = float(jog.get("y", 0.0)) * step
    dz = float(jog.get("z", 0.0)) * step
    deltas = [dx, dy, dz]

    if not any(deltas):
        set_result(f"{label}: no jog direction assigned")
        return

    toolhead = status.get("toolhead", {})
    homed_axes = str(toolhead.get("homed_axes", ""))
    required_axes = ["xyz"[index] for index, delta in enumerate(deltas) if delta]
    missing = [axis.upper() for axis in required_axes if axis not in homed_axes]
    if missing:
        set_result(f"{label} blocked: {' and '.join(missing)} not homed")
        return

    position = toolhead.get("position") or []
    minimum = toolhead.get("axis_minimum") or []
    maximum = toolhead.get("axis_maximum") or []
    if len(position) < 3 or len(minimum) < 3 or len(maximum) < 3:
        set_result(f"{label} blocked: position or travel limits unavailable")
        return

    axis_names = ["X", "Y", "Z"]
    for index, delta in enumerate(deltas):
        if not delta:
            continue
        target = float(position[index]) + delta
        if target < float(minimum[index]):
            set_result(f"{label} blocked: {axis_names[index]} minimum limit")
            return
        if target > float(maximum[index]):
            set_result(f"{label} blocked: {axis_names[index]} maximum limit")
            return

    words = []
    if dx:
        words.append(f"X{dx:.3f}")
    if dy:
        words.append(f"Y{dy:.3f}")
    if dz:
        words.append(f"Z{dz:.3f}")
    feedrate = int(action.get("feedrate", 600 if dz else 3000))

    script = (
        "SAVE_GCODE_STATE NAME=PENDANT_JOG\n"
        "G91\n"
        f"G0 {' '.join(words)} F{feedrate}\n"
        "RESTORE_GCODE_STATE NAME=PENDANT_JOG"
    )
    result = moonraker_request("/printer/gcode/script", "POST", {"script": script}, timeout=10.0)
    result_text = result.get("result", result) if isinstance(result, dict) else result
    set_result(f"{label}: moved {step:g} mm per axis ({result_text})")


def run_home(action: dict[str, Any], label: str) -> None:
    axis = str(action.get("axis", "")).upper()
    if axis not in {"X", "Y", "Z"}:
        set_result(f"{label}: no valid home axis assigned")
        return

    status = get_live_status()
    ok, reason = verify_common_safety(action, status, label)
    if not ok:
        set_result(reason)
        return

    homed_axes = str(status.get("toolhead", {}).get("homed_axes", ""))
    if axis == "Z" and not all(item in homed_axes for item in ("x", "y")):
        set_result(f"{label} blocked: home X and Y first")
        return

    result = moonraker_request(
        "/printer/gcode/script", "POST", {"script": f"G28 {axis}"}, timeout=180.0
    )
    result_text = result.get("result", result) if isinstance(result, dict) else result
    set_result(f"{label}: {result_text}")


def run_gcode(action: dict[str, Any], label: str) -> None:
    command = str(action.get("command", "")).strip()
    if not command:
        set_result(f"{label}: no G-code or macro assigned")
        return

    status = get_live_status()
    ok, reason = verify_common_safety(action, status, label)
    if not ok:
        set_result(reason)
        return

    result = moonraker_request(
        "/printer/gcode/script", "POST", {"script": command}, timeout=300.0
    )
    result_text = result.get("result", result) if isinstance(result, dict) else result
    set_result(f"{label}: {result_text}")


def run_park(action: dict[str, Any], label: str) -> None:
    status = get_live_status()
    ok, reason = verify_common_safety(action, status, label)
    if not ok:
        set_result(reason)
        return

    toolhead = status.get("toolhead", {})
    homed_axes = str(toolhead.get("homed_axes", ""))
    if not all(axis in homed_axes for axis in ("x", "y")):
        set_result(f"{label} blocked: X and Y not homed")
        return

    minimum = toolhead.get("axis_minimum") or []
    maximum = toolhead.get("axis_maximum") or []
    if len(minimum) < 2 or len(maximum) < 2:
        set_result(f"{label} blocked: travel limits unavailable")
        return

    center_x = (float(minimum[0]) + float(maximum[0])) / 2.0
    center_y = (float(minimum[1]) + float(maximum[1])) / 2.0
    script = (
        "SAVE_GCODE_STATE NAME=PENDANT_PARK\n"
        "G90\n"
        f"G0 X{center_x:.3f} Y{center_y:.3f} F6000\n"
        "RESTORE_GCODE_STATE NAME=PENDANT_PARK"
    )
    result = moonraker_request("/printer/gcode/script", "POST", {"script": script}, timeout=30.0)
    result_text = result.get("result", result) if isinstance(result, dict) else result
    set_result(f"{label}: X{center_x:.1f} Y{center_y:.1f} ({result_text})")


def run_print_endpoint(action_type: str, action: dict[str, Any], label: str) -> None:
    status = get_live_status()
    ok, reason = verify_common_safety(action, status, label)
    if not ok:
        set_result(reason)
        return

    endpoints = {
        "pause": "/printer/print/pause",
        "resume": "/printer/print/resume",
        "cancel": "/printer/print/cancel",
    }
    result = moonraker_request(endpoints[action_type], "POST", timeout=15.0)
    result_text = result.get("result", result) if isinstance(result, dict) else result
    set_result(f"{label}: {result_text}")


def run_emergency_stop(label: str) -> None:
    try:
        result = moonraker_request("/printer/emergency_stop", "POST", timeout=5.0)
        result_text = result.get("result", result) if isinstance(result, dict) else result
        set_result(f"{label}: {result_text}")
    except Exception as exc:
        set_result(f"{label} failed: {exc}", str(exc))


def execute_action(key: str, source: str, action: dict[str, Any]) -> None:
    label = str(action.get("label", key))
    action_type = str(action.get("action_type", "none"))

    if action_type == "none":
        set_result(f"{label}: no action assigned")
        return

    if not confirmation_passed(key, source, label, bool(action.get("confirm", False))):
        return

    # Emergency stop bypasses the normal command lock so it cannot sit behind
    # a long homing or leveling command. The dedicated Moonraker endpoint is used.
    if action_type == "emergency_stop":
        threading.Thread(target=run_emergency_stop, args=(label,), daemon=True).start()
        return

    def worker() -> None:
        if not _command_lock.acquire(blocking=False):
            set_result(f"{label} blocked: another pendant command is still running")
            return
        with _state_lock:
            _state["action_busy"] = True
            _state["action_name"] = label
        try:
            if action_type == "step":
                cycle_jog_step()
            elif action_type == "jog":
                run_safe_jog(action, label)
            elif action_type == "home":
                run_home(action, label)
            elif action_type == "gcode":
                run_gcode(action, label)
            elif action_type == "park":
                run_park(action, label)
            elif action_type in {"pause", "resume", "cancel"}:
                run_print_endpoint(action_type, action, label)
            else:
                set_result(f"{label}: unsupported action type {action_type}")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            set_result(f"{label} failed: HTTP {exc.code}", detail)
        except Exception as exc:
            set_result(f"{label} failed: {exc}", str(exc))
        finally:
            with _state_lock:
                _state["action_busy"] = False
                _state["action_name"] = None
            _command_lock.release()

    threading.Thread(target=worker, name=f"pendant-{key}", daemon=True).start()


def register_key_event(key: str, source: str, *, execute: bool = True) -> None:
    try:
        action = load_config().get("buttons", {}).get(key, {})
        label = str(action.get("label", key))
        command = str(action.get("command", ""))
    except Exception:
        action = {}
        label = key
        command = ""

    with _state_lock:
        _state["sequence"] += 1
        _state["last_key"] = key
        _state["last_label"] = label
        _state["last_command"] = command
        _state["last_source"] = source
        _state["last_time"] = time.time()

    if execute:
        execute_action(key, source, action)


def keypad_worker() -> None:
    while True:
        device: InputDevice | None = None
        try:
            cfg = load_config()
            device = InputDevice(str(cfg["device_path"]))
            try:
                device.set_led(ecodes.LED_NUML, 0)
            except OSError:
                pass
            device.grab()

            with _state_lock:
                _state["device_connected"] = True
                _state["device_name"] = device.name
                _state["error"] = None

            for event in device.read_loop():
                if event.type == ecodes.EV_LED and event.code == ecodes.LED_NUML:
                    if event.value:
                        try:
                            device.set_led(ecodes.LED_NUML, 0)
                        except OSError:
                            pass
                    continue

                if event.type != ecodes.EV_KEY:
                    continue
                key_event = categorize(event)
                if key_event.keystate != key_event.key_down:
                    continue
                key_code = key_event.keycode
                if isinstance(key_code, list):
                    key_code = key_code[0]
                register_key_event(str(key_code), "physical", execute=True)

        except Exception as exc:
            with _state_lock:
                _state["device_connected"] = False
                _state["error"] = str(exc)
            time.sleep(2.0)
        finally:
            if device is not None:
                try:
                    device.ungrab()
                except OSError:
                    pass


class ZeroBurstDetector:
    """Spot the pad's "000" key.

    On the DaKai pad the Y-home key normally sends KEY_COMMA on the main input.
    After Num Lock is toggled the same key instead sends three quick KP0 presses
    on the pad's second keyboard input.
    """

    def __init__(self, count: int = 3, window: float = 0.8) -> None:
        self.count = count
        self.window = window
        self._times: list[float] = []

    def feed(self, now: float) -> bool:
        """Record one KP0 press; True when it completes a burst."""
        self._times = [t for t in self._times if now - t <= self.window]
        self._times.append(now)
        if len(self._times) >= self.count:
            self._times.clear()
            return True
        return False


def scan_input_devices() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for path in list_devices():
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        try:
            found.append((path, str(dev.name)))
        finally:
            dev.close()
    return found


def find_companion_keyboard_path(main_name: str, candidates: list[tuple[str, str]]) -> str | None:
    """The pad's second keyboard input is named like the main one plus " Keyboard"."""
    wanted = f"{main_name} Keyboard"
    for path, name in candidates:
        if name == wanted:
            return path
    return None


def companion_worker() -> None:
    """Read the pad's second keyboard input (Num Lock key and the 000 key).

    Grabbing it stops Num Lock presses from reaching the kernel, which would
    otherwise switch the pad's Num Lock state. Whatever state the pad is in, the
    000 burst is treated as the Y-home (comma) key.
    """
    burst = ZeroBurstDetector()
    while True:
        device: InputDevice | None = None
        try:
            with _state_lock:
                main_name = _state.get("device_name")
            if not main_name:
                time.sleep(2.0)
                continue
            path = find_companion_keyboard_path(str(main_name), scan_input_devices())
            if path is None:
                time.sleep(5.0)
                continue

            device = InputDevice(path)
            try:
                device.set_led(ecodes.LED_NUML, 0)
            except OSError:
                pass
            device.grab()

            for event in device.read_loop():
                if event.type == ecodes.EV_LED and event.code == ecodes.LED_NUML:
                    if event.value:
                        try:
                            device.set_led(ecodes.LED_NUML, 0)
                        except OSError:
                            pass
                    continue

                if event.type != ecodes.EV_KEY:
                    continue
                key_event = categorize(event)
                if key_event.keystate != key_event.key_down:
                    continue
                key_code = key_event.keycode
                if isinstance(key_code, list):
                    key_code = key_code[0]
                if key_code == "KEY_KP0" and burst.feed(time.monotonic()):
                    register_key_event("KEY_COMMA", "physical", execute=True)

        except Exception:
            time.sleep(2.0)
        finally:
            if device is not None:
                try:
                    device.ungrab()
                except OSError:
                    pass
                try:
                    device.close()
                except OSError:
                    pass


def create_token(client_ip: str) -> str:
    token = secrets.token_urlsafe(24)
    with _auth_lock:
        _auth_tokens[token] = (time.monotonic() + 900.0, client_ip)
    return token


def validate_token(token: str | None, client_ip: str) -> bool:
    if not token:
        return False
    now = time.monotonic()
    with _auth_lock:
        expired = [item for item, (until, _) in _auth_tokens.items() if until < now]
        for item in expired:
            _auth_tokens.pop(item, None)
        record = _auth_tokens.get(token)
        if not record:
            return False
        until, bound_ip = record
        if until < now or bound_ip != client_ip:
            _auth_tokens.pop(token, None)
            return False
        _auth_tokens[token] = (now + 900.0, bound_ip)
        return True


class Handler(BaseHTTPRequestHandler):
    server_version = f"KlipperPendant/{APP_VERSION}"

    @property
    def client_ip(self) -> str:
        return str(self.client_address[0])

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("Request is too large")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8")) if raw else {}

    def _token(self) -> str | None:
        return self.headers.get("X-Pendant-Token")

    def _require_token(self) -> bool:
        if validate_token(self._token(), self.client_ip):
            return True
        self._send_json({"ok": False, "error": "Screen controls are locked"}, 403)
        return False

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            body = INDEX_PATH.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/config":
            self._send_json(public_config())
            return

        if path == "/api/state":
            with _state_lock:
                payload = dict(_state)
            payload["screen_unlocked"] = validate_token(self._token(), self.client_ip)
            self._send_json(payload)
            return

        if path == "/api/commands":
            try:
                refresh = query.get("refresh", ["0"])[0].lower() in {"1", "true", "yes"}
                self._send_json(fetch_command_catalog(refresh=refresh))
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 503)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path == "/api/unlock":
            try:
                data = self._read_json()
                supplied = str(data.get("pin", ""))
                expected = str(load_config().get("screen_pin", ""))
                if not secrets.compare_digest(supplied, expected):
                    self._send_json({"ok": False, "error": "Incorrect PIN"}, 403)
                    return
                token = create_token(self.client_ip)
                self._send_json({"ok": True, "token": token, "expires_minutes": 15})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/config":
            if not self._require_token():
                return
            try:
                incoming = self._read_json()
                current = load_config()
                normalized = normalize_config(incoming, preserve_pin=current.get("screen_pin", ""))
                atomic_save_config(normalized)
                get_jog_step()
                request_display_refresh()
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/change_pin":
            if not self._require_token():
                return
            try:
                data = self._read_json()
                new_pin = str(data.get("new_pin", ""))
                if not (4 <= len(new_pin) <= 12 and new_pin.isdigit()):
                    raise ValueError("PIN must contain 4 to 12 digits")
                cfg = load_config()
                cfg["screen_pin"] = new_pin
                atomic_save_config(normalize_config(cfg, preserve_pin=new_pin))
                with _auth_lock:
                    _auth_tokens.clear()
                self._send_json({"ok": True, "message": "PIN changed; unlock again"})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/restore_defaults":
            if not self._require_token():
                return
            try:
                current = load_config()
                restored = copy.deepcopy(DEFAULT_CONFIG)
                for field in ("device_path", "port", "moonraker_url", "screen_pin", "display"):
                    restored[field] = current.get(field, restored[field])
                atomic_save_config(normalize_config(restored, preserve_pin=current.get("screen_pin", "")))
                get_jog_step()
                request_display_refresh()
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/display/test":
            if not self._require_token():
                return
            try:
                cfg = load_config()
                display = cfg.get("display", {})
                if not display.get("enabled", False):
                    raise ValueError("Enable the TM1637 display and save settings first")
                request_display_test(float(display.get("test_seconds", 2.0)))
                self._send_json({"ok": True, "message": "Displaying 88:88 test pattern"})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/activate":
            if not self._require_token():
                return
            try:
                cfg = load_config()
                if not cfg.get("screen_controls_enabled", True):
                    raise ValueError("Screen controls are disabled in config.json")
                data = self._read_json()
                key = str(data.get("key", ""))
                if key not in LAYOUT_KEYS:
                    raise ValueError("Unknown key")
                register_key_event(key, "screen", execute=True)
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if self.path == "/api/simulate":
            try:
                data = self._read_json()
                key = str(data.get("key", ""))
                if key not in LAYOUT_KEYS:
                    raise ValueError("Unknown key")
                register_key_event(key, "screen-test", execute=False)
                self._send_json({"ok": True})
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[web] {self.client_ip} - {fmt % args}")


def main() -> None:
    migrate_config()
    get_jog_step()
    cfg = load_config()
    port = int(cfg.get("port", 7127))

    threading.Thread(target=keypad_worker, name="keypad", daemon=True).start()
    threading.Thread(target=companion_worker, name="keypad-companion", daemon=True).start()
    threading.Thread(target=status_worker, name="moonraker-status", daemon=True).start()
    threading.Thread(target=display_worker, name="tm1637-display", daemon=True).start()

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"Klipper Pendant v{APP_VERSION}: http://0.0.0.0:{port}")
    print("All detected physical keys are enabled. Command fetch is available in Edit mode.")
    print("The physical Fn and Num Lock keys do not emit independent key events on this keypad.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping pendant GUI.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
