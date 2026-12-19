#!/usr/bin/env bash
# Install the piScan studio service, touchscreen autostart and desktop launcher.
#
# Usage: pi/kiosk/install.sh
# Optional environment (defaults follow the current checkout and user):
#   PISCAN_REPO         checkout path on the Pi (default: this script's repo)
#   PISCAN_VENV         Pi virtualenv (default: ~/.venvs/piscan)
#   PISCAN_STUDIO_DATA  mirror data root (default: ~/piscan-studio-data)
#   PISCAN_POWER_DIR    power telemetry dir (default: ~/piscan-power)
#   PISCAN_KIOSK_STATE_DIR  kiosk state dir (default: ~/.local/state/piscan-kiosk)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="${PISCAN_REPO:-$(cd "$HERE/../.." && pwd)}"
VENV="${PISCAN_VENV:-$HOME/.venvs/piscan}"
STUDIO_DATA="${PISCAN_STUDIO_DATA:-$HOME/piscan-studio-data}"
POWER_DIR="${PISCAN_POWER_DIR:-$HOME/piscan-power}"
STATE_DIR="${PISCAN_KIOSK_STATE_DIR:-$HOME/.local/state/piscan-kiosk}"
USER_NAME="$(id -un)"
GROUP_NAME="$(id -gn)"

if [ ! -x "$VENV/bin/python3" ]; then
  echo "ERROR: Pi virtualenv missing at $VENV (run the global installer or create it first)" >&2
  exit 1
fi
if ! sudo -n true >/dev/null 2>&1; then
  echo "ERROR: passwordless sudo is required to install systemd services on the Pi" >&2
  exit 1
fi

install -d "$HOME/.config/autostart" "$HOME/.local/share/applications" "$HOME/Desktop" \
  "$STATE_DIR" "$STUDIO_DATA" "$POWER_DIR"

render() {
  sed \
    -e "s|@REPO@|${REPO}|g" \
    -e "s|@VENV@|${VENV}|g" \
    -e "s|@STUDIO_DATA@|${STUDIO_DATA}|g" \
    -e "s|@POWER_DIR@|${POWER_DIR}|g" \
    -e "s|@STATE_DIR@|${STATE_DIR}|g" \
    -e "s|@USER@|${USER_NAME}|g" \
    -e "s|@GROUP@|${GROUP_NAME}|g" \
    "$1"
}

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
render "$HERE/autostart.desktop" > "$tmp_dir/autostart.desktop"
render "$HERE/piscan.desktop" > "$tmp_dir/piscan.desktop"
install -m 0644 "$tmp_dir/autostart.desktop" "$HOME/.config/autostart/piscan-kiosk.desktop"
install -m 0755 "$tmp_dir/piscan.desktop" "$HOME/Desktop/piscan.desktop"
install -m 0644 "$tmp_dir/piscan.desktop" "$HOME/.local/share/applications/piscan.desktop"
chmod 0755 "$HERE/../scripts/piscan-kiosk"
if command -v gio >/dev/null 2>&1; then
  gio set "$HOME/Desktop/piscan.desktop" metadata::trusted true 2>/dev/null || true
fi
render "$HERE/piscan-web.service" > "$tmp_dir/piscan-web.service"
render "$HERE/piscan-power.service" > "$tmp_dir/piscan-power.service"
sudo -n install -m 0644 "$tmp_dir/piscan-web.service" /etc/systemd/system/piscan-web.service
sudo -n install -m 0644 "$tmp_dir/piscan-power.service" /etc/systemd/system/piscan-power.service
sudo -n systemctl daemon-reload
sudo -n systemctl enable piscan-web.service piscan-power.service >/dev/null
sudo -n systemctl restart piscan-web.service piscan-power.service
echo "installed piScan studio/kiosk from $REPO"
