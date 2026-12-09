#!/usr/bin/env bash
# pi/scripts/install-service.sh
#
# Install (or inspect) a systemd unit that keeps `piscan-pi serve` running, so
# the loopback API and touch UI come back after a reboot without an SSH session.
#
# The unit is rendered from pi/systemd/piscan-pi.service.in using the repo path,
# the Pi venv, and the data root from pi/config.toml. The listener stays on
# loopback; this script never touches SSH, Tailscale or network settings.
#
# Usage:
#   pi/scripts/install-service.sh             # install + start + verify
#   pi/scripts/install-service.sh --check     # report only; exit 1 if not ready
#   pi/scripts/install-service.sh --uninstall # stop, disable, remove the unit
#   pi/scripts/install-service.sh --dry-run   # render the unit, install nothing

set -euo pipefail

SERVICE="piscan-pi.service"
UNIT_DIR="/etc/systemd/system"
MODE="install"

for arg in "$@"; do
  case "$arg" in
    --check) MODE="check" ;;
    --uninstall) MODE="uninstall" ;;
    --dry-run) MODE="dry-run" ;;
    -h | --help)
      sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
TEMPLATE="${REPO_ROOT}/pi/systemd/${SERVICE}.in"
CONFIG="${PISCAN_CONFIG:-${REPO_ROOT}/pi/config.toml}"
VENV="${PISCAN_VENV:-$HOME/.venvs/piscan}"
# $PISCAN_PI_CMD lets a non-installed checkout (e.g. on the Mac) be inspected.
PISCAN_PI_CMD="${PISCAN_PI_CMD:-${VENV}/bin/piscan-pi}"

as_root() {
  if [ "$(id -u)" -eq 0 ]; then
    "$@"
  else
    sudo -n "$@" 2>/dev/null || sudo "$@"
  fi
}

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

[ -f "$TEMPLATE" ] || fail "unit template missing: $TEMPLATE"
command -v "${PISCAN_PI_CMD%% *}" >/dev/null 2>&1 ||
  fail "piscan-pi not found at $PISCAN_PI_CMD (set PISCAN_VENV or PISCAN_PI_CMD)"

# --------------------------------------------------------------------------- #
# uninstall
# --------------------------------------------------------------------------- #

if [ "$MODE" = "uninstall" ]; then
  echo "Stopping and removing ${SERVICE} (session data is untouched)."
  as_root systemctl stop "$SERVICE" 2>/dev/null || true
  as_root systemctl disable "$SERVICE" 2>/dev/null || true
  as_root rm -f "${UNIT_DIR}/${SERVICE}"
  as_root systemctl daemon-reload
  echo "Removed ${UNIT_DIR}/${SERVICE}"
  exit 0
fi

# --------------------------------------------------------------------------- #
# render
# --------------------------------------------------------------------------- #

config_json="$($PISCAN_PI_CMD --config "$CONFIG" config --json)"
data_root="$(printf '%s' "$config_json" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("data_root") or "")')"
port="$(printf '%s' "$config_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["api"].get("port") or 8787)')"

[ -n "$data_root" ] || fail "paths.data_root is unset in $CONFIG; the unit needs a data root"
[ -d "$data_root" ] || fail "data root does not exist: $data_root"

config_warnings="$(printf '%s' "$config_json" | python3 -c 'import json,sys; print("; ".join(json.load(sys.stdin).get("warnings") or []))')"
if [ -n "$config_warnings" ]; then
  echo "WARNING: ${config_warnings}" >&2
fi

render() {
  sed \
    -e "s|@USER@|$(id -un)|g" \
    -e "s|@GROUP@|$(id -gn)|g" \
    -e "s|@REPO@|${REPO_ROOT}|g" \
    -e "s|@CONFIG@|${CONFIG}|g" \
    -e "s|@VENV@|${VENV}|g" \
    -e "s|@DATA_ROOT@|${data_root}|g" \
    "$TEMPLATE"
}

rendered="$(render)"

if [ "$MODE" = "dry-run" ]; then
  echo "# would install ${UNIT_DIR}/${SERVICE} (port ${port}, data root ${data_root})"
  printf '%s\n' "$rendered"
  exit 0
fi

# --------------------------------------------------------------------------- #
# check
# --------------------------------------------------------------------------- #

if [ "$MODE" = "check" ]; then
  status=0
  if [ ! -f "${UNIT_DIR}/${SERVICE}" ]; then
    echo "not installed: ${UNIT_DIR}/${SERVICE}" >&2
    status=1
  elif ! diff -q <(printf '%s\n' "$rendered") "${UNIT_DIR}/${SERVICE}" >/dev/null 2>&1; then
    echo "installed unit differs from the rendered template" >&2
    diff -u "${UNIT_DIR}/${SERVICE}" <(printf '%s\n' "$rendered") >&2 || true
    status=1
  else
    echo "unit:     ${UNIT_DIR}/${SERVICE} (matches template)"
  fi

  active="$(systemctl is-active "$SERVICE" 2>/dev/null || true)"
  enabled="$(systemctl is-enabled "$SERVICE" 2>/dev/null || true)"
  echo "active:   ${active:-unknown}"
  echo "enabled:  ${enabled:-unknown}"

  if curl -fsS --max-time 3 "http://127.0.0.1:${port}/health" >/dev/null 2>&1; then
    echo "health:   http://127.0.0.1:${port}/health OK"
  else
    echo "health:   no answer on 127.0.0.1:${port}" >&2
    status=1
  fi
  exit "$status"
fi

# --------------------------------------------------------------------------- #
# install
# --------------------------------------------------------------------------- #

echo "Installing ${UNIT_DIR}/${SERVICE}"
printf '%s\n' "$rendered" > "/tmp/${SERVICE}.rendered"
as_root install -m 0644 "/tmp/${SERVICE}.rendered" "${UNIT_DIR}/${SERVICE}"
rm -f "/tmp/${SERVICE}.rendered"

as_root systemctl daemon-reload
as_root systemctl enable "$SERVICE" >/dev/null
as_root systemctl restart "$SERVICE"

for _ in $(seq 1 20); do
  if curl -fsS --max-time 2 "http://127.0.0.1:${port}/health" >/dev/null 2>&1; then
    echo "Running: http://127.0.0.1:${port}/ (api + touch UI)"
    curl -fsS --max-time 3 "http://127.0.0.1:${port}/health"
    echo
    echo "Logs: journalctl -u ${SERVICE} -f"
    exit 0
  fi
  sleep 0.5
done

echo "Service did not answer on 127.0.0.1:${port} within 10s." >&2
as_root systemctl --no-pager --full status "$SERVICE" >&2 || true
as_root journalctl -u "$SERVICE" --no-pager -n 25 >&2 || true
exit 1
