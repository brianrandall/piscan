#!/usr/bin/env bash
# Install the piScan studio service, login autostart and desktop launcher.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"

install -d "$HOME/.config/autostart" "$HOME/.local/share/applications" "$HOME/Desktop" \
  "$HOME/.local/state/piscan-kiosk" "$HOME/piscan-studio-data" "$HOME/piscan-power"
install -m 0644 "$HERE/autostart.desktop" "$HOME/.config/autostart/piscan-kiosk.desktop"
install -m 0755 "$HERE/piscan.desktop" "$HOME/Desktop/piscan.desktop"
install -m 0644 "$HERE/piscan.desktop" "$HOME/.local/share/applications/piscan.desktop"
chmod 0755 "$HERE/../scripts/piscan-kiosk"
if command -v gio >/dev/null 2>&1; then
  gio set "$HOME/Desktop/piscan.desktop" metadata::trusted true 2>/dev/null || true
fi
if command -v sudo >/dev/null 2>&1; then
  sudo -n install -m 0644 "$HERE/piscan-web.service" /etc/systemd/system/piscan-web.service
  sudo -n install -m 0644 "$HERE/piscan-power.service" /etc/systemd/system/piscan-power.service
  sudo -n systemctl daemon-reload
  sudo -n systemctl enable --now piscan-web.service piscan-power.service
fi
echo "installed piScan studio/kiosk from $REPO"
