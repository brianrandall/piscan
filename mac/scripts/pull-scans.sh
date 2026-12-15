#!/usr/bin/env bash
set -euo pipefail

# DEPRECATED: superseded by `piscan pull` / `piscan import` (mac/piscan/pull.py).
# Kept for reference only; it stages a single session and never promotes it.
#
# piScan Mac-side staged import helper (SCAFFOLD / DRY-RUN oriented).
# Mac initiates transfer from Pi over SSH/rsync. Never deletes source data.
# This script is intentionally conservative and NOT a full importer.

usage() {
  cat <<'USAGE'
Usage:
  mac/scripts/pull-scans.sh --host <user@host> --remote-root <path> --data-root <path> --scan <folder-name> [--dry-run]

Notes:
- Requires a COMPLETED scan folder name (basename) that already exists on the Pi.
- Stages into: <data-root>/.incoming/<folder-name>/
- Verifies manifest.sha256 with shasum after transfer (unless --dry-run).
- DOES NOT promote into scans/ automatically yet (manual/next-step).
- Never uses rsync --delete. Never overwrites an existing staging dir.

Example:
  mac/scripts/pull-scans.sh --host scanner@piscan --remote-root /mnt/piscan-data --data-root ~/Dropbox/PROJECTS/piScan/app --scan avi_redwood_initial--a1b2c3d4 --dry-run
USAGE
}

HOST=""; REMOTE_ROOT=""; DATA_ROOT=""; SCAN=""; DRY_RUN=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) HOST="$2"; shift 2;;
    --remote-root) REMOTE_ROOT="$2"; shift 2;;
    --data-root) DATA_ROOT="$2"; shift 2;;
    --scan) SCAN="$2"; shift 2;;
    --dry-run) DRY_RUN=1; shift;;
    -h|--help) usage; exit 0;;
    *) echo "Unknown arg: $1" >&2; usage; exit 2;;
  esac
done

if [[ -z "$HOST" || -z "$REMOTE_ROOT" || -z "$DATA_ROOT" || -z "$SCAN" ]]; then
  usage; exit 2
fi

# Basic safety validation (basename only; no slashes/traversal)
if [[ "$SCAN" != "$(basename "$SCAN")" || "$SCAN" == *..* || "$SCAN" == /* ]]; then
  echo "ERROR: --scan must be a plain folder basename (no paths/traversal)." >&2
  exit 2
fi

RSYNC_BIN="${RSYNC_BIN:-$(command -v rsync || true)}"
SSH_BIN="${SSH_BIN:-$(command -v ssh || true)}"
SHASUM_BIN="${SHASUM_BIN:-$(command -v shasum || true)}"
if [[ -z "$RSYNC_BIN" || -z "$SSH_BIN" || -z "$SHASUM_BIN" ]]; then
  echo "ERROR: rsync, ssh, and shasum are required." >&2
  exit 1
fi

echo "Using rsync: $RSYNC_BIN"
"$RSYNC_BIN" --version | head -1 || true

REMOTE_SCAN="$REMOTE_ROOT/scans/$SCAN"
LOCAL_STAGE="$DATA_ROOT/.incoming/$SCAN"
LOCAL_SCANS="$DATA_ROOT/scans/$SCAN"

mkdir -p "$DATA_ROOT/.incoming" "$DATA_ROOT/scans" "$DATA_ROOT/sites" "$DATA_ROOT/derived"

if [[ -e "$LOCAL_STAGE" ]]; then
  echo "ERROR: staging path already exists: $LOCAL_STAGE" >&2
  echo "Refusing to overwrite. Inspect/remove manually after review." >&2
  exit 1
fi
if [[ -e "$LOCAL_SCANS" ]]; then
  echo "NOTE: destination already exists: $LOCAL_SCANS" >&2
  echo "This script will not overwrite. Full importer must handle idempotent hash-match/conflict quarantine." >&2
fi

echo "Checking remote completion marker..."
"$SSH_BIN" "$HOST" "test -f $(printf '%q' "$REMOTE_SCAN")/COMPLETE"

RSYNC_ARGS=(-avP -e "$SSH_BIN")
if [[ $DRY_RUN -eq 1 ]]; then
  RSYNC_ARGS+=(--dry-run)
fi

echo "Staging transfer: $HOST:$REMOTE_SCAN/ -> $LOCAL_STAGE/"
mkdir -p "$LOCAL_STAGE"
"$RSYNC_BIN" "${RSYNC_ARGS[@]}" "$HOST:$REMOTE_SCAN/" "$LOCAL_STAGE/"

if [[ $DRY_RUN -eq 1 ]]; then
  echo "Dry run complete. No files verified/promoted."
  exit 0
fi

echo "Verifying immutable manifest..."
if [[ ! -f "$LOCAL_STAGE/manifest.sha256" ]]; then
  echo "ERROR: manifest.sha256 missing after transfer." >&2
  exit 1
fi
(cd "$LOCAL_STAGE" && "$SHASUM_BIN" -a 256 -c manifest.sha256)

echo "Staged and hash-verified: $LOCAL_STAGE"
echo "NEXT (manual for now): inspect then atomically promote to $LOCAL_SCANS only if absent/verified."
