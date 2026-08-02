#!/usr/bin/env bash
set -Eeuo pipefail

if [[ "${EUID}" -ne 0 ]]; then
    echo "Run with sudo: sudo bash uninstall.sh [--purge]"
    exit 1
fi

TARGET_USER="${SUDO_USER:-admin}"
TARGET_HOME="$(getent passwd "${TARGET_USER}" | cut -d: -f6 2>/dev/null || true)"
DATA_DIR="${TARGET_HOME}/.config/klipper-pendant"

systemctl disable --now klipper-pendant.service 2>/dev/null || true
rm -f /etc/systemd/system/klipper-pendant.service
systemctl daemon-reload

echo "The klipper-pendant service was removed."
echo "The Git repository was left untouched."

if [[ "${1:-}" == "--purge" ]]; then
    if [[ -n "${TARGET_HOME}" && -d "${DATA_DIR}" ]]; then
        rm -rf -- "${DATA_DIR}"
        echo "Machine settings were removed from ${DATA_DIR}."
    fi
else
    echo "Machine settings were preserved in ${DATA_DIR}."
fi
