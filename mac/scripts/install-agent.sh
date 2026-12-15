#!/usr/bin/env bash
# mac/scripts/install-agent.sh
#
# Install (or inspect) a per-user launchd agent that keeps `piscan watch`
# running, so scans recorded on the Pi are imported while the Mac is logged in.
#
# The Mac still does all the work: the agent runs a loopback-free, Mac-initiated
# `piscan watch`, which lists completed sessions over SSH and imports them with
# rsync. Nothing is ever deleted from the Pi and nothing is overwritten locally.
#
# Usage:
#   mac/scripts/install-agent.sh --remote-root <pi-data-root> [options]
#   mac/scripts/install-agent.sh --check
#   mac/scripts/install-agent.sh --uninstall
#   mac/scripts/install-agent.sh --dry-run --remote-root <pi-data-root>
#
# Options (env fallbacks in parentheses):
#   --data-root PATH     Mac data root        (PISCAN_DATA_ROOT, ~/Dropbox/PROJECTS/piScan/app)
#   --host SSH_TARGET    SSH alias/host       (PISCAN_PI_HOST, piscan)
#   --remote-root PATH   Pi data root         (PISCAN_REMOTE_ROOT, required)
#   --remote-script PATH Pi lister script     (PISCAN_REMOTE_SCRIPT, ~/Documents/piScan/pi/scripts/list-completed.py)
#   --rsync-bin PATH     modern rsync         (PISCAN_RSYNC_BIN, /opt/homebrew/bin/rsync if present)
#   --interval SECONDS   poll while reachable (PISCAN_INTERVAL, 15)
#   --max-interval SECS  backoff ceiling      (PISCAN_MAX_INTERVAL, 120)
#   --venv PATH          venv with piscan     (PISCAN_VENV, ~/.venvs/piscan-mac)
#   --no-precheck        skip the live dry-run check before installing

set -euo pipefail

LABEL="com.piscan.watch"
MODE="install"
PRECHECK=1

DATA_ROOT="${PISCAN_DATA_ROOT:-$HOME/Dropbox/PROJECTS/piScan/app}"
HOST="${PISCAN_PI_HOST:-piscan}"
REMOTE_ROOT="${PISCAN_REMOTE_ROOT:-}"
REMOTE_SCRIPT="${PISCAN_REMOTE_SCRIPT:-~/Documents/piScan/pi/scripts/list-completed.py}"
INTERVAL="${PISCAN_INTERVAL:-15}"
MAX_INTERVAL="${PISCAN_MAX_INTERVAL:-120}"
VENV="${PISCAN_VENV:-$HOME/.venvs/piscan-mac}"
if [ -n "${PISCAN_RSYNC_BIN:-}" ]; then
  RSYNC_BIN="$PISCAN_RSYNC_BIN"
elif [ -x /opt/homebrew/bin/rsync ]; then
  RSYNC_BIN="/opt/homebrew/bin/rsync"
else
  RSYNC_BIN="$(command -v rsync || true)"
fi

while [ "$#" -gt 0 ]; do
  case "$1" in
    --data-root) DATA_ROOT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --remote-root) REMOTE_ROOT="$2"; shift 2 ;;
    --remote-script) REMOTE_SCRIPT="$2"; shift 2 ;;
    --rsync-bin) RSYNC_BIN="$2"; shift 2 ;;
    --interval) INTERVAL="$2"; shift 2 ;;
    --max-interval) MAX_INTERVAL="$2"; shift 2 ;;
    --venv) VENV="$2"; shift 2 ;;
    --check) MODE="check"; shift ;;
    --uninstall) MODE="uninstall"; shift ;;
    --dry-run) MODE="dry-run"; shift ;;
    --no-precheck) PRECHECK=0; shift ;;
    -h | --help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TEMPLATE="${REPO_ROOT}/mac/launchd/${LABEL}.plist.in"
PISCAN="${VENV}/bin/piscan"
USER_ID="$(id -u)"
PLIST="${HOME}/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="${HOME}/Library/Logs/piScan"
LOG="${LOG_DIR}/watch.log"
DOMAIN="gui/${USER_ID}"

fail() { echo "ERROR: $*" >&2; exit 1; }

# --------------------------------------------------------------------------- #
# uninstall
# --------------------------------------------------------------------------- #

if [ "$MODE" = "uninstall" ]; then
  echo "Stopping ${LABEL} (scan data is untouched)."
  launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Removed ${PLIST}"
  exit 0
fi

[ -f "$TEMPLATE" ] || fail "plist template missing: $TEMPLATE"

# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #

