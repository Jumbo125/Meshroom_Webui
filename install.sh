#!/usr/bin/env bash
# Installs the Meshroom Web Upload backend as a systemd service on Linux.
# Does NOT install Meshroom itself - download/extract that separately
# (see README.md) and point config.json -> meshroom_path at it.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVICE_NAME="meshroom-webapi"
SERVICE_TEMPLATE="$SCRIPT_DIR/${SERVICE_NAME}.service"
SERVICE_TARGET="/etc/systemd/system/${SERVICE_NAME}.service"
VENV_DIR="$SCRIPT_DIR/venv"
SERVICE_USER="${SUDO_USER:-$(whoami)}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run this script with sudo: sudo ./install.sh" >&2
  exit 1
fi

if [[ ! -f "$SERVICE_TEMPLATE" ]]; then
  echo "Service template not found: $SERVICE_TEMPLATE" >&2
  exit 1
fi

echo "==> Creating virtual environment in $VENV_DIR"
python3 -m venv "$VENV_DIR"

echo "==> Installing Python dependencies"
"$VENV_DIR/bin/pip" install --upgrade pip
"$VENV_DIR/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"

echo "==> Installing systemd service to $SERVICE_TARGET"
sed \
  -e "s#__INSTALL_DIR__#${SCRIPT_DIR}#g" \
  -e "s#__SERVICE_USER__#${SERVICE_USER}#g" \
  "$SERVICE_TEMPLATE" > "$SERVICE_TARGET"

echo "==> Reloading systemd and starting the service"
systemctl daemon-reload
systemctl enable "${SERVICE_NAME}.service"
systemctl restart "${SERVICE_NAME}.service"

PORT="$("$VENV_DIR/bin/python3" -c "import json; print(json.load(open('$SCRIPT_DIR/config.json'))['port'])" 2>/dev/null || echo 8000)"

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  echo "==> ufw is active, allowing TCP port $PORT"
  ufw allow "${PORT}/tcp"
fi

echo
echo "==> Done."
echo "Status:  systemctl status ${SERVICE_NAME}.service"
echo "Logs:    journalctl -u ${SERVICE_NAME}.service -f"
echo
echo "IMPORTANT: set the correct Meshroom path (and port, if needed) in:"
echo "  ${SCRIPT_DIR}/config.json"
echo "Then restart the service: sudo systemctl restart ${SERVICE_NAME}.service"
