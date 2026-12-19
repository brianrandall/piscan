#!/usr/bin/env bash
# mac/scripts/install-publish.sh
#
# Install (or inspect) the per-user launchd agent that publishes Mac-processed
# project state to the Pi Studio mirror while the Mac is logged in. The Pi
# mirror is read-only presentation; raw captures and Mac app data stay
# authoritative.
#
# Usage:
#   mac/scripts/install-publish.sh --data-root <Mac app> --remote-dir <Pi mirror>
#       [--host <SSH alias>] [--root <Mac install root>] [--interval 10]
#   mac/scripts/install-publish.sh --check
#   mac/scripts/install-publish.sh --uninstall
#   mac/scripts/install-publish.sh --dry-run --data-root ... --remote-dir ...

set -euo pipefail

LABEL="com.piscan.publish"
MODE="install"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ROOT="${PISCAN_ROOT:-$DEFAULT_ROOT}"
DATA_ROOT="${PISCAN_DATA_ROOT:-$ROOT/app}"
HOST="${PISCAN_PI_HOST:-piscan}"
REMOTE_DIR="${PISCAN_STUDIO_REMOTE_DIR:-$HOME/piscan-studio-data}"
INTERVAL="${PISCAN_PUBLISH_INTERVAL:-10}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --remote-dir) REMOTE_DIR="$2"; shift 2 ;;
    --root) ROOT="$2"; shift 2 ;;
    --interval) INTERVAL="$2"; shift 2 ;;
    --check) MODE="check"; shift ;;
    --uninstall) MODE="uninstall"; shift ;;
    --dry-run) MODE="dry-run"; shift ;;
    -h | --help) sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$ROOT" 2>/dev/null && pwd || true)"
TEMPLATE="${ROOT}/mac/launchd/${LABEL}.plist.in"
USER_ID="$(id -u)"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="${HOME}/Library/Logs/piScan"
DOMAIN="gui/${USER_ID}"

fail() { echo "ERROR: $*" >&2; exit 1; }
expand_home() {
  case "$1" in
    "~") printf '%s' "$HOME" ;;
    "~/"*) printf '%s/%s' "$HOME" "${1#\~/}" ;;
    *) printf '%s' "$1" ;;
  esac
}
DATA_ROOT="$(expand_home "$DATA_ROOT")"

if [ "$MODE" = "uninstall" ]; then
  echo "Stopping ${LABEL} (mirror data is untouched)."
  launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed ${PLIST}"
  exit 0
fi

[ -f "$TEMPLATE" ] || fail "plist template missing: $TEMPLATE"
case "$INTERVAL" in
  ''|*[!0-9]*) fail "--interval must be a positive integer" ;;
esac
[ "$INTERVAL" -gt 0 ] || fail "--interval must be a positive integer"

render() {
  sed \
    -e "s|@ROOT@|${ROOT}|g" \
    -e "s|@HOME@|${HOME}|g" \
    -e "s|@DATA_ROOT@|${DATA_ROOT}|g" \
    -e "s|@HOST@|${HOST}|g" \
    -e "s|@REMOTE_DIR@|${REMOTE_DIR}|g" \
    -e "s|@INTERVAL@|${INTERVAL}|g" \
    "$TEMPLATE"
}

if [ "$MODE" = "check" ]; then
  status=0
  if [ ! -f "$PLIST" ]; then
    echo "agent:    not installed ($PLIST)" >&2
    status=1
  else
    plutil -lint "$PLIST" >/dev/null || status=1
    echo "agent:    $PLIST"
  fi
  if launchctl print "${DOMAIN}/${LABEL}" >/dev/null 2>&1; then
    state="$(launchctl print "${DOMAIN}/${LABEL}" | awk -F' = ' '/^[[:space:]]*state = /{print $2; exit}')"
    echo "loaded:   yes (state=${state:-unknown})"
  else
    echo "loaded:   no"
    status=1
  fi
  [ -f "${LOG_DIR}/publish.log" ] && echo "last:     $(tail -n 1 "${LOG_DIR}/publish.log")"
  exit "$status"
fi

rendered="$(render)"
if [ "$MODE" = "dry-run" ]; then
  echo "# would install ${PLIST} (remote mirror ${HOST}:${REMOTE_DIR})"
  printf '%s\n' "$rendered"
  exit 0
fi

mkdir -p "${HOME}/Library/LaunchAgents" "$LOG_DIR" "$DATA_ROOT"
printf '%s\n' "$rendered" > "/tmp/${LABEL}.plist.rendered"
plutil -lint "/tmp/${LABEL}.plist.rendered" >/dev/null || fail "rendered plist is invalid"

launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
install -m 0644 "/tmp/${LABEL}.plist.rendered" "$PLIST"
rm -f "/tmp/${LABEL}.plist.rendered"
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl kickstart -k "${DOMAIN}/${LABEL}" >/dev/null
echo "Installed ${PLIST} (mirror ${HOST}:${REMOTE_DIR}, every ${INTERVAL}s)"