render() {
  sed \
    -e "s|@PISCAN@|${PISCAN}|g" \
    -e "s|@DATA_ROOT@|${DATA_ROOT}|g" \
    -e "s|@HOST@|${HOST}|g" \
    -e "s|@REMOTE_ROOT@|${REMOTE_ROOT}|g" \
    -e "s|@REMOTE_SCRIPT@|${REMOTE_SCRIPT}|g" \
    -e "s|@RSYNC_BIN@|${RSYNC_BIN}|g" \
    -e "s|@INTERVAL@|${INTERVAL}|g" \
    -e "s|@MAX_INTERVAL@|${MAX_INTERVAL}|g" \
    -e "s|@REPO@|${REPO_ROOT}|g" \
    -e "s|@LOG@|${LOG}|g" \
    -e "s|@PATH@|/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin|g" \
    "$TEMPLATE"
}

# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #

if [ "$MODE" = "check" ]; then
  status=0
  [ -x "$PISCAN" ] || { echo "piscan:   missing at $PISCAN (set PISCAN_VENV)" >&2; status=1; }
  if [ ! -f "$PLIST" ]; then
    echo "agent:    not installed ($PLIST)" >&2
    status=1
  else
    plutil -lint "$PLIST" >/dev/null || status=1
    echo "agent:    $PLIST"
  fi

  if launchctl print "${DOMAIN}/${LABEL}" >/dev/null 2>&1; then
    state="$(launchctl print "${DOMAIN}/${LABEL}" | awk -F' = ' '/^[[:space:]]*state = /{print $2; exit}')"
    pid="$(launchctl print "${DOMAIN}/${LABEL}" | awk -F' = ' '/^[[:space:]]*pid = /{print $2; exit}')"
    echo "loaded:   yes (state=${state:-unknown} pid=${pid:-none})"
  else
    echo "loaded:   no"
    status=1
  fi

  if [ -f "$LOG" ]; then
    echo "log:      $LOG"
    echo "last:     $(tail -n 1 "$LOG")"
  else
    echo "log:      $LOG (not written yet)"
  fi
  exit "$status"
fi

# --------------------------------------------------------------------------- #
# render preconditions
# --------------------------------------------------------------------------- #

[ -n "$REMOTE_ROOT" ] ||
  fail "--remote-root is required (the Pi's data root, e.g. /home/brain/piscan-test-data)"
[ -x "$PISCAN" ] || fail "piscan not found at $PISCAN (set PISCAN_VENV)"
[ -x "$RSYNC_BIN" ] || fail "rsync not executable: ${RSYNC_BIN:-<empty>}"
case "$INTERVAL$MAX_INTERVAL" in
  *[!0-9.]*) fail "--interval and --max-interval must be numbers" ;;
esac

DATA_ROOT="${DATA_ROOT/#\~/$HOME}"
mkdir -p "$DATA_ROOT"

rendered="$(render)"

if [ "$MODE" = "dry-run" ]; then
  echo "# would install ${PLIST} (log: ${LOG})"
  printf '%s\n' "$rendered"
  exit 0
fi

printf '%s\n' "$rendered" > "/tmp/${LABEL}.plist.rendered"
plutil -lint "/tmp/${LABEL}.plist.rendered" >/dev/null || fail "rendered plist is invalid"
mkdir -p "${HOME}/Library/LaunchAgents" "$LOG_DIR"

# --------------------------------------------------------------------------- #
# live check: one read-only listing pass before installing
# --------------------------------------------------------------------------- #

if [ "$PRECHECK" -eq 1 ]; then
  echo "Checking the Pi (read-only; imports nothing)..."
  if "$PISCAN" pull \
    --data-root "$DATA_ROOT" \
    --host "$HOST" \
    --remote-root "$REMOTE_ROOT" \
    --remote-script "$REMOTE_SCRIPT" \
    --rsync-bin "$RSYNC_BIN" \
    --dry-run; then
    :
  else
    echo "WARNING: the live check failed; the agent will keep retrying in the background." >&2
  fi
fi

# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #

echo "Installing ${PLIST}"
launchctl bootout "${DOMAIN}/${LABEL}" 2>/dev/null || true
install -m 0644 "/tmp/${LABEL}.plist.rendered" "$PLIST"
rm -f "/tmp/${LABEL}.plist.rendered"
launchctl bootstrap "$DOMAIN" "$PLIST"
launchctl kickstart -k "${DOMAIN}/${LABEL}" >/dev/null

echo "Running ${LABEL} (poll every ${INTERVAL}s, backoff to ${MAX_INTERVAL}s)"
echo "Logs: tail -f ${LOG}"
