#!/usr/bin/env bash
set -euo pipefail
# Quick Mac dev environment check for piScan (read-only).

echo "== system =="
sw_vers 2>/dev/null | head -2 || true
uname -m
echo
echo "== tools =="
for cmd in git python3 node npm docker tailscale ssh shasum rsync /opt/homebrew/bin/rsync; do
  if command -v "$cmd" >/dev/null 2>&1 || [[ -x "$cmd" ]]; then
    printf '%s: ' "$cmd"
    ("$cmd" --version 2>/dev/null | head -1) || echo "present"
  else
    printf '%s: MISSING\n' "$cmd"
  fi
done
echo
echo "== repo =="
cd "$(dirname "$0")/../.."
pwd
git status --short | head -20 || true
echo
echo "== fixture manifest =="
(cd contracts/fixtures/session-synthetic && shasum -a 256 -c manifest.sha256)
echo
echo "== piscan mac venv =="
VENV="$HOME/.venvs/piscan-mac"
if [ -x "$VENV/bin/piscan" ]; then
  "$VENV/bin/piscan" --version
  "$VENV/bin/piscan" verify contracts/fixtures/session-synthetic --quiet && echo "verify: OK"
  if [ -x "$VENV/bin/pytest" ]; then
    "$VENV/bin/pytest" mac/tests -q
  fi
else
  echo "MISSING: $VENV (create with python3.12 -m venv and pip install -e './mac[test]')"
fi
