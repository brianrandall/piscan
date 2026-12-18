#!/usr/bin/env bash
# Keep the Pi studio mirror updated from the Mac while the Mac is awake.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
INTERVAL="${PISCAN_PUBLISH_INTERVAL:-10}"
while true; do
  "$HERE/publish-to-pi.sh" || true
  sleep "$INTERVAL"
done
