#!/usr/bin/env bash
# One-way publish of Mac-processed project state to the Pi studio mirror.
# The Pi mirror is a presentation snapshot; raw captures remain canonical on
# the Pi and the Mac data root remains the source of truth for processing.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA_ROOT="${PISCAN_DATA_ROOT:-$ROOT/app}"
REMOTE="${PISCAN_PI_HOST:-piscan}"
REMOTE_DIR="${PISCAN_STUDIO_REMOTE_DIR:-/home/brain/piscan-studio-data}"
RSYNC="${RSYNC_BIN:-/opt/homebrew/bin/rsync}"
if [ ! -x "$RSYNC" ]; then
  RSYNC="$(command -v rsync || true)"
fi
if [ -z "$RSYNC" ] || [ ! -x "$RSYNC" ]; then
  echo "ERROR: rsync not found" >&2
  exit 1
fi
SSH="${SSH_BIN:-ssh}"

"$SSH" -o BatchMode=yes -o ConnectTimeout=8 "$REMOTE" "mkdir -p '$REMOTE_DIR/projects'"
"$RSYNC" -az --delete \
  --exclude '.DS_Store' \
  --exclude '.incoming/' \
  --exclude '.in-progress/' \
  --exclude '.quarantine/' \
  "$DATA_ROOT/projects/" "$REMOTE:$REMOTE_DIR/projects/"
