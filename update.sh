#!/usr/bin/env bash
# Updates the Python dependencies in the existing venv (e.g. after adding
# rembg to requirements.txt) and restarts the systemd service.
# Run install.sh first if the venv/service don't exist yet.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="meshroom-webapi"
VENV_DIR="$SCRIPT_DIR/venv"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run this script with sudo: sudo ./update.sh" >&2
  exit 1
fi

if [[ ! -f "$VENV_DIR/bin/activate" ]]; then
  echo "Venv not found at $VENV_DIR - run ./install.sh first." >&2
  exit 1
fi

echo "==> Activating venv in $VENV_DIR"
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

echo "==> Installing/updating Python dependencies"
pip install --upgrade pip
pip install --upgrade -r "$SCRIPT_DIR/requirements.txt"

deactivate

echo "==> Restarting ${SERVICE_NAME}.service"
systemctl restart "${SERVICE_NAME}.service"

echo
echo "==> Done."
echo "Status:  systemctl status ${SERVICE_NAME}.service"
echo "Logs:    journalctl -u ${SERVICE_NAME}.service -f"
