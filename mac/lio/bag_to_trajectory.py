#!/usr/bin/env python3
"""Extract the full 6-DOF Point-LIO trajectory from /pointlio/odom to JSON + CSV."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import rosbag


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 3:
        print("usage: bag_to_trajectory.py ODOM.bag TRAJECTORY.json TRAJECTORY.csv", file=sys.stderr)
        return 2
    bag_path, json_path, csv_path = (Path(item) for item in args)
    poses = []
    if bag_path.is_file():
        with rosbag.Bag(str(bag_path)) as bag:
            for _topic, msg, _time in bag.read_messages(topics=["/pointlio/odom"]):
                pose = msg.pose.pose
                twist = msg.twist.twist
                timestamp_ns = int(
                    msg.header.stamp.secs * 1_000_000_000 + msg.header.stamp.nsecs
                )
                poses.append(
                    {
                        "timestamp_ns": timestamp_ns,
                        "position_m": [pose.position.x, pose.position.y, pose.position.z],
                        "orientation_quat_wxyz": [
                            pose.orientation.w,
                            pose.orientation.x,
                            pose.orientation.y,
                            pose.orientation.z,
                        ],
                        "linear_velocity_mps": [
                            twist.linear.x, twist.linear.y, twist.linear.z,
                        ],
                        "angular_velocity_radps": [
                            twist.angular.x, twist.angular.y, twist.angular.z,
                        ],
                    }
                )
    document = {
        "schema_version": 1,
        "frame_id": "camera_init",
        "position_units": "m",
        "orientation_representation": "quaternion wxyz",
        "timebase": "Point-LIO message header stamp (seconds since epoch)",
        "poses": poses,
    }
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(document, indent=1) + "\n", encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "timestamp_ns", "px", "py", "pz", "qw", "qx", "qy", "qz",
            "vx", "vy", "vz", "wx", "wy", "wz",
        ])
        for pose in poses:
            writer.writerow([
                pose["timestamp_ns"],
                *pose["position_m"],
                *pose["orientation_quat_wxyz"],
                *pose["linear_velocity_mps"],
                *pose["angular_velocity_radps"],
            ])
    return 0 if poses else 1


if __name__ == "__main__":
    raise SystemExit(main())
