# Point-LIO: first run against real L2 data

**Date:** 2026-12-09 · **Result:** it works. A 60-second slice of the vendor's
indoor bag becomes a coherent **30.8 × 34.2 × 4.3 m** map (351 376 points) — a
building floor, not a blob.

This is the first time anything in this repo was registered. Everything before
it was raw sensor frames stacked at the origin.

## What ran

| Piece | Version / source |
| --- | --- |
| Backend | [`unitreerobotics/point_lio_unilidar`](https://github.com/unitreerobotics/point_lio_unilidar) (BSD/GPL as upstream) |
| Container | `ros:noetic-ros-base`, `--platform linux/amd64` (QEMU on the M1) |
| Deps | `ros-noetic-pcl-ros`, `ros-noetic-pcl-conversions`, `ros-noetic-tf`, `ros-noetic-eigen-conversions`, `libeigen3-dev`, `libpcl-dev`, `python3-dev` |
| Config | the repo's own `config/unilidar_l2.yaml` — no edits, topics match the bag (`/unilidar/cloud`, `/unilidar/imu`) |
| Input | `L2 Indoor Point Cloud Data.bag`, first 60 s |

Build note: the repo hardcodes `SET(CMAKE_BUILD_TYPE "Debug")`, which overrides
`-DCMAKE_BUILD_TYPE=Release`. Left alone it produces a 66 MB debug binary; with
the line changed to `Release` it is 794 KB and far faster. Worth knowing if this
becomes routine.

## Reproduce

```bash
docker build --platform linux/amd64 -t piscan-lio:noetic /tmp/lio
docker run -d --name lio --platform linux/amd64 \
  -v /tmp/lio:/root/lio -w /root/lio piscan-lio:noetic sleep infinity
docker exec lio bash -lc 'source /opt/ros/noetic/setup.bash && cd /root/lio && \
  catkin_make -DCMAKE_BUILD_TYPE=Release -j4'
docker exec -e SECONDS_TO_PLAY=60 lio bash /root/lio/run.sh   # roscore, node, record, play
```

Outputs: `out/odom.bag` (`/pointlio/odom`, `/pointlio/path`) and
`src/point_lio_unilidar/PCD/scans.pcd` (the registered map).

## The map

```
x  -26.51 .. 4.33   (30.8 m)
y  -14.40 .. 19.77  (34.2 m)
z   -0.76 ..  3.57   (4.3 m)
```

The 4.3 m height is the tell that registration worked: the unregistered stack of
the same data spans ~14 m in every direction (the sensor's range), because every
revolution is drawn where the scanner wasn't. The map is stored as a single-frame
session (`LIO map - indoor (Point-LIO)`) so the viewer can show it; it is a
derived artifact, not a capture.

## Throughput: ~55 % of real time under emulation

394 odometry messages for 60 s of bag, where the bag carries ~720 scans — so
Point-LIO processed roughly half the scans with QEMU in the way. That is fine for
offline work on a laptop but says nothing about the Pi; the Pi number is the one
that decides whether a live map is possible, and it is still unmeasured.

## The finding that matters: 2-D yaw is not enough

Per-frame poses were extracted from `/pointlio/odom` to compose our own sessions
the same way. The translation is sane (a straight ~10 m walk), but the
orientation is unusable as a 2-D yaw:

```
q = (-0.014, -0.710, 0.002, 0.704)   →  ~90° about the Y axis
yaw (from heading of body +X) rate:  median 54 °/s, p90 148 °/s
```

That is a gimbal-lock condition: with the body pitched ~90°, the heading of the
sensor's forward axis in the world plane is undefined, so any yaw extracted from
it is noise. The vendor recording appears to have been made with the unit on its
side; the map is still fine because Point-LIO fuses in 3-D.

Consequence for piScan: **`piscan-frames-v1` stores `(x, y, z, yaw)`, which
cannot represent this.** Either the pose becomes a full quaternion
(`piscan-frames-v2`), or the pipeline uses LIO's registered cloud directly and
treats per-frame poses as optional. For an upright pole mount a yaw is usually
enough, but "usually" is not something to build a site model on.

## Full-length runs: coverage and drift

Both bags run end to end at `-r 0.5`, which is the rate at which LIO keeps up
under QEMU (at `-r 1.0` it fell behind and dropped ~45 % of scans):

| | Indoor | Park |
| --- | --- | --- |
| Data | 234.9 s, 2 807 scans | 333.4 s, 3 985 scans |
| Poses produced | 2 804 | 3 982 |
| Coverage | **99.9 %** | **99.9 %** |
| Processing rate | 5.9 Hz | 6.0 Hz |
| Path length | 91.6 m | 196.2 m |
| Start → end | **0.06 m** | **0.19 m** |
| Vertical drift | −0.01 m | +0.14 m |
| Map | 2 135 323 pts | 3 319 498 pts |
| Map extent | 24 × 15 × 0.4 m (floor) | 74 × 36 × 2.7 m (ring of trees) |

Both recordings return to their start, and LIO closes each loop to within
**6 cm over 92 m (0.07 %)** and **19 cm over 196 m (0.10 %)**. That is the number
that matters for "super accurate": at this drift rate a 200 m walk is still
centimetres, not metres. It is not a survey — no loop closure is being applied,
and a longer or loop-less walk will drift further — but it is a solid base.

Vertical drift is 1–14 cm, which is the gravity-aligned axis behaving itself.

## What this cost

- 3.6 GB image, ~12 min to build under QEMU; the catkin build is another ~20 min
  the first time, seconds afterwards (the workspace is on the host mount).
- One dead end: the odometry topic is `/pointlio/odom`, not `/Odometry`.
- One near-miss: the debug build makes everything look 20× slower than it is.

## Next

1. Run the full 234 s indoor bag and the park bag, and record drift (loop closure
   error where the path returns).
2. Decide the pose representation (`piscan-frames-v2` quaternion vs "use the map
   artifact") — this is a contract change, so it wants a deliberate decision.
3. Only then: benchmark Point-LIO on the Pi for a live map.
