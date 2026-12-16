#!/usr/bin/env bash
# Runs inside the pinned piscan-lio:noetic container.
# Mounts:
#   /opt/piscan        repository read-only
#   /input-session     piScan session directory read-only (raw/packets.bin)
#   /work              writable output/work directory
set -eo pipefail

source /opt/ros/noetic/setup.bash
source /opt/lio/devel/setup.bash

WORK="${WORK:-/work}"
SESSION="${SESSION:-/input-session}"
SCAN_PACKETS="${SCAN_PACKETS:-18}"
RANGE_LIMIT="${RANGE_LIMIT:-100.0}"
PLAY_RATE="${PLAY_RATE:-0.5}"
DRAIN_SECONDS="${LIO_DRAIN_SECONDS:-5}"
LIO_MAX_WAIT="${LIO_MAX_WAIT:-7200}"

mkdir -p "$WORK"
rm -f "$WORK/input.bag" "$WORK/input-report.json" "$WORK/odom.bag" \
      "$WORK/trajectory.json" "$WORK/trajectory.csv" "$WORK/map.pcd" \
      "$WORK/lio.log" "$WORK/play.log" "$WORK/record.log" "$WORK/roscore.log"

# 1. Native packet log -> ROS bag (authoritative timestamps/IMU/points).
python3 /opt/piscan/mac/lio/packet_to_bag.py \
  --packets "$SESSION/raw/packets.bin" \
  --output "$WORK/input.bag" \
  --report "$WORK/input-report.json" \
  --scan-packets "$SCAN_PACKETS" \
  --range-limit "$RANGE_LIMIT"

# 2. Start ROS + Point-LIO + odometry recorder, then play the bag.
PCD=/opt/lio/src/point_lio_unilidar/PCD/scans.pcd
rm -f "$PCD"

roscore > "$WORK/roscore.log" 2>&1 &
ROSCORE_PID=$!
LIO_PID=""
REC_PID=""

cleanup() {
  if [ -n "$REC_PID" ] && kill -0 "$REC_PID" 2>/dev/null; then
    kill -INT "$REC_PID" 2>/dev/null || true
    wait "$REC_PID" 2>/dev/null || true
  fi
  if [ -n "$LIO_PID" ] && kill -0 "$LIO_PID" 2>/dev/null; then
    kill -INT "$LIO_PID" 2>/dev/null || true
    wait "$LIO_PID" 2>/dev/null || true
  fi
  if [ -n "$ROSCORE_PID" ] && kill -0 "$ROSCORE_PID" 2>/dev/null; then
    kill -INT "$ROSCORE_PID" 2>/dev/null || true
    wait "$ROSCORE_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

for _ in $(seq 1 100); do
  if rosnode list >/dev/null 2>&1; then break; fi
  sleep 0.2
done
if ! rosnode list >/dev/null 2>&1; then
  echo "ERROR roscore did not start" >&2
  exit 10
fi

roslaunch /opt/piscan/mac/lio/mapping.launch > "$WORK/lio.log" 2>&1 &
LIO_PID=$!

READY=0
for _ in $(seq 1 300); do
  if rosnode list 2>/dev/null | grep -qx "/laserMapping"; then READY=1; break; fi
  if ! kill -0 "$LIO_PID" 2>/dev/null; then break; fi
  sleep 0.2
done
if [ "$READY" -ne 1 ]; then
  echo "ERROR Point-LIO node did not start" >&2
  tail -40 "$WORK/lio.log" >&2 || true
  exit 11
fi
sleep 1

rosbag record -O "$WORK/odom.bag" /pointlio/odom > "$WORK/record.log" 2>&1 &
REC_PID=$!
sleep 1

PLAY_RC=0
rosbag play --rate="$PLAY_RATE" --quiet "$WORK/input.bag" > "$WORK/play.log" 2>&1 || PLAY_RC=$?
sleep "$DRAIN_SECONDS"

kill -INT "$REC_PID" 2>/dev/null || true
wait "$REC_PID" 2>/dev/null || true
REC_PID=""

# Graceful shutdown makes Point-LIO flush PCD/scans.pcd.
kill -INT "$LIO_PID" 2>/dev/null || true
for _ in $(seq 1 "$LIO_MAX_WAIT"); do
  if ! kill -0 "$LIO_PID" 2>/dev/null; then break; fi
  sleep 1
done
if kill -0 "$LIO_PID" 2>/dev/null; then
  echo "ERROR Point-LIO did not exit in ${LIO_MAX_WAIT}s" >&2
  exit 12
fi
wait "$LIO_PID" 2>/dev/null || true
LIO_PID=""

if [ ! -s "$PCD" ]; then
  echo "ERROR Point-LIO did not write $PCD" >&2
  tail -60 "$WORK/lio.log" >&2 || true
  exit 13
fi
cp "$PCD" "$WORK/map.pcd"

python3 /opt/piscan/mac/lio/bag_to_trajectory.py \
  "$WORK/odom.bag" "$WORK/trajectory.json" "$WORK/trajectory.csv"

exit "$PLAY_RC"
