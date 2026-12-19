#!/usr/bin/env bash
# piScan global installer (run on the Mac; installs the Mac and Pi sides)
#
# What it does:
#   - asks for SSH connection details for the Pi and configures an SSH alias
#   - asks where piScan source/docs should live on the Pi and on this Mac
#   - asks where raw scans and the Mac app/ data folder should live
#   - copies this checkout to the chosen Pi and Mac install paths
#   - creates/updates Python virtualenvs on both machines and installs packages
#   - sets up Pi config, piScan services, kiosk autostart and the Pi mirror
#   - installs the Mac watcher and publish LaunchAgents for the chosen paths
#
# Usage:
#   ./install.sh [--dry-run] [--run-tests]
#
# The script is interactive. It never deletes existing scan data and never
# changes SSH/Tailscale/RustDesk service settings; it only adds a piScan SSH
# host alias in ~/.ssh/config if the chosen alias does not exist yet.

set -euo pipefail

DRY_RUN=0
RUN_TESTS=0
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --run-tests) RUN_TESTS=1 ;;
    -h | --help)
      sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
  shift
done

say() { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

ask() {
  local prompt="$1" default="${2-}" answer=""
  if [ -n "$default" ]; then
    printf '%s [%s]: ' "$prompt" "$default" >&2
  else
    printf '%s: ' "$prompt" >&2
  fi
  IFS= read -r answer || true
  if [ -z "$answer" ]; then answer="$default"; fi
  printf '%s' "$answer"
}

confirm() {
  local prompt="$1" default="${2:-y}" answer=""
  printf '%s [%s]: ' "$prompt" "$default" >&2
  IFS= read -r answer || true
  if [ -z "$answer" ]; then answer="$default"; fi
  case "$answer" in
    [Yy]*) return 0 ;;
    *) return 1 ;;
  esac
}

expand_local() {
  case "$1" in
    "~") printf '%s' "$HOME" ;;
    "~/"*) printf '%s/%s' "$HOME" "${1#\~/}" ;;
    *) printf '%s' "$1" ;;
  esac
}

