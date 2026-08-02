# Changelog

## 1.2.0 — TM1637 display

- Added an optional four-digit TM1637 display for the selected jog step.
- Added browser settings for enable/disable, BCM CLK/DIO pins, brightness, colon, and test duration.
- Added a protected `88:88` hardware test button and live display status reporting.
- Added safe configuration validation and preserved display settings when restoring the button map.
- Added Raspberry Pi GPIO installation support and a dedicated 5 V level-shifter wiring guide.
- Preserved complete v1.1 button mappings during migration to config version 7.

## 1.1.0 — GitHub edition

- Packaged the v1.1 pendant as a standalone public repository.
- Moved machine-specific configuration outside the Git checkout.
- Added a random initial PIN for fresh installations.
- Added migration from the original `~/klipper_pendant/config.json` location.
- Added manual and Moonraker update paths.
- Added documentation, automated checks, and offline tests.
- Retained guarded jogging, confirmation presses, command discovery, and the browser editor.
