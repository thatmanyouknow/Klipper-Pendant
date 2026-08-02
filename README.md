# Klipper Wireless Keypad Pendant

A lightweight wireless keypad pendant for Klipper printers. It reads a Linux input device with `python-evdev`, sends guarded commands through Moonraker, and serves a phone-friendly control and configuration page on port `7127`.

![Klipper Pendant web interface](assets/pendant-ui.png)

## Features

- Eight-direction X/Y jogging plus Z jogging
- Selectable `0.1`, `1`, and `10 mm` steps
- Optional four-digit TM1637 jog-step display driven by Raspberry Pi GPIO
- Live X/Y/Z position, homing state, printer state, and keypad connection status
- Configurable button assignments from a browser
- Moonraker macro and command discovery
- Pause, resume, cancel, park, homing, QGL, and emergency-stop actions
- Double-press confirmation for hazardous actions
- Software travel-limit and homing checks before jogging
- PIN-protected on-screen controls and editing
- `systemd` automatic startup
- Machine-specific settings stored outside the Git repository

## Supported setup

The default map targets the **DaKai 2.4G wireless numeric keypad** at:

```text
/dev/input/by-id/usb-DaKai_2.4G_RX-event-kbd
```

Other Linux input keypads can work after changing `device_path` and button mappings. The host should run a Debian-based Klipper installation with Moonraker and `systemd`, such as MainsailOS.

## Install


```bash
cd ~
git clone https://github.com/thatmanyouknow/Klipper-Pendant
cd Klipper-Pendant
sudo bash install.sh
```

The installer:

1. Installs `python3-evdev` and, when available, `python3-rpi.gpio` for the optional display.
2. Stores private machine settings in `~/.config/klipper-pendant/config.json`.
3. Imports an existing `~/klipper_pendant/config.json` when upgrading from the v1.1 recovery build.
4. Generates a random six-digit screen PIN for a fresh installation.
5. Creates and starts `klipper-pendant.service`.

Open the address printed by the installer, normally:

```text
http://mainsailos.local:7127
```

## Safety

This application can move printer axes and issue G-code. Confirm the direction map and travel limits with small jog steps before regular use.

- Do not expose port `7127` directly to the internet.
- Change the generated PIN after installation.
- Keep emergency-stop, cancel, homing, and calibration actions set to double-press confirmation.
- Test with the toolhead clear of the bed, frame, and printed parts.
- The software checks do not replace working physical endstops, safe Klipper configuration, or an accessible emergency stop.

## Default keypad map

| Key | Default action |
|---|---|
| Esc | Home all, double press |
| Tab | Quad Gantry Level then home Z, double press |
| `=` | Park |
| `/` | Pause |
| `*` | Resume |
| Backspace | Z+ |
| Keypad `-` | Z− |
| Keypad `+` | Emergency stop, double press |
| Keypad `1–4`, `6–9` | X/Y jogging |
| Keypad `5` | Cycle jog step |
| Keypad Enter | Cancel print, double press |
| Keypad `0`, comma, decimal | Home X/Y/Z, double press |

The physical Fn and Num Lock keys on the tested DaKai keypad do not emit independent key events. They remain available as on-screen buttons.


## Optional TM1637 display

Version 1.2 adds a browser-configurable four-digit TM1637 display. It shows the current jog step as `00:10`, `01:00`, or `10:00`. The defaults use BCM GPIO17 for CLK and BCM GPIO27 for DIO.

For the complete 5 V wiring diagram, level-shifter requirement, plug order, and GUI setup, see [docs/TM1637_DISPLAY.md](docs/TM1637_DISPLAY.md).

## Updating

Manual update:

```bash
cd ~/klipper-pendant
bash update.sh
```

When upgrading from 1.1 to 1.2 and using the TM1637 display, run the installer once after the pull so the GPIO package and service group are added. Existing settings and the screen PIN are preserved:

```bash
sudo bash install.sh
```

For Moonraker-managed updates, see [docs/MOONRAKER_UPDATE_MANAGER.md](docs/MOONRAKER_UPDATE_MANAGER.md).

## Configuration and backups

The repository contains only a template. Your actual settings and PIN are stored here:

```text
~/.config/klipper-pendant/config.json
```

That file is intentionally outside Git, so pulling updates does not overwrite button assignments. Before major changes, copy it somewhere safe:

```bash
cp ~/.config/klipper-pendant/config.json ~/klipper-pendant-config-backup.json
```

## Service commands

```bash
sudo systemctl status klipper-pendant
sudo systemctl restart klipper-pendant
sudo journalctl -u klipper-pendant -n 100 --no-pager
```

## Troubleshooting

### The page does not open

Check the service and firewall:

```bash
sudo systemctl status klipper-pendant
sudo journalctl -u klipper-pendant -n 100 --no-pager
hostname -I
```

Then open `http://PRINTER_IP:7127`.

### Keypad disconnected

Find the stable input-device path:

```bash
ls -l /dev/input/by-id/
```

Update `device_path` through the Edit screen or directly in the private config file, then restart the service.

### Permission denied on the input device

The installer adds the service process to the `input` group through `SupplementaryGroups=input`. Re-run the installer if the service file was changed manually.

## Repository layout

```text
src/pendant_app.py                  Python service
web/index.html                      Browser interface
config/config.example.json          Shareable configuration template
docs/                               Installation and updater notes
tests/                              Offline safety/configuration tests
docs/TM1637_DISPLAY.md              TM1637 wiring and setup
install.sh                          First install or service repair
update.sh                           Manual Git update and restart
uninstall.sh                        Service removal; settings preserved by default
```

## Uninstall

Remove the service but preserve settings:

```bash
sudo bash uninstall.sh
```

Remove the service and private settings:

```bash
sudo bash uninstall.sh --purge
```

The repository folder is never deleted automatically.

## License

MIT. See [LICENSE](LICENSE).