validate_local_path() {
  local value="$1" label="$2"
  [ -n "$value" ] || die "$label cannot be empty"
  case "$value" in
    /*) ;;
    *) die "$label must be an absolute path (or start with ~): $value" ;;
  esac
  case "$value" in
    *'|'*|*'&'*|*'<'*|*'>'*)
      die "$label contains unsupported characters (<, >, & or |): $value"
      ;;
  esac
}

validate_remote_path() {
  local value="$1" label="$2"
  [ -n "$value" ] || die "$label cannot be empty"
  case "$value" in
    /*) ;;
    *) die "$label must be an absolute path on the Pi: $value" ;;
  esac
  case "$value" in
    *[!A-Za-z0-9._/-]*)
      die "$label may contain only letters, digits, dot, underscore, dash and slash: $value"
      ;;
  esac
}

sq() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

remote() {
  ssh -o BatchMode=yes -o ConnectTimeout=15 "$SSH_ALIAS" "$@"
}

alias_in_ssh_config() {
  local alias="$1" cfg="$HOME/.ssh/config"
  [ -f "$cfg" ] || return 1
  grep -Eq "^[[:space:]]*[Hh]ost[[:space:]]+([^#]*[[:space:]])?${alias}([[:space:]]|$)" "$cfg"
}

ssh_config_value() {
  local alias="$1" field="$2"
  ssh -G "$alias" 2>/dev/null | awk -v key="$field" '$1 == key { print $2; exit }'
}

write_ssh_alias() {
  local cfg="$HOME/.ssh/config" alias="$1" host="$2" user="$3" port="$4" key="$5"
  local block tmp
  block="$(mktemp)"
  {
    echo "# >>> piScan managed SSH alias >>>"
    echo "Host $alias"
    echo "  HostName $host"
    echo "  User $user"
    echo "  Port $port"
    if [ -n "$key" ]; then
      echo "  IdentityFile $key"
    fi
    echo "  IdentitiesOnly yes"
    echo "# <<< piScan managed SSH alias <<<"
  } > "$block"
  mkdir -p "$HOME/.ssh"
  chmod 700 "$HOME/.ssh" 2>/dev/null || true
  touch "$cfg"
  if grep -q '# >>> piScan managed SSH alias >>>' "$cfg"; then
    tmp="$(mktemp)"
    awk '
      /# >>> piScan managed SSH alias >>>/ { skip = 1; next }
      /# <<< piScan managed SSH alias <<</ { skip = 0; next }
      !skip { print }
    ' "$cfg" > "$tmp"
    cat "$block" >> "$tmp"
    cat "$tmp" > "$cfg"
    rm -f "$tmp"
  else
    if [ -s "$cfg" ]; then echo >> "$cfg"; fi
    cat "$block" >> "$cfg"
  fi
  chmod 600 "$cfg"
  rm -f "$block"
}

align_defaults_from_alias() {
  D_HOST="raspberrypi.local"
  D_USER="pi"
  D_PORT="22"
  D_KEY=""
  if command -v ssh >/dev/null 2>&1 && alias_in_ssh_config "piscan"; then
    local host user port key
    host="$(ssh_config_value piscan hostname)"
    user="$(ssh_config_value piscan user)"
    port="$(ssh_config_value piscan port)"
    key="$(ssh_config_value piscan identityfile)"
    [ -n "$host" ] && D_HOST="$host"
    [ -n "$user" ] && D_USER="$user"
    [ -n "$port" ] && D_PORT="$port"
    [ -n "$key" ] && D_KEY="$(expand_local "$key")"
  fi
}

if [ "$(uname -s)" != "Darwin" ]; then
  die "Run this installer on the Mac (it configures both the Mac and the Pi)."
fi

align_defaults_from_alias

say "piScan global installer"
info "Source checkout: $ROOT"
info "This will configure the Mac side locally and install the Pi side over SSH."
info "Prerequisites: SSH key access to the Pi, passwordless sudo on the Pi, Python 3.10+ on Mac and 3.11+ on Pi."
echo

# ---------------------------------------------------------------------------
# 1. SSH connection details
# ---------------------------------------------------------------------------
say "1/7  Pi SSH connection"
SSH_HOST="$(ask 'Pi hostname or IP address' "$D_HOST")"
SSH_USER="$(ask 'Pi SSH username' "$D_USER")"
SSH_PORT="$(ask 'Pi SSH port' "$D_PORT")"
SSH_KEY="$(ask 'SSH identity file on this Mac (blank for ssh default)' "$D_KEY")"
if [ -n "$SSH_KEY" ]; then
  SSH_KEY="$(expand_local "$SSH_KEY")"
fi
SSH_ALIAS="$(ask 'SSH host alias to use on this Mac' "piscan")"
case "$SSH_ALIAS" in
  ''|*[!A-Za-z0-9._-]*) die "SSH alias may contain only letters, digits, dot, underscore and dash" ;;
esac
case "$SSH_PORT" in
  ''|*[!0-9]*) die "Pi SSH port must be a number" ;;
esac

# Resolve the alias either by updating a matching existing alias or by adding
# our own managed block. We never rewrite an unrelated existing Host block.
alias_matches=0
if alias_in_ssh_config "$SSH_ALIAS"; then
  eff_host="$(ssh_config_value "$SSH_ALIAS" hostname)"
  eff_user="$(ssh_config_value "$SSH_ALIAS" user)"
  eff_port="$(ssh_config_value "$SSH_ALIAS" port)"
  eff_key="$(ssh_config_value "$SSH_ALIAS" identityfile)"
  [ -n "$eff_key" ] && eff_key="$(expand_local "$eff_key")"
  if [ "$eff_host" = "$SSH_HOST" ] && [ "$eff_user" = "$SSH_USER" ] \
     && [ "$eff_port" = "$SSH_PORT" ] && { [ -z "$SSH_KEY" ] || [ "$eff_key" = "$SSH_KEY" ]; }; then
    alias_matches=1
  fi
fi

if [ "$DRY_RUN" = 1 ]; then
  PI_HOME="/home/$SSH_USER"
  if [ "$alias_matches" = 0 ]; then
    if alias_in_ssh_config "$SSH_ALIAS"; then
      info "[dry-run] existing ~/.ssh/config alias '$SSH_ALIAS' differs; would require manual update or another alias"
    else
      info "[dry-run] would add Host $SSH_ALIAS (HostName $SSH_HOST, User $SSH_USER, Port $SSH_PORT${SSH_KEY:+, IdentityFile $SSH_KEY}) to ~/.ssh/config"
    fi
  fi
  info "[dry-run] would test: ssh $SSH_ALIAS"
else
  if [ "$alias_matches" = 1 ]; then
    info "Using existing SSH alias '$SSH_ALIAS'."
  else
    if alias_in_ssh_config "$SSH_ALIAS"; then
      die "SSH alias '$SSH_ALIAS' already exists in ~/.ssh/config with different settings. Choose a different alias or update ~/.ssh/config manually."
    fi
    step_ssh="Adding SSH alias '$SSH_ALIAS' to ~/.ssh/config"
    info "$step_ssh"
    write_ssh_alias "$SSH_ALIAS" "$SSH_HOST" "$SSH_USER" "$SSH_PORT" "$SSH_KEY"
  fi
  say "Testing SSH connection to $SSH_ALIAS ..."
  if ! PI_HOME="$(remote 'printf "%s" "$HOME"')"; then
    die "SSH connection to '$SSH_ALIAS' failed. Check host/user/key/port and try again."
  fi
  [ -n "$PI_HOME" ] || die "could not determine the Pi user's home directory"
  info "Connected to Pi home: $PI_HOME"
fi

# ---------------------------------------------------------------------------
# 2. Install paths
# ---------------------------------------------------------------------------
default_pi_install="$PI_HOME/piScan"
if [ "$DRY_RUN" = 0 ] && remote "test -d $(sq "$PI_HOME/Documents/piScan")"; then
  default_pi_install="$PI_HOME/Documents/piScan"
fi
PI_INSTALL_INPUT="$(ask 'Where would you like files to be installed on your PI?' "$default_pi_install")"
PI_INSTALL="$(printf '%s' "$PI_INSTALL_INPUT" | sed "s|^~/|$PI_HOME/|")"

# Read existing data_root from a previous install if present, so upgrades keep it.
existing_data_root=""
if [ "$DRY_RUN" = 0 ]; then
  existing_data_root="$(remote "if [ -f $(sq "$PI_INSTALL/pi/config.toml") ]; then python3 - $(sq "$PI_INSTALL/pi/config.toml") <<'PY'
import sys, tomllib
try:
    data = tomllib.load(open(sys.argv[1], "rb"))
    print(data.get("paths", {}).get("data_root") or "")
except Exception:
    print("")
PY
fi" 2>/dev/null || true)"
fi
default_pi_data="${existing_data_root:-$PI_HOME/piscan-test-data}"
PI_DATA_INPUT="$(ask 'Where should Pi scan data be stored on your PI?' "$default_pi_data")"
PI_DATA="$(printf '%s' "$PI_DATA_INPUT" | sed "s|^~/|$PI_HOME/|")"
PI_VENV_INPUT="$(ask 'Pi virtualenv path' "$PI_HOME/.venvs/piscan")"
PI_VENV="$(printf '%s' "$PI_VENV_INPUT" | sed "s|^~/|$PI_HOME/|")"

MAC_ROOT_INPUT="$(ask 'Where would you like piScan files to be installed on this Mac?' "$ROOT")"
MAC_ROOT="$(expand_local "$MAC_ROOT_INPUT")"
MAC_VENV_INPUT="$(ask 'Mac virtualenv path' "$HOME/.venvs/piscan-mac")"
MAC_VENV="$(expand_local "$MAC_VENV_INPUT")"

validate_remote_path "$PI_INSTALL" "Pi install path"
validate_remote_path "$PI_DATA" "Pi data path"
validate_remote_path "$PI_VENV" "Pi virtualenv path"
validate_local_path "$MAC_ROOT" "Mac install path"
validate_local_path "$MAC_VENV" "Mac virtualenv path"
if [ "$MAC_ROOT" = "/" ] || [ "$PI_INSTALL" = "/" ] || [ "$PI_DATA" = "/" ]; then
  die "Refusing to install into /"
fi
case "$MAC_ROOT" in
  "$ROOT") ;;
  "$ROOT"/*) die "Mac install path cannot be inside the source checkout: $MAC_ROOT" ;;
esac
if [ "$MAC_ROOT" = "$ROOT" ] && [ "$MAC_VENV" = "$MAC_ROOT" ]; then
  die "Mac virtualenv cannot be the install root"
fi

# Derived paths
MAC_DATA="$MAC_ROOT/app"
PI_STUDIO_DATA="$PI_HOME/piscan-studio-data"
PI_POWER_DIR="$PI_HOME/piscan-power"
PI_STATE_DIR="$PI_HOME/.local/state/piscan-kiosk"

say "Install summary"
info "SSH alias:          $SSH_ALIAS -> $SSH_USER@$SSH_HOST:$SSH_PORT"
info "Pi install path:    $PI_INSTALL"
info "Pi scan data:       $PI_DATA"
info "Pi virtualenv:      $PI_VENV"
info "Pi studio mirror:   $PI_STUDIO_DATA"
info "Mac install path:   $MAC_ROOT"
info "Mac app/ data root: $MAC_DATA"
info "Mac virtualenv:     $MAC_VENV"
info "Source checkout:    $ROOT"
echo
if [ "$DRY_RUN" = 1 ]; then
  say "Dry run — no files, services, SSH config or launchd agents were changed."
  exit 0
fi
if ! confirm "Proceed with installation?" "y"; then
  echo "Cancelled."
  exit 0
fi

# ---------------------------------------------------------------------------
# 3. Helper prerequisites
# ---------------------------------------------------------------------------
say "3/7  Checking prerequisites"
if [ ! -d "$ROOT/mac" ] || [ ! -d "$ROOT/pi" ] || [ ! -f "$ROOT/mac/pyproject.toml" ] || [ ! -f "$ROOT/pi/pyproject.toml" ]; then
  die "This script must live in the root of a piScan checkout (missing mac/ or pi/)"
fi
if command -v /opt/homebrew/bin/rsync >/dev/null 2>&1; then
  RSYNC_BIN="/opt/homebrew/bin/rsync"
else
  RSYNC_BIN="$(command -v rsync || true)"
fi
[ -n "$RSYNC_BIN" ] && [ -x "$RSYNC_BIN" ] || die "rsync is required on the Mac"
if ! remote "sudo -n true >/dev/null 2>&1"; then
  die "The Pi user '$SSH_USER' needs passwordless sudo to install systemd services/kiosk. Configure it or install services manually."
fi
if ! remote "python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'" >/dev/null 2>&1; then
  die "The Pi needs Python 3.11 or newer (for tomllib)."
fi

# Pick a Mac Python (prefer 3.12, which matches the tested environment).
MAC_PYTHON="${PISCAN_MAC_PYTHON:-}"
if [ -z "$MAC_PYTHON" ]; then
  for candidate in python3.12 python3.13 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
      MAC_PYTHON="$(command -v "$candidate")"
      break
    fi
  done
fi
[ -n "$MAC_PYTHON" ] || die "Python 3.10+ is required on the Mac"
info "Mac Python: $MAC_PYTHON ($("$MAC_PYTHON" --version 2>&1))"

# ---------------------------------------------------------------------------
# 4. Copy source to the chosen Mac and Pi install paths
# ---------------------------------------------------------------------------
say "4/7  Installing piScan files"
RSYNC_EXCLUDES=(
  --exclude '.DS_Store'
  --exclude '__pycache__/'
  --exclude '*.py[cod]'
  --exclude '.pytest_cache/'
  --exclude '*.egg-info/'
  --exclude '.venv/'
  --exclude 'venv/'
  --exclude 'app/'
  --exclude 'PDF_instructions/'
  --exclude 'skpExportPatch/'
  --exclude '3DmodelPatch/'
  --exclude 'pi/config.toml'
  --exclude '*.log'
)

if [ "$MAC_ROOT" != "$ROOT" ]; then
  info "Copying Mac source to $MAC_ROOT"
  mkdir -p "$MAC_ROOT"
  "$RSYNC_BIN" -a "${RSYNC_EXCLUDES[@]}" "$ROOT/" "$MAC_ROOT/"
else
  info "Using existing Mac checkout at $MAC_ROOT"
fi
mkdir -p "$MAC_DATA"

info "Copying Pi source/docs to $PI_INSTALL"
remote "mkdir -p $(sq "$PI_INSTALL") $(sq "$PI_DATA") $(sq "$PI_STUDIO_DATA") $(sq "$PI_POWER_DIR") $(sq "$PI_STATE_DIR")"
"$RSYNC_BIN" -a "${RSYNC_EXCLUDES[@]}" -e "ssh -o BatchMode=yes" "$MAC_ROOT/" "$SSH_ALIAS:$PI_INSTALL/"

# ---------------------------------------------------------------------------
# 5. Create virtualenvs and install packages
# ---------------------------------------------------------------------------
say "5/7  Creating virtualenvs and installing packages"
if [ ! -x "$MAC_VENV/bin/python" ]; then
  info "Creating Mac virtualenv: $MAC_VENV"
  "$MAC_PYTHON" -m venv "$MAC_VENV"
else
  info "Updating Mac virtualenv: $MAC_VENV"
fi
"$MAC_VENV/bin/python" -m pip install --disable-pip-version-check --upgrade pip setuptools wheel
"$MAC_VENV/bin/python" -m pip install --disable-pip-version-check -e "$MAC_ROOT/mac[test]"
"$MAC_VENV/bin/python" -m pip install --disable-pip-version-check numpy scipy openskp cloth-simulation-filter
"$MAC_VENV/bin/python" - <<'PY'
import numpy, scipy, json, openskp, CSF
print("Mac packages OK: numpy", numpy.__version__, "scipy", scipy.__version__, "openskp", getattr(openskp, "__version__", "?"))
PY

info "Creating/updating Pi virtualenv: $PI_VENV"
if ! remote "python3 -m venv --help >/dev/null 2>&1"; then
  info "Installing python3-venv on the Pi"
  remote "sudo -n apt-get update && sudo -n apt-get install -y python3-venv rsync"
fi
remote "python3 -m venv $(sq "$PI_VENV") && $(sq "$PI_VENV/bin/python") -m pip install --disable-pip-version-check --upgrade pip setuptools wheel && $(sq "$PI_VENV/bin/python") -m pip install --disable-pip-version-check -e $(sq "$PI_INSTALL/pi[test]")"
remote "$(sq "$PI_VENV/bin/piscan-pi") --help >/dev/null"
info "Pi packages OK"

# ---------------------------------------------------------------------------
# 6. Pi config and services
# ---------------------------------------------------------------------------
say "6/7  Configuring Pi and Mac services"
PI_CONFIG="$PI_INSTALL/pi/config.toml"
if remote "test -f $(sq "$PI_CONFIG")"; then
  info "Keeping existing Pi config: $PI_CONFIG"
  if [ -n "$existing_data_root" ] && [ "$existing_data_root" != "$PI_DATA" ]; then
    backup="$PI_CONFIG.bak.$(date +%Y%m%d%H%M%S)"
    info "Updating data_root to $PI_DATA (backup: $backup)"
    remote "cp -a $(sq "$PI_CONFIG") $(sq "$backup") && python3 - $(sq "$PI_CONFIG") $(sq "$PI_DATA")" <<'PY'
import re, sys
path, value = sys.argv[1], sys.argv[2]
text = open(path, encoding="utf-8").read()
replacement = 'data_root = "' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
if re.search(r"(?m)^\s*data_root\s*=", text):
    text = re.sub(r"(?m)^\s*data_root\s*=.*$", replacement, text, count=1)
else:
    text = text.replace("[paths]\n", "[paths]\n" + replacement + "\n", 1)
open(path, "w", encoding="utf-8").write(text)
PY
  fi
else
  info "Writing Pi config: $PI_CONFIG"
  tmp_config="$(mktemp)"
  python3 - "$ROOT/pi/config.example.toml" "$PI_DATA" > "$tmp_config" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
value = sys.argv[2]
text = re.sub(r"(?m)^\s*data_root\s*=.*$", 'data_root = "' + value + '"', text, count=1)
text = re.sub(r"(?m)^\s*source\s*=.*$", 'source = "live"', text, count=1)
sys.stdout.write(text)
PY
  ssh -o BatchMode=yes "$SSH_ALIAS" "cat > $(sq "$PI_CONFIG")" < "$tmp_config"
  rm -f "$tmp_config"
fi
remote "mkdir -p $(sq "$PI_DATA")"

info "Installing Pi capture/studio services"
remote "cd $(sq "$PI_INSTALL") && PISCAN_VENV=$(sq "$PI_VENV") ./pi/scripts/install-service.sh"
remote "cd $(sq "$PI_INSTALL") && PISCAN_VENV=$(sq "$PI_VENV") PISCAN_STUDIO_DATA=$(sq "$PI_STUDIO_DATA") PISCAN_POWER_DIR=$(sq "$PI_POWER_DIR") PISCAN_KIOSK_STATE_DIR=$(sq "$PI_STATE_DIR") ./pi/kiosk/install.sh"

info "Installing Mac watcher and publish LaunchAgents"
"$MAC_ROOT/mac/scripts/install-agent.sh" \
  --data-root "$MAC_DATA" \
  --host "$SSH_ALIAS" \
  --remote-root "$PI_DATA" \
  --remote-script "$PI_INSTALL/pi/scripts/list-completed.py" \
  --rsync-bin "$RSYNC_BIN" \
  --venv "$MAC_VENV" \
  --no-precheck
"$MAC_ROOT/mac/scripts/install-publish.sh" \
  --root "$MAC_ROOT" \
  --data-root "$MAC_DATA" \
  --host "$SSH_ALIAS" \
  --remote-dir "$PI_STUDIO_DATA" \
  --interval 10

# ---------------------------------------------------------------------------
# 7. Smoke checks
# ---------------------------------------------------------------------------
say "7/7  Verifying installation"
"$MAC_VENV/bin/piscan" --help >/dev/null
info "Mac CLI OK: $MAC_VENV/bin/piscan"
if "$MAC_VENV/bin/piscan" pull \
    --data-root "$MAC_DATA" \
    --host "$SSH_ALIAS" \
    --remote-root "$PI_DATA" \
    --remote-script "$PI_INSTALL/pi/scripts/list-completed.py" \
    --rsync-bin "$RSYNC_BIN" \
    --dry-run >/dev/null; then
  info "Mac watcher listing dry-run OK"
else
  warn "Mac watcher dry-run could not list the Pi yet; check the watcher log after it retries"
fi
sleep 2
remote "systemctl is-active piscan-pi piscan-web piscan-power" >/dev/null
info "Pi services active"
if remote "curl -fsS --max-time 5 http://127.0.0.1:8787/health >/dev/null 2>&1"; then
  info "Pi capture API health OK (127.0.0.1:8787)"
else
  warn "Pi capture API did not answer on 127.0.0.1:8787 yet (check: ssh $SSH_ALIAS 'journalctl -u piscan-pi -n 50')"
fi
if remote "curl -fsS --max-time 5 http://127.0.0.1:5199/api/health >/dev/null 2>&1"; then
  info "Pi studio mirror health OK (127.0.0.1:5199)"
else
  warn "Pi studio mirror did not answer on 127.0.0.1:5199 yet (check: ssh $SSH_ALIAS 'journalctl -u piscan-web -n 50')"
fi

if [ "$RUN_TESTS" = 1 ]; then
  say "Running test suites"
  (cd "$MAC_ROOT" && PYTHONPATH="$MAC_ROOT/mac:$MAC_ROOT/pi" "$MAC_VENV/bin/python" -m pytest -q mac/tests)
  remote "cd $(sq "$PI_INSTALL") && env -u PISCAN_CONFIG $(sq "$PI_VENV/bin/pytest") -q pi/tests"
fi

say "piScan installation complete"
cat <<SUMMARY
  Mac checkout:     $MAC_ROOT
  Mac app/ data:    $MAC_DATA
  Mac virtualenv:   $MAC_VENV
  Pi checkout:      $PI_INSTALL
  Pi scan data:     $PI_DATA
  Pi virtualenv:    $PI_VENV
  SSH alias:        $SSH_ALIAS
  Logs (Mac):       ~/Library/Logs/piScan/watch.log, publish.log
  Mac web UI:       $MAC_VENV/bin/piscan serve --data-root "$MAC_DATA" --port 5199
  Pi capture UI:    http://<pi>:8787 (or the Pi touchscreen kiosk)
SUMMARY
