# Optional TM1637 jog-step display

Klipper Pendant 1.2 can drive a four-digit TM1637 display from the Raspberry Pi. The display shows the selected jog step in hundredths of a millimetre:

| Jog step | Display |
|---:|:---:|
| 0.01 mm | `00:01` |
| 0.10 mm | `00:10` |
| 1.00 mm | `01:00` |
| 10.00 mm | `10:00` |

The centre colon can be disabled from the browser settings.

## Default GPIO assignments

The app uses **BCM GPIO numbering** in its settings.

| Purpose | BCM GPIO | Raspberry Pi physical pin |
|---|---:|---:|
| 3.3 V reference for level shifter LV | — | 1 |
| TM1637 power / level shifter HV | — | 2 (5 V) |
| Ground | — | 6 |
| TM1637 CLK | GPIO17 | 11 |
| TM1637 DIO | GPIO27 | 13 |

![TM1637 Raspberry Pi pinout](tm1637-pinout.svg)

## Required 5 V wiring

When the TM1637 module is powered from the Pi's 5 V rail, place a proper bidirectional logic-level shifter between the Pi GPIO and the display signal pins.

```text
Raspberry Pi                 Level shifter                  TM1637 plug
────────────                 ─────────────                  ───────────
Pin 1, 3.3 V  ────────────── LV
Pin 2, 5 V    ────────────── HV ────────────────────────── +5 V
Pin 6, GND    ────────────── GND ───────────────────────── GND
Pin 11, GPIO17 ───────────── LV1       HV1 ─────────────── CLK
Pin 13, GPIO27 ───────────── LV2       HV2 ─────────────── DIO
```

Suggested detachable four-pin cable order:

```text
1  +5 V   red
2  GND    black
3  CLK    yellow
4  DIO    white
```

Mark pin 1 clearly. Ordinary Dupont housings are not keyed and can be connected backward.

## Enable it in the browser

1. Install or update Klipper Pendant.
2. Open the pendant page and unlock it with the screen PIN.
3. Under **TM1637 jog-step display**, enable the display.
4. Keep the defaults `CLK GPIO17` and `DIO GPIO27`, unless you wired different pins.
5. Select brightness `0` through `7`.
6. Save, then press **Test 88:88**.

The display status badge reports whether the driver is active or has a GPIO error.

## Troubleshooting

Check the service log:

```bash
sudo journalctl -u klipper-pendant -n 100 --no-pager
```

Common causes of a display error are:

- `python3-rpi.gpio` is not installed.
- The service does not have access to `/dev/gpiomem`.
- CLK and DIO were assigned to the same GPIO.
- Another service already owns one of the selected GPIO pins.
- The level shifter or plug is wired backward.
