#!/usr/bin/env bash
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "${SCRIPT_DIR}"

if [[ ! -d .git ]]; then
    echo "ERROR: This folder is not a Git clone."
    echo "Download the new release and copy it over manually, preserving ~/.config/klipper-pendant/config.json."
    exit 1
fi

git pull --ff-only
python3 -m py_compile src/pendant_app.py
sudo systemctl restart klipper-pendant.service
sudo systemctl --no-pager --full status klipper-pendant.service
