# Native packet log → Point-LIO registration

This directory holds the Mac-side offline registration pipeline for native
Unitree L2 packet logs (`raw/packets.bin`, `piscan-packets-v1`):

```
native packet log ──packet_to_bag.py──▶ ROS1 bag (native stamps, full IMU,
                                         per-point `time`, ring)
    ──Point-LIO (pinned container)──▶ registered `PCD/scans.pcd` + `/pointlio/odom`
    ──bag_to_trajectory.py──▶ trajectory.json/csv (full quaternion wxyz)
    ──piscan lio / piscan.lio──▶ derived registered session + site.json/glb (+ skp)
```

* `Dockerfile` pins Point-LIO upstream
  `unitreerobotics/point_lio_unilidar` at
  `18ed5976d8fab2bd8a5148c26a40692bd3c0dc91` (GPL-2.0). Point-LIO is built
  and executed as an external container; it is never linked or vendored into
  piScan.
* `unilidar_l2.yaml` / `mapping.launch` are the L2 configuration (lidar_type 5,
  18 lines, `time` in seconds, IMU-LiDAR extrinsics from the SDK2 ROS node).
  `publish_odometry_without_downsample` is explicitly `false` (the upstream
  YAML's `enable` string is not a ROS boolean).
* `packet_to_bag.py` decodes and CRC-checks the immutable packet log with
  `piscan_pi.l2_protocol`. It groups 18 point packets per scan and writes
  native timestamps, full-rate IMU quaternions (ROS `x,y,z,w` fields mapped
  from the SDK's `w,x,y,z` bytes), and per-point time offsets in seconds. A log
  with missing timestamps/IMU/points fails loudly with a JSON report.
* `entrypoint.sh` runs inside the container, orchestrates `roscore` →
  `laserMapping` → `rosbag record` → playback, lets Point-LIO flush
  `PCD/scans.pcd`, extracts odometry and exits non-zero on failures.
* `piscan lio reconstruct --data-root <root> --session <folder>` runs the whole
  thing on the Mac, writes work artifacts under
  `projects/<project>/processed/lio/<session>/` (report, logs, map.pcd,
  trajectory), creates a **derived** registered-map session under
  `projects/<project>/scans/` (never overwriting the source capture) and feeds
  the existing site reconstruction (`site.json`/`site.glb`, optional SKP).
  Raw `raw/packets.bin` is hashed before/after and never modified; failures
  keep the raw capture intact and record a `failed` report.

## Build

```sh
docker build --platform linux/amd64 -t piscan-lio:noetic mac/lio
# or: piscan lio build
```

## Run

```sh
piscan lio reconstruct --data-root ~/Dropbox/PROJECTS/piScan/app \
  --session <session folder or id>
```

## Status

* Converter and orchestration unit tests run without Docker (`mac/tests/test_lio.py`).
* End-to-end synthetic validation (no physical L2): see `docs/status-mac.md`.
  Real L2 packet logs and hardware validation are still pending.
