#!/usr/bin/env python3
"""Convert a Unitree ROS1 bag into a piScan session (real L2 test data).

The vendor publishes sample recordings with *already decoded* point clouds, so
this is the quickest way to run real L2 geometry through the recorder, the Mac
import and the UI. It does **not** exercise the UDP packet decoder — a bag has
no datagrams; `piscan-pi decode` covers that.

    https://oss-global-cdn.unitree.com/static/L2%20Indoor%20Point%20Cloud%20Data.bag
    https://oss-global-cdn.unitree.com/static/L2%20Park%20Point%20Cloud%20Data.bag

Requires ``rosbags`` (pure Python, no ROS install)::

    python3 -m venv /tmp/rosbagvenv
    /tmp/rosbagvenv/bin/pip install rosbags

Usage::

    /tmp/rosbagvenv/bin/python mac/scripts/bag-to-session.py \\
        --bag /tmp/L2_indoor.bag --seconds 20 --out /tmp/l2-session

Then import it like any other session::

    piscan import --data-root ~/Dropbox/PROJECTS/piScan/app --session /tmp/l2-session/<folder>

The session is written in the Pi layout (``<out>/scans/<folder>``); the Mac
importer moves it into its project folder.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "pi"))

from piscan_pi.recorder import record_session  # noqa: E402
from piscan_pi.simulator import Frame  # noqa: E402

CLOUD_TOPIC = "/unilidar/cloud"
IMU_TOPIC = "/unilidar/imu"
#: L2 clouds are x, y, z as f32 at these offsets within a 32-byte point.
XYZ = struct.Struct("<3f")
IMU_FRESH_NS = 20_000_000


def decode_cloud(message) -> list[tuple[float, float, float]]:
    step = message.point_step
    data = message.data
    points = []
    for offset in range(0, message.width * step, step):
        x, y, z = XYZ.unpack_from(data, offset)
        if x == 0.0 and y == 0.0 and z == 0.0:
            continue
        points.append((x, y, z))
    return points


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bag", required=True, type=Path)
    parser.add_argument(
        "--seconds", type=float, default=20.0, help="how much of the bag to convert"
    )
    parser.add_argument("--out", required=True, type=Path, help="session parent directory")
    parser.add_argument("--name", default=None, help="session name")
    parser.add_argument(
        "--poses",
        type=Path,
        help="CSV of timestamp_ns,x,y,z,yaw (e.g. from Point-LIO) to attach "
        "to each cloud, so the session previews as a registered map",
    )
    args = parser.parse_args(argv)

    try:
        from rosbags.rosbag1 import Reader
        from rosbags.typesys import Stores, get_typestore
    except ImportError:
        print(
            "ERROR rosbags is required: pip install rosbags (see this file's docstring)",
            file=sys.stderr,
        )
        return 2

    typestore = get_typestore(Stores.ROS1_NOETIC)

    clouds: list[tuple[int, list[tuple[float, float, float]]]] = []
    imus: list[tuple[int, tuple[float, float, float], tuple[float, float, float]]] = []

    with Reader(args.bag) as reader:
        start_ns = None
        for connection, timestamp, raw in reader.messages():
            if start_ns is None:
                start_ns = timestamp
            if timestamp - start_ns > args.seconds * 1e9:
                break
            message = typestore.deserialize_ros1(raw, connection.msgtype)
            if connection.topic == CLOUD_TOPIC:
                clouds.append((timestamp, decode_cloud(message)))
            elif connection.topic == IMU_TOPIC:
                accel = message.linear_acceleration
                gyro = message.angular_velocity
                imus.append((timestamp, (accel.x, accel.y, accel.z), (gyro.x, gyro.y, gyro.z)))

    if not clouds:
        print(f"ERROR no {CLOUD_TOPIC} messages in {args.bag}", file=sys.stderr)
        return 1

    poses = []
    if args.poses is not None:
        for line in args.poses.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.lower().startswith("timestamp"):
                continue
            fields = [field.strip() for field in line.split(",")]
            if len(fields) < 5:
                continue
            try:
                poses.append((int(float(fields[0])), *(float(value) for value in fields[1:5])))
            except ValueError:
                continue
        poses.sort()
    pose_index = 0
    POSE_TOLERANCE_NS = 100_000_000

    def pose_for(timestamp: int):
        nonlocal pose_index
        if not poses:
            return None
        while (
            pose_index + 1 < len(poses)
            and abs(poses[pose_index + 1][0] - timestamp) <= abs(poses[pose_index][0] - timestamp)
        ):
            pose_index += 1
        at, x, y, z, yaw = poses[pose_index]
        if abs(at - timestamp) > POSE_TOLERANCE_NS:
            return None
        return (x, y, z, yaw)

    imu_index = 0

    def imu_for(timestamp: int):
        nonlocal imu_index
        while (
            imu_index + 1 < len(imus)
            and abs(imus[imu_index + 1][0] - timestamp) <= abs(imus[imu_index][0] - timestamp)
        ):
            imu_index += 1
        if not imus:
            return None
        sample_ns, accel, gyro = imus[imu_index]
        if abs(sample_ns - timestamp) > IMU_FRESH_NS:
            return None
        return {"accel": list(accel), "gyro": list(gyro)}

    def frames():
        for timestamp, points in clouds:
            yield Frame(
                timestamp_ns=timestamp,
                points=tuple(points),
                pose=pose_for(timestamp),
                imu=imu_for(timestamp),
            )

    total = sum(len(points) for _, points in clouds)
    name = args.name or f"{args.bag.stem} (Unitree sample)"

    session = record_session(
        args.out,
        frames(),
        name=name,
        source="replay",
        point_frame="sensor",
        frame_metadata={
            "dataset": args.bag.name,
            "dataset_slice_s": args.seconds,
            "decoder": "bag-to-session (PointCloud2, decoded by the vendor)",
        },
        notes=(
            f"# {name}\n\n"
            f"Converted from `{args.bag.name}` (Unitree sample recording,\n"
            f"ROS1 PointCloud2 + IMU), first {args.seconds:g} s.\n\n"
            "This is real L2 geometry, replayed: it exercises the recorder, the\n"
            "Mac import and the viewer, but not the UDP packet decoder.\n"
        ),
    )

    print(f"bag:     {args.bag}")
    print(f"clouds:  {len(clouds)}  points: {total:,}  ({total / len(clouds):.0f}/cloud)")
    print(f"imu:     {len(imus)}")
    if args.poses is not None:
        print(f"poses:   {len(poses)} from {args.poses.name}")
    print(f"session: {session.path}")
    print(f"         {session.frame_count} frames, {session.point_count:,} points, "
          f"{session.raw_bytes / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
