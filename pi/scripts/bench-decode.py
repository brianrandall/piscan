#!/usr/bin/env python3
"""Measure whether the Python L2 path keeps up with a real sensor.

Two questions, two modes:

``decode``  how fast is one point packet turned into points? This is the hot
            loop that runs 200+ times a second on a live capture.

``capture`` does a full live capture (UDP receive -> packet log -> decode ->
            frames.bin) keep up when packets arrive at a real L2 rate?

Real numbers from the Unitree L2 sample bag (`L2 Indoor Point Cloud Data.bag`,
234.9 s, 2 807 cloud messages): ~5 295 points per cloud, 11.95 clouds/s, i.e.
**~63 000 points/s**, with IMU at ~496 Hz. A 300-point packet therefore arrives
about **211 times a second**, alongside ~496 IMU packets.

CPU is measured in-process with ``os.times()``/``resource``, so no sampling
error: ``cpu_per_s`` is cores used (1.0 = one core saturated).

Usage::

    python3 pi/scripts/bench-decode.py decode --packets 2000
    python3 pi/scripts/bench-decode.py capture --seconds 20 --rate 211
    python3 pi/scripts/bench-decode.py capture --seconds 20 --rate 211 --json
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from piscan_pi.capture import CaptureManager  # noqa: E402
from piscan_pi.l2_protocol import (  # noqa: E402
    LAYOUTS,
    PACKET_IMU,
    PACKET_POINT,
    decode_point_packet,
    parse_packet,
)

#: The 300-point layout the SDK header declares. Offsets come from the decoder
#: itself, so this benchmark cannot drift away from what it is measuring.
LAYOUT = LAYOUTS[1020]


def build_point_packet(*, seq: int = 1, points: int = 300, seed: int = 7) -> bytes:
    """A plausible 300-point packet: real ranges, real calibration shape."""

    import random

    rng = random.Random(seed)
    payload = bytearray(LAYOUT.payload_size)
    struct.pack_into("<II", payload, 0, seq, LAYOUT.payload_size)
    struct.pack_into("<II", payload, LAYOUT.stamp_sec, 1_729_754_124, seq * 1_000_000)

    struct.pack_into(
        "<8f",
        payload,
        LAYOUT.calib,
        0.0,  # a_axis_dist
        0.0,  # b_axis_dist
        0.0,  # theta bias
        0.0,  # alpha bias
        0.0,  # beta
        0.0,  # xi
        0.0,  # range bias
        0.001,  # mm -> m
    )
    struct.pack_into("<f", payload, LAYOUT.start_angle, 0.0)
    struct.pack_into("<f", payload, LAYOUT.angle_step, 0.003)
    struct.pack_into("<f", payload, LAYOUT.scan_period, 0.0837)
    struct.pack_into("<f", payload, LAYOUT.range_min, 0.05)
    struct.pack_into("<f", payload, LAYOUT.range_max, 100.0)
    struct.pack_into("<f", payload, LAYOUT.angle_min, -3.1416)
    struct.pack_into("<f", payload, LAYOUT.angle_increment, 0.0035)
    struct.pack_into("<f", payload, LAYOUT.time_increment, 0.000015)
    struct.pack_into("<I", payload, LAYOUT.point_num, points)

    # Indoor scene: mostly 1-8 m, a few far returns, some invalid.
    ranges = [
        0 if rng.random() < 0.02 else int(max(0.2, rng.gauss(4000, 2500)))
        for _ in range(300)
    ]
    struct.pack_into("<300H", payload, LAYOUT.ranges, *ranges)
    for index in range(300):
        payload[LAYOUT.intensities + index] = rng.randrange(256)

    size = 12 + LAYOUT.payload_size + 12
    header = b"\x55\xaa\x05\x0a" + struct.pack("<II", PACKET_POINT, size)
    crc = zlib.crc32(header + bytes(payload)) & 0xFFFFFFFF
    return header + bytes(payload) + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


def build_imu_packet(*, seq: int = 1) -> bytes:
    payload = bytearray(132)
    struct.pack_into("<III", payload, 0, seq, 132, 0)
    struct.pack_into("<II", payload, 8, 1_729_754_124, seq * 1_000_000)
    struct.pack_into("<10f", payload, 16, 0.0, 0.0, 0.0, 1.0, 0.01, -0.02, 0.03, 0.1, 0.2, 9.81)
    size = 12 + 132 + 12
    header = b"\x55\xaa\x05\x0a" + struct.pack("<II", PACKET_IMU, size)
    crc = zlib.crc32(header + bytes(payload)) & 0xFFFFFFFF
    return header + bytes(payload) + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


def cpu_seconds() -> float:
    times = os.times()
    return times.user + times.system


def cmd_decode(args: argparse.Namespace) -> int:
    datagram = build_point_packet(points=args.points)
    packet = parse_packet(datagram)
    assert packet.crc_ok

    # Warm up (imports, first-call costs) before timing.
    for _ in range(50):
        decode_point_packet(packet)

    decoded = decode_point_packet(packet)
    cpu_before = cpu_seconds()
    wall_before = time.perf_counter()

    points = 0
    for _ in range(args.packets):
        points += len(decode_point_packet(packet).points)

    wall = time.perf_counter() - wall_before
    cpu = cpu_seconds() - cpu_before

    payload = {
        "mode": "decode",
        "packets": args.packets,
        "points_decoded": points,
        "wall_s": round(wall, 3),
        "cpu_s": round(cpu, 3),
        "packets_per_s": round(args.packets / wall, 1),
        "points_per_s": round(points / wall),
        "us_per_packet": round(wall / args.packets * 1e6, 1),
        "kept_per_packet": len(decoded.points),
        "point_num": decoded.point_num,
    }
    _print(payload, args.json)
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    import tempfile

    root = Path(args.data_root or tempfile.mkdtemp(prefix="piscan-bench-"))
    root.mkdir(parents=True, exist_ok=True)

    manager = CaptureManager(root)
    status = manager.start(
        name="L2 benchmark",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 30},
    )
    port = status.source_details["sensor_udp"]["port"]

    point_datagram = build_point_packet()
    imu_datagram = build_imu_packet()

    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    out.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)

    stop = threading.Event()

    def sender() -> None:
        # Real L2 shape: 211 point packets/s and 496 IMU packets/s.
        point_interval = 1.0 / args.rate
        imu_interval = 1.0 / args.imu_rate
        next_point = next_imu = time.perf_counter()
        seq = 1
        while not stop.is_set():
            now = time.perf_counter()
            if now >= next_point:
                out.sendto(
                    build_point_packet(seq=seq) if args.vary else point_datagram,
                    ("127.0.0.1", port),
                )
                seq += 1
                next_point += point_interval
            if now >= next_imu:
                out.sendto(imu_datagram, ("127.0.0.1", port))
                next_imu += imu_interval
            time.sleep(0.0005)

    thread = threading.Thread(target=sender, daemon=True)
    cpu_before = cpu_seconds()
    wall_before = time.perf_counter()
    thread.start()
    time.sleep(args.seconds)
    stop.set()
    thread.join(timeout=5)
    out.close()

    wall = time.perf_counter() - wall_before
    cpu = cpu_seconds() - cpu_before
    final = manager.stop()

    expected_frames = args.rate * args.seconds
    payload = {
        "mode": "capture",
        "seconds": round(wall, 2),
        "target_point_packets_per_s": args.rate,
        "target_imu_per_s": args.imu_rate,
        "frames": final.frames,
        "expected_frames": round(expected_frames),
        "points": final.points,
        "points_per_s": round(final.points / wall),
        "kept_up": final.frames >= expected_frames * 0.97,
        "cpu_s": round(cpu, 3),
        "cpu_per_s": round(cpu / wall, 3),
        "state": final.state,
        "error": final.error,
        "data_root": str(root),
        "promoted": final.promoted,
    }
    _print(payload, args.json)

    if args.keep and final.promoted:
        print(f"kept session: {final.promoted}", file=sys.stderr)
    elif final.promoted:
        import shutil

        shutil.rmtree(Path(final.promoted).parent.parent, ignore_errors=True)
    return 0


def _print(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
        return
    for key, value in payload.items():
        print(f"{key:32s} {value}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)

    decode = sub.add_parser("decode", help="time the packet -> points hot loop")
    decode.add_argument("--packets", type=int, default=2000)
    decode.add_argument("--points", type=int, default=300)
    decode.add_argument("--json", action="store_true")
    decode.set_defaults(func=cmd_decode)

    capture = sub.add_parser("capture", help="end-to-end live capture at L2 rates")
    capture.add_argument("--seconds", type=float, default=20.0)
    capture.add_argument("--rate", type=float, default=211.0, help="point packets/s")
    capture.add_argument("--imu-rate", type=float, default=496.0, help="IMU packets/s")
    capture.add_argument("--vary", action="store_true", help="rebuild each packet")
    capture.add_argument("--data-root", type=Path)
    capture.add_argument("--keep", action="store_true", help="keep the benchmark session")
    capture.add_argument("--json", action="store_true")
    capture.set_defaults(func=cmd_capture)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
