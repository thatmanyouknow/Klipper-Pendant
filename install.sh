#!/usr/bin/env bash
set -Eeuo pipefail

APP_NAME="klipper-pendant"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_USER="admin"

if [[ "${EUID}" -ne 0 ]]; then
    echo "ERROR: Run this installer with sudo."
    echo "Example: sudo bash ${SCRIPT_DIR}/install.sh"
    exit 1
fi

if [[ "${SCRIPT_DIR}" == /tmp/* ]]; then
    echo "ERROR: This GitHub edition must be kept in a permanent folder."
    echo "Clone or extract it under the printer user's home folder, then run install.sh again."
    exit 1
fi

TARGET_USER="${SUDO_USER:-}"
if [[ -z "${TARGET_USER}" || "${TARGET_USER}" == "root" ]]; then
    if id "${DEFAULT_USER}" >/dev/null 2>&1; then
        TARGET_USER="${DEFAULT_USER}"
    elif id pi >/dev/null 2>&1; then
        TARGET_USER="pi"
    else
        echo "ERROR: Could not determine the normal Linux user."
        echo "Run this from the printer account with sudo."
        exit 1
    fi
fi

if ! id "${TARGET_USER}" >/dev/null 2>&1; then
    echo "ERROR: Linux user '${TARGET_USER}' does not exist."
    exit 1
fi

TARGET_GROUP="$(id -gn "${TARGET_USER}")"
TARGET_HOME="$(getent passwd "${TARGET_USER}" | cut -d: -f6)"
DATA_DIR="${TARGET_HOME}/.config/klipper-pendant"
CONFIG_FILE="${DATA_DIR}/config.json"
LEGACY_CONFIG="${TARGET_HOME}/klipper_pendant/config.json"
SERVICE_FILE="/etc/systemd/system/${APP_NAME}.service"
NEW_PIN=""

for required in "${SCRIPT_DIR}/src/pendant_app.py" "${SCRIPT_DIR}/web/index.html" "${SCRIPT_DIR}/config/config.example.json"; do
    if [[ ! -f "${required}" ]]; then
        echo "ERROR: Missing repository file: ${required}"
        exit 1
    fi
done

echo
echo "Klipper Pendant v$(cat "${SCRIPT_DIR}/VERSION" 2>/dev/null || echo unknown) installer"
echo "User: ${TARGET_USER}"
echo "Application: ${SCRIPT_DIR}"
echo "Machine settings: ${CONFIG_FILE}"
echo

echo "[1/6] Installing keypad and optional GPIO dependencies..."
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-evdev
if apt-cache show python3-rpi.gpio >/dev/null 2>&1; then
    apt-get install -y python3-rpi.gpio
else
    echo "NOTE: python3-rpi.gpio is unavailable on this OS."
    echo "The pendant will still work, but the optional TM1637 display cannot be enabled yet."
fi
python3 - <<'PY'
from evdev import InputDevice
print("python3-evdev import test: OK")
try:
    import RPi.GPIO  # noqa: F401
    print("RPi.GPIO import test: OK")
except ImportError:
    print("RPi.GPIO not installed; TM1637 support will remain disabled")
PY

echo "[2/6] Preparing machine-specific configuration..."
install -d -o "${TARGET_USER}" -g "${TARGET_GROUP}" -m 0750 "${DATA_DIR}"
if [[ -f "${CONFIG_FILE}" ]]; then
    echo "Existing configuration and PIN preserved."
elif [[ -f "${LEGACY_CONFIG}" && "${LEGACY_CONFIG}" != "${CONFIG_FILE}" ]]; then
    install -o "${TARGET_USER}" -g "${TARGET_GROUP}" -m 0640 "${LEGACY_CONFIG}" "${CONFIG_FILE}"
    echo "Imported the existing v1.1 configuration from ${LEGACY_CONFIG}."
else
    NEW_PIN="$(python3 - <<'PY'
import secrets
print(f"{secrets.randbelow(1_000_000):06d}")
PY
)"
    python3 - "${SCRIPT_DIR}/config/config.example.json" "${CONFIG_FILE}" "${NEW_PIN}" <<'PY'
import json
import sys
from pathlib import Path
source = Path(sys.argv[1])
target = Path(sys.argv[2])
pin = sys.argv[3]
data = json.loads(source.read_text(encoding="utf-8"))
data["screen_pin"] = pin
target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY
    chown "${TARGET_USER}:${TARGET_GROUP}" "${CONFIG_FILE}"
    chmod 0640 "${CONFIG_FILE}"
    echo "Created a fresh configuration with a random screen PIN."
fi

echo "[3/6] Checking the application..."
python3 -m py_compile "${SCRIPT_DIR}/src/pendant_app.py"

echo "[4/6] Installing the automatic-start service..."
SUPPLEMENTARY_GROUPS="input"
if getent group gpio >/dev/null 2>&1; then
    SUPPLEMENTARY_GROUPS="${SUPPLEMENTARY_GROUPS} gpio"
fi

cat > "${SERVICE_FILE}" <<UNIT
[Unit]
Description=Klipper Wireless Keypad Pendant
Wants=network-online.target
After=network-online.target moonraker.service

[Service]
Type=simple
User=${TARGET_USER}
Group=${TARGET_GROUP}
SupplementaryGroups=${SUPPLEMENTARY_GROUPS}
WorkingDirectory=${SCRIPT_DIR}
Environment=PYTHONUNBUFFERED=1
Environment=KLIPPER_PENDANT_CONFIG=${CONFIG_FILE}
Environment=KLIPPER_PENDANT_INDEX=${SCRIPT_DIR}/web/index.html
ExecStart=/usr/bin/python3 ${SCRIPT_DIR}/src/pendant_app.py
Restart=always
RestartSec=3
UMask=0027
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT
chmod 0644 "${SERVICE_FILE}"
systemctl daemon-reload
systemctl enable "${APP_NAME}.service"

echo "[5/6] Starting the pendant..."
systemctl restart "${APP_NAME}.service"
sleep 2
if ! systemctl is-active --quiet "${APP_NAME}.service"; then
    echo "ERROR: The service did not remain running."
    journalctl -u "${APP_NAME}.service" -n 50 --no-pager || true
    exit 1
fi

echo "[6/6] Final checks..."
HOST_NAME="$(hostname -s 2>/dev/null || echo mainsailos)"
DEVICE="/dev/input/by-id/usb-DaKai_2.4G_RX-event-kbd"
IP_ADDRESS="$(hostname -I 2>/dev/null | awk '{print $1}')"

echo
echo "INSTALLATION COMPLETE"
echo "Pendant page: http://${HOST_NAME}.local:7127"
[[ -n "${IP_ADDRESS}" ]] && echo "Fallback page: http://${IP_ADDRESS}:7127"
if [[ -n "${NEW_PIN}" ]]; then
    echo "Initial screen PIN: ${NEW_PIN}"
    echo "Save this PIN, then change it in the Edit screen."
else
    echo "Your existing screen PIN was preserved."
fi
if [[ -e "${DEVICE}" ]]; then
    echo "DaKai keypad: detected"
else
    echo "DaKai keypad: not detected yet; the service will keep retrying."
fi

echo
echo "Useful commands:"
echo "  sudo systemctl status ${APP_NAME}"
echo "  sudo systemctl restart ${APP_NAME}"
echo "  sudo journalctl -u ${APP_NAME} -n 50 --no-pager"
