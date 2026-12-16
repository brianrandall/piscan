#!/usr/bin/env python3
"""Create a synthetic L2 packet-log project session for pipeline verification.

This is a *synthetic* test fixture only (a box room scanned while the sensor
moves 2 m in x); it is not sensor data. It lets the Mac container pipeline be
exercised without a physical Unitree L2: packets are real ``piscan-packets-v1``
datagrams (CRC-valid) with native timestamps, 18 packets per 10 Hz scan and
100 Hz IMU samples. The geometry is ray-cast against a 10 m x 10 m room.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (Path("/opt/piscan/pi"), HERE.parents[2] / "pi"):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from piscan_pi.l2_protocol import (  # noqa: E402
    LAYOUTS,
    MAGIC,
    PACKET_IMU,
    PACKET_POINT,
    PacketLogWriter,
)

LAYOUT = LAYOUTS[1020]
BOX = ((-5.0, 5.0), (-5.0, 5.0), (-1.0, 2.5))
T0_SEC = 1_700_000_000
SCAN_HZ = 10
SCANS = 45
IMU_HZ = 100
SENSOR_START_X = -1.0
SENSOR_END_X = 1.0


def _range_for(theta: float, alpha: float, sx: float) -> float:
    d = (
        -math.sin(theta) * math.cos(alpha),
        math.cos(theta) * math.cos(alpha),
        math.sin(alpha),
    )
    s = (sx, 0.0, 1.0)
    hits: list[float] = []
    for axis, (low, high) in enumerate(BOX):
        if abs(d[axis]) < 1e-9:
            continue
        for bound in (low, high):
            t = (bound - s[axis]) / d[axis]
            if t <= 0.05:
                continue
            p = [s[k] + t * d[k] for k in range(3)]
            if all(BOX[k][0] - 1e-6 <= p[k] <= BOX[k][1] + 1e-6 for k in range(3) if k != axis):
                hits.append(t)
    return min(hits) if hits else 0.0


def _sensor_x(t: float) -> float:
    if t < 1.0:
        return SENSOR_START_X
    if t < 3.0:
        return SENSOR_START_X + (t - 1.0)
    return SENSOR_END_X


def _point_packet(seq: int, sec: int, nsec: int, alpha: float, theta0: float, sx: float) -> bytes:
    payload = bytearray(1020)
    struct.pack_into("<III", payload, 0, seq, 1020, 0)
    struct.pack_into("<II", payload, LAYOUT.stamp_sec, sec, nsec)
    struct.pack_into("<8f", payload, LAYOUT.calib, 0.05, 0.02, 0.0, 0.0, 0.0, 0.0, 0.0, 0.001)
    n = 300
    step = (2.0 * math.pi / 18) / n
    struct.pack_into("<f", payload, LAYOUT.start_angle, theta0)
    struct.pack_into("<f", payload, LAYOUT.angle_step, step)
    struct.pack_into("<f", payload, LAYOUT.scan_period, 0.1)
    struct.pack_into("<f", payload, LAYOUT.range_min, 0.1)
    struct.pack_into("<f", payload, LAYOUT.range_max, 51.0)
    struct.pack_into("<f", payload, LAYOUT.angle_min, alpha)
    struct.pack_into("<f", payload, LAYOUT.angle_increment, 0.0)
    struct.pack_into("<f", payload, LAYOUT.time_increment, (0.1 / 18) / n)
    struct.pack_into("<I", payload, LAYOUT.point_num, n)
    ranges = []
    for i in range(n):
        theta = theta0 + i * step
        r = _range_for(theta, alpha, sx)
        raw = 0 if r <= 0.05 else int(round(r / 0.001))
        ranges.append(max(0, min(50_000, raw)))
    struct.pack_into("<300H", payload, LAYOUT.ranges, *ranges)
    payload[LAYOUT.intensities : LAYOUT.intensities + 300] = bytes([100] * 300)
    header = MAGIC + struct.pack("<II", PACKET_POINT, 1020 + 24)
    crc = zlib.crc32(bytes(payload)) & 0xFFFFFFFF
    return header + bytes(payload) + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


def _imu_packet(seq: int, sec: int, nsec: int) -> bytes:
    payload = bytearray(56)
    struct.pack_into("<III", payload, 0, seq, 56, 0)
    struct.pack_into("<II", payload, 8, sec, nsec)
    struct.pack_into("<10f", payload, 16, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 9.81)
    header = MAGIC + struct.pack("<II", PACKET_IMU, 56 + 24)
    crc = zlib.crc32(bytes(payload)) & 0xFFFFFFFF
    return header + bytes(payload) + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


class _Side:
    def __init__(self, path: Path) -> None:
        self.handle = path.open("wb")

    def write(self, data: bytes) -> None:
        self.handle.write(data)

    def close(self) -> None:
        self.handle.close()


def build_session(data_root: Path, folder: Path, project_folder: str = "synth_room--11223344") -> Path:
    project = data_root / "projects" / project_folder
    session = project / "scans" / folder
    (session / "raw").mkdir(parents=True, exist_ok=True)
    packets_path = session / "raw" / "packets.bin"
    side = _Side(packets_path)
    writer = PacketLogWriter(side)
    # Real L2 firmware has independent 10-bit (wrap at 1024) sequence counters
    # for point and IMU frames.
    point_seq = 1
    imu_seq = 1
    imu_index = 0
    for scan in range(SCANS):
        t_scan = scan / SCAN_HZ
        while imu_index / IMU_HZ <= t_scan + 1e-9:
            ns = int(round((imu_index / IMU_HZ) * 1e9))
            sec = T0_SEC + ns // 1_000_000_000
            nsec = ns % 1_000_000_000
            writer.add(_imu_packet(imu_seq, sec, nsec), 1_700_000_000_000_000_000 + ns)
            imu_seq = (imu_seq + 1) % 1024
            imu_index += 1
        sx = _sensor_x(t_scan)
        for ring in range(18):
            alpha = math.radians(-25 + ring * 50 / 17)
            theta0 = ring * (2.0 * math.pi / 18)
            ns = int(round((t_scan + ring * (0.1 / 18)) * 1e9))
            sec = T0_SEC + ns // 1_000_000_000
            nsec = ns % 1_000_000_000
            writer.add(
                _point_packet(point_seq, sec, nsec, alpha, theta0, sx),
                1_700_000_000_000_000_000 + ns,
            )
            point_seq = (point_seq + 1) % 1024
    for _ in range(20):
        ns = int(round((imu_index / IMU_HZ) * 1e9))
        sec = T0_SEC + ns // 1_000_000_000
        nsec = ns % 1_000_000_000
        writer.add(_imu_packet(imu_seq, sec, nsec), 1_700_000_000_000_000_000 + ns)
        imu_seq = (imu_seq + 1) % 1024
        imu_index += 1
    side.close()

    sha = hashlib.sha256(packets_path.read_bytes()).hexdigest()
    project_doc = {
        "schema_version": 1,
        "site_id": "11223344-2222-4222-8222-222222222222",
        "site_name": "Synthetic Room",
        "anchor_session_id": "a1b2c3d4-1111-4111-8111-111111111111",
        "created_utc": "2026-12-16T00:00:00Z",
        "revision": 1,
        "scan_type": "exterior",
        "sessions": [],
    }
    (project / "project.json").write_text(json.dumps(project_doc, indent=2), encoding="utf-8")
    metadata = {
        "schema_version": 1,
        "session_id": "a1b2c3d4-1111-4111-8111-111111111111",
        "site_id": project_doc["site_id"],
        "name": "Synthetic Room raw",
        "created_utc": "2026-12-16T00:00:00Z",
        "started_utc": "2026-12-16T00:00:00Z",
        "ended_utc": "2026-12-16T00:00:05Z",
        "linked_session_ids": [],
        "source": "live",
        "device": {"model": "unitree-l2"},
        "firmware": "synthetic-test",
        "driver_version": "test",
        "calibration": {"note": "synthetic fixture"},
        "frames": {
            "map": "map",
            "sensor": "lidar",
            "imu": "imu",
            "raw": "raw/packets.bin",
            "layout": "piscan-packets-v1",
            "frame_count": SCANS,
        },
        "units": "m",
        "timebase": {
            "sensor_clock": "lidar_epoch_ns",
            "host_clock": "utc",
            "sensor_start_ns": 1_700_000_000_000_000_000,
            "sensor_end_ns": 1_700_000_004_600_000_000,
        },
        "point_count": 243_000,
        "imu_count": 461,
        "packet_gaps": 0,
        "status": "complete",
        "raw_format": "piscan-packets-v1",
        "raw_files": [
            {
                "path": "raw/packets.bin",
                "sha256": sha,
                "bytes": packets_path.stat().st_size,
                "content_type": "application/octet-stream",
            }
        ],
    }
    (session / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--folder", default="synth_room--a1b2c3d4")
    args = parser.parse_args(argv)
    session = build_session(args.data_root, args.folder)
    print(session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
