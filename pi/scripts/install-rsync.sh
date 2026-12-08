#!/usr/bin/env bash
# pi/scripts/install-rsync.sh
#
# Ensure the Pi has a modern rsync (3.1+) for Mac-initiated imports.
# Safe and idempotent: installs only the rsync package, never removes anything,
# and never touches SSH/Tailscale/network configuration.
#
# Usage:
#   pi/scripts/install-rsync.sh            # install if missing/too old
#   pi/scripts/install-rsync.sh --check    # report only; exit 1 if unsuitable

set -euo pipefail

MIN_VERSION="3.1"
MODE="install"

for arg in "$@"; do
  case "$arg" in
    --check) MODE="check" ;;
    -h | --help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

current_version() {
  rsync --version 2>/dev/null | head -n1 |
    sed -n 's/.*version[[:space:]]*\([0-9][0-9]*\.[0-9][0-9]*\).*/\1/p'
}

version_at_least() {
  # sort -V is available in coreutils on Raspberry Pi OS
  [ "$(printf '%s\n%s\n' "$MIN_VERSION" "$1" | sort -V | head -n1)" = "$MIN_VERSION" ]
}

if command -v rsync >/dev/null 2>&1; then
  version="$(current_version || true)"
  if [ -n "$version" ] && version_at_least "$version"; then
    echo "rsync ${version} present (>= ${MIN_VERSION})"
    rsync --version | head -n1
    exit 0
  fi
  echo "rsync present but version '${version:-unknown}' is older than ${MIN_VERSION}" >&2
else
  echo "rsync is not installed" >&2
fi

if [ "$MODE" = "check" ]; then
  echo "Run without --check to install rsync (Raspberry Pi OS: sudo apt-get install rsync)." >&2
  exit 1
fi

if [ "$(id -u)" -eq 0 ]; then
  APT=(apt-get)
else
  APT=(sudo apt-get)
fi

echo "Installing rsync..."
"${APT[@]}" install -y --no-install-recommends rsync

version="$(current_version || true)"
if [ -z "$version" ] || ! version_at_least "$version"; then
  echo "ERROR: rsync install did not produce version >= ${MIN_VERSION}" >&2
  exit 1
fi

echo "rsync ${version} installed."
echo "Next: from the Mac, run 'piscan import --host <user@host> --remote-root <data-root> --scan <folder>'."
