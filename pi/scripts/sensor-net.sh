#!/usr/bin/env bash
# pi/scripts/sensor-net.sh
#
# Inspect (and optionally set up) the dedicated L2 sensor link on the Pi.
#
# SAFETY: this script never touches Wi-Fi, the default route, SSH or Tailscale.
# The sensor link is a private point-to-point subnet with NO gateway, so the Pi
# keeps using its existing management path. Default mode is read-only; nothing
# changes unless you pass --apply, and --revert puts it back.
#
# Usage:
#   pi/scripts/sensor-net.sh                  # report (same as --check)
#   pi/scripts/sensor-net.sh --check          # report; exit 1 if not ready
#   pi/scripts/sensor-net.sh --plan           # print the exact commands
#   pi/scripts/sensor-net.sh --apply          # create the profile (NetworkManager)
#   pi/scripts/sensor-net.sh --revert         # remove the profile again
#
# Options:
#   --interface NAME   sensor interface (default: sensor.interface in config, eth0)
#   --host-ip ADDR     Pi address on the sensor link (default: sensor.host_ip)
#   --prefix LEN       prefix length (default: 24)
#   --config PATH      pi/config.toml (default: repo pi/config.toml)
#
# Persistence uses NetworkManager (nmcli) because Raspberry Pi OS/Debian images
# ship it. Without NetworkManager this script refuses to apply rather than
# writing a half-understood network config.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

MODE="check"
INTERFACE=""
HOST_IP=""
PREFIX="24"
CONFIG="${PISCAN_CONFIG:-${REPO_ROOT}/pi/config.toml}"
PROFILE="piscan-sensor"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --check) MODE="check"; shift ;;
    --plan | --dry-run) MODE="plan"; shift ;;
    --apply) MODE="apply"; shift ;;
    --revert) MODE="revert"; shift ;;
    --interface) INTERFACE="$2"; shift 2 ;;
    --host-ip) HOST_IP="$2"; shift 2 ;;
    --prefix) PREFIX="$2"; shift 2 ;;
    --config) CONFIG="$2"; shift 2 ;;
    -h | --help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

fail() { echo "ERROR: $*" >&2; exit 1; }

# --------------------------------------------------------------------------- #
# defaults from the Pi config (no TOML parser here; this section is flat)
# --------------------------------------------------------------------------- #

config_value() {
  local key="$1"
  [ -f "$CONFIG" ] || return 0
  awk -v section="sensor" -v key="$key" '
    /^\[/ { in_section = ($0 ~ "^\\[" section "\\]") ; next }
    in_section && $0 ~ "^[ \t]*" key "[ \t]*=" {
      sub(/^[^=]*=[ \t]*/, "")
      gsub(/^"|"$/, "")
      sub(/[ \t]+#.*$/, "")
      print
      exit
    }
  ' "$CONFIG"
}

[ -n "$INTERFACE" ] || INTERFACE="$(config_value interface)"
[ -n "$INTERFACE" ] || INTERFACE="eth0"
[ -n "$HOST_IP" ] || HOST_IP="$(config_value host_ip)"
[ -n "$HOST_IP" ] || fail "no --host-ip and sensor.host_ip is unset in $CONFIG"

SENSOR_IP="$(config_value sensor_ip)"
HOST_PORT="$(config_value host_port)"

# --------------------------------------------------------------------------- #
# report
# --------------------------------------------------------------------------- #

has_address() {
  ip -4 addr show dev "$INTERFACE" 2>/dev/null | grep -q "inet ${HOST_IP}/"
}

if [ "$MODE" = "revert" ]; then
  command -v nmcli >/dev/null 2>&1 || fail "nmcli not found; nothing to revert"
  if nmcli -t connection show | grep -qx "$PROFILE"; then
    echo "Removing NetworkManager profile '${PROFILE}' (no scan data is touched)."
    sudo -n nmcli connection delete "$PROFILE" 2>/dev/null || sudo nmcli connection delete "$PROFILE"
  else
    echo "No '${PROFILE}' profile to remove."
  fi
  exit 0
fi

echo "sensor interface : ${INTERFACE}"
if ip link show dev "$INTERFACE" >/dev/null 2>&1; then
  state="$(cat "/sys/class/net/${INTERFACE}/operstate" 2>/dev/null || echo unknown)"
  echo "link state       : ${state}"
  ip -4 -br addr show dev "$INTERFACE" | sed 's/^/addresses        : /'
else
  echo "link state       : MISSING (no such interface)"
fi
echo "pi on sensor lan : ${HOST_IP}/${PREFIX} ${SENSOR_IP:+(sensor ${SENSOR_IP})}"
echo "udp listen port  : ${HOST_PORT:-6201}"
echo "default route    : $(ip route show default 2>/dev/null | head -n1)"

if has_address; then
  echo "status           : READY — ${HOST_IP}/${PREFIX} is on ${INTERFACE}"
  exit 0
fi

echo "status           : NOT READY — ${HOST_IP}/${PREFIX} is not on ${INTERFACE}"
echo
echo "Wi-Fi, SSH and Tailscale are not touched: this profile has no gateway,"
echo "so the Pi keeps its existing management path."

if [ "$MODE" = "check" ]; then
  echo "Run with --plan to see the commands, or --apply to create the profile."
  exit 1
fi

NMCLI_ARGS=(
  connection add type ethernet ifname "$INTERFACE" con-name "$PROFILE"
  ipv4.method manual
  ipv4.addresses "${HOST_IP}/${PREFIX}"
  ipv4.never-default yes
  ipv6.method disabled
  connection.autoconnect yes
)

if [ "$MODE" = "plan" ]; then
  echo
  echo "# commands that would run:"
  printf 'nmcli'
  printf ' %q' "${NMCLI_ARGS[@]}"
  echo
  echo "# then: nmcli connection up ${PROFILE}"
  exit 1
fi

command -v nmcli >/dev/null 2>&1 ||
  fail "nmcli not found; refusing to write a network config by hand"

if nmcli -t connection show | grep -qx "$PROFILE"; then
  echo "Profile '${PROFILE}' already exists; bringing it up."
else
  echo "Creating NetworkManager profile '${PROFILE}' on ${INTERFACE}."
  sudo -n nmcli "${NMCLI_ARGS[@]}" 2>/dev/null || sudo nmcli "${NMCLI_ARGS[@]}"
fi

sudo -n nmcli connection up "$PROFILE" >/dev/null 2>&1 ||
  sudo nmcli connection up "$PROFILE" >/dev/null

sleep 1
if has_address; then
  echo "READY — ${HOST_IP}/${PREFIX} is up on ${INTERFACE}."
  echo "Next: ~/.venvs/piscan/bin/piscan-pi capture --name \"...\" --source live"
  exit 0
fi

echo "Profile created but ${HOST_IP}/${PREFIX} is not visible yet." >&2
ip -4 -br addr show dev "$INTERFACE" >&2 || true
exit 1
