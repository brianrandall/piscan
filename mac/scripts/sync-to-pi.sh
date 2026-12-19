#!/usr/bin/env bash
# One-way Mac -> Pi source sync. Mac initiates; nothing on the Pi is deleted.
#
# The Mac is the authoritative checkout. The Pi runs code and produces data;
# it never authors or pushes source. This script refuses to overwrite a Pi
# checkout that has uncommitted local changes (use --force only after review).
#
# Usage:
#   mac/scripts/sync-to-pi.sh [--dry-run] [--force] [host] [remote-dir]
#
# Defaults: host "piscan" (see ~/.ssh/config), remote dir "Documents/piScan".

set -euo pipefail

HOST="${PISCAN_PI_HOST:-piscan}"
REMOTE_DIR="${PISCAN_PI_DIR:-Documents/piScan}"
DRY_RUN=0
FORCE=0
POSITIONAL=()

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --force) FORCE=1 ;;
    -h | --help)
      sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*)
      echo "Unknown option: $arg" >&2
      exit 2
      ;;
    *) POSITIONAL+=("$arg") ;;
  esac
done

if [ "${#POSITIONAL[@]}" -ge 1 ]; then HOST="${POSITIONAL[0]}"; fi
if [ "${#POSITIONAL[@]}" -ge 2 ]; then REMOTE_DIR="${POSITIONAL[1]}"; fi

REPO_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
RSYNC_BIN="${RSYNC_BIN:-/opt/homebrew/bin/rsync}"
if [ ! -x "$RSYNC_BIN" ]; then
  RSYNC_BIN="$(command -v rsync || true)"
fi
if [ -z "$RSYNC_BIN" ]; then
  echo "ERROR: rsync not found" >&2
  exit 1
fi

echo "host:       $HOST"
echo "remote dir: ~/$REMOTE_DIR"
echo "local head: $(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo '(not a repo)')  branch: $(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"

if ssh -o BatchMode=yes "$HOST" "test -d '$REMOTE_DIR/.git'" 2>/dev/null; then
  dirty="$(ssh -o BatchMode=yes "$HOST" "git -C '$REMOTE_DIR' status --porcelain | head -1")"
  if [ -n "$dirty" ] && [ "$FORCE" -eq 0 ]; then
    echo "ERROR: the Pi checkout has uncommitted changes:" >&2
    ssh -o BatchMode=yes "$HOST" "git -C '$REMOTE_DIR' status --short | head -10" >&2
    echo "Refusing to sync. Review on the Pi, or re-run with --force." >&2
    exit 1
  fi
fi

RSYNC_ARGS=(
  -a
  --no-owner
  --no-group
  --exclude '.DS_Store'
  --exclude '__pycache__/'
  --exclude '*.py[cod]'
  --exclude '.pytest_cache/'
  --exclude '*.egg-info/'
  --exclude '.venv/'
  --exclude 'venv/'
  --exclude 'app/'
  --exclude 'PDF_instructions/'
  --exclude '/skpExportPatch/'
  --exclude '/3DmodelPatch/'
  --exclude '*.log'
)

if [ "$DRY_RUN" -eq 1 ]; then
  RSYNC_ARGS+=(--dry-run --itemize-changes)
fi

"$RSYNC_BIN" "${RSYNC_ARGS[@]}" "$REPO_ROOT/" "$HOST:$REMOTE_DIR/"

if [ "$DRY_RUN" -eq 0 ]; then
  echo "remote head: $(ssh -o BatchMode=yes "$HOST" "git -C '$REMOTE_DIR' rev-parse --short HEAD 2>/dev/null || echo '(no git)'")"
fi
