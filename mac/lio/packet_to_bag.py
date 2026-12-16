#!/usr/bin/env python3
"""Convert a native piScan L2 packet log to a Point-LIO ROS1 bag.

The packet log (``pican-packets-v1``) is the authoritative source: every
datagram is CRC-checked and decoded with the same ``piscan_pi.l2_protocol``
decoder as the Pi. No preview frames or reconstructed motion are used.

Outputs:
* ROS bag with ``/unilidar/cloud`` (sensor_msgs/PointCloud2: x y z intensity
  ring time) and ``/unilidar/imu`` (sensor_msgs/Imu: full-rate samples).
* JSON conversion report: counts, CRC/malformed/sequence gaps, timestamp
  range, scan grouping, calibration terms and missing-data flags.

Point clouds are grouped into scans of ``--scan-packets`` (default 18) valid
point packets, matching the vendor SDK's ``cloud_scan_num``; the cloud header
stamp is the first packet's native sensor timestamp and each point's ``time``
is seconds relative to that stamp using packet timestamps + the packet's
per-point ``time_increment``. Timestamps are never invented: a log without
usable sensor timestamps fails loudly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
for candidate in (Path("/opt/piscan/pi"), HERE.parents[2] / "pi"):
    if candidate.is_dir() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from piscan_pi.l2_protocol import (  # noqa: E402
    PACKET_IMU,
    PACKET_POINT,
    ProtocolError,
    decode_imu_packet,
    decode_point_packet,
    parse_packets,
    read_packet_log,
)

# PointCloud2 field layout for PCL's unilidar_ros::Point
# (x y z intensity ring time). Ring is uint16 with 2 bytes padding before time.
POINT_STEP = 24
_POINT = struct.Struct("<4fH2xf")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _float(value: float) -> float | None:
    number = float(value)
    return number if math.isfinite(number) else None


def _build_robot_messages():
    import rospy
    from sensor_msgs.msg import Imu, PointCloud2, PointField
    from geometry_msgs.msg import Quaternion, Vector3
    from std_msgs.msg import Header

    fields = [
        PointField("x", 0, PointField.FLOAT32, 1),
        PointField("y", 4, PointField.FLOAT32, 1),
        PointField("z", 8, PointField.FLOAT32, 1),
        PointField("intensity", 12, PointField.FLOAT32, 1),
        PointField("ring", 16, PointField.UINT16, 1),
        PointField("time", 20, PointField.FLOAT32, 1),
    ]

    def stamp(stamp_ns: int):
        stamp_ns = int(stamp_ns)
        return rospy.Time(stamp_ns // 1_000_000_000, stamp_ns % 1_000_000_000)

    def cloud_message(scan_packets, *, scan_start_ns: int, ring_base: int = 1):
        data = bytearray()
        for ring, cloud in enumerate(scan_packets, start=ring_base):
            packet_dt = (cloud.timestamp_ns - scan_start_ns) / 1e9
            for point, intensity, rel_time in zip(cloud.points, cloud.intensities, cloud.times):
                data += _POINT.pack(
                    float(point[0]), float(point[1]), float(point[2]),
                    float(intensity), int(ring & 0xFFFF), float(packet_dt + rel_time),
                )
        msg = PointCloud2()
        msg.header = Header(frame_id="unilidar_lidar", stamp=stamp(scan_start_ns))
        msg.height = 1
        msg.width = len(data) // POINT_STEP
        msg.fields = fields
        msg.is_bigendian = False
        msg.point_step = POINT_STEP
        msg.row_step = POINT_STEP * msg.width
        msg.is_dense = True
        msg.data = bytes(data)
        return msg

    def imu_message(sample):
        msg = Imu()
        msg.header = Header(frame_id="unilidar_imu", stamp=stamp(sample.timestamp_ns))
        qw, qx, qy, qz = sample.quaternion
        msg.orientation = Quaternion(x=float(qx), y=float(qy), z=float(qz), w=float(qw))
        gx, gy, gz = sample.angular_velocity
        msg.angular_velocity = Vector3(x=float(gx), y=float(gy), z=float(gz))
        ax, ay, az = sample.linear_acceleration
        msg.linear_acceleration = Vector3(x=float(ax), y=float(ay), z=float(az))
        return msg

    return stamp, cloud_message, imu_message


def convert(packets: Path, output: Path, report_path: Path, *, scan_packets: int, range_limit: float) -> dict:
    import rosbag

    stamp, cloud_message, imu_message = _build_robot_messages()
    report: dict = {
        "schema_version": 1,
        "source_packet_log": packets.name,
        "source_bytes": packets.stat().st_size,
        "source_sha256": _sha256(packets),
        "packets": {
            "datagrams": 0, "total": 0, "point": 0, "imu": 0, "other": 0,
            "malformed": 0, "crc_errors": 0,
            "sequence_gaps": 0, "point_gaps": 0, "imu_gaps": 0,
            "first_seq": None, "last_seq": None,
            "truncated_log": False,
        },
        "scans": {
            "requested_packets_per_scan": int(scan_packets),
            "count": 0, "points": 0, "partial_scans": 0, "empty_scans": 0,
            "first_stamp_ns": None, "last_stamp_ns": None,
            "scan_period_s": None,
            "per_point_timing": False, "time_increment_zero_packets": 0,
        },
        "imu": {
            "count": 0, "first_stamp_ns": None, "last_stamp_ns": None,
            "rate_hz": None,
        },
        "timestamps": {
            "first_ns": None, "last_ns": None, "duration_s": None,
            "zero_timestamp_packets": 0, "non_monotonic_events": 0,
            "policy": "native packet hardware timestamps (sec/nsec); per-point seconds = packet offset + index * time_increment",
        },
        "calibration": {
            "consistent": True, "values": None, "variants": [],
        },
        "missing": [],
        "warnings": [],
        "ok": False,
        "error": None,
    }

    packet_stats = report["packets"]
    scan_stats = report["scans"]
    imu_stats = report["imu"]
    ts_stats = report["timestamps"]
    calib_stats = report["calibration"]
    variants: list[dict] = []
    calib_seen: dict[str, dict] = {}

    valid_point_packets = 0
    valid_imu_packets = 0
    seq_state: dict[str, int | None] = {"point": None, "imu": None}

    def note_seq(kind: str, seq: int) -> None:
        last = seq_state[kind]
        if last is None:
            seq_state[kind] = seq
            if packet_stats["first_seq"] is None:
                packet_stats["first_seq"] = seq
            if kind == "point":
                packet_stats["last_seq"] = seq
            return
        if seq == last:
            return
        if seq > last:
            delta = seq - last
        elif last < 1024 and seq < 1024:
            delta = (seq - last) % 1024
        else:
            seq_state[kind] = seq
            return
        if delta > 512 and last < 1024 and seq < 1024:
            seq_state[kind] = seq
            return
        if delta > 1:
            missing = delta - 1
            packet_stats["sequence_gaps"] += missing
            if kind == "point":
                packet_stats["point_gaps"] += missing
            elif kind == "imu":
                packet_stats["imu_gaps"] += missing
        seq_state[kind] = seq
        if kind == "point":
            packet_stats["last_seq"] = seq
    first_any_ns: int | None = None
    last_any_ns: int | None = None
    non_monotonic_events = 0
    last_emitted_ns: int | None = None
    pending_imu: list[tuple[int, object]] = []
    current: list = []
    current_start_ns: int | None = None
    max_scan_span_s = 0.5

    out_parent = output.parent
    out_parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)

    def note_missing(message: str) -> None:
        report["missing"].append(message)

    def note_warning(message: str) -> None:
        report["warnings"].append(message)

    with rosbag.Bag(str(output), "w") as bag:

        def write_cloud(scan_list):
            nonlocal scan_stats, last_emitted_ns, non_monotonic_events
            if not scan_list:
                return
            scan_start = int(scan_list[0].timestamp_ns)
            msg = cloud_message(scan_list, scan_start_ns=scan_start)
            if msg.width == 0:
                scan_stats["empty_scans"] += 1
                return
            if last_emitted_ns is not None and scan_start < last_emitted_ns:
                non_monotonic_events += 1
            bag.write("/unilidar/cloud", msg, t=stamp(scan_start))
            if last_emitted_ns is None or scan_start > last_emitted_ns:
                last_emitted_ns = scan_start
            scan_stats["count"] += 1
            scan_stats["points"] += msg.width
            if len(scan_list) < scan_packets:
                scan_stats["partial_scans"] += 1
            if scan_stats["first_stamp_ns"] is None:
                scan_stats["first_stamp_ns"] = scan_start
            scan_stats["last_stamp_ns"] = int(scan_list[-1].timestamp_ns)

        def flush_scan():
            nonlocal current, current_start_ns
            if not current:
                return
            cloud_scan = current
            scan_start = current_start_ns
            current = []
            current_start_ns = None
            events = [(scan_start, 1, "cloud", cloud_scan)]
            for stamp_ns, msg in pending_imu:
                events.append((stamp_ns, 0, "imu", msg))
            pending_imu.clear()
            events.sort(key=lambda item: (item[0], item[1]))
            for stamp_ns, _order, kind, payload in events:
                if kind == "cloud":
                    write_cloud(payload)
                else:
                    write_imu(stamp_ns, payload)

        def write_imu(stamp_ns: int, msg):
            nonlocal last_emitted_ns, non_monotonic_events
            if last_emitted_ns is not None and stamp_ns < last_emitted_ns:
                non_monotonic_events += 1
            bag.write("/unilidar/imu", msg, t=stamp(stamp_ns))
            if last_emitted_ns is None or stamp_ns > last_emitted_ns:
                last_emitted_ns = stamp_ns
            imu_stats["count"] += 1
            if imu_stats["first_stamp_ns"] is None:
                imu_stats["first_stamp_ns"] = stamp_ns
            imu_stats["last_stamp_ns"] = stamp_ns

        try:
            entries = read_packet_log(packets, tolerant=True)

            def iter_packets():
                for received_ns, datagram in entries:
                    packet_stats["datagrams"] += 1
                    packet_stats["bytes"] = packet_stats.get("bytes", 0) + len(datagram)
                    try:
                        frames = parse_packets(datagram)
                    except ProtocolError:
                        packet_stats["malformed"] += 1
                        continue
                    for packet in frames:
                        packet_stats["total"] += 1
                        yield received_ns, packet

            for received_ns, packet in iter_packets():
                if not packet.crc_ok:
                    packet_stats["crc_errors"] += 1
                    continue

                if packet.packet_type == PACKET_IMU:
                    try:
                        sample = decode_imu_packet(packet)
                    except ProtocolError:
                        packet_stats["malformed"] += 1
                        continue
                    packet_stats["imu"] += 1
                    valid_imu_packets += 1
                    seq = sample.seq
                    if sample.timestamp_ns <= 0:
                        ts_stats["zero_timestamp_packets"] += 1
                        note_missing("IMU packet with missing/zero native timestamp")
                    note_seq("imu", seq)
                    if sample.timestamp_ns > 0:
                        if first_any_ns is None:
                            first_any_ns = sample.timestamp_ns
                        last_any_ns = sample.timestamp_ns
                    pending_imu.append((int(sample.timestamp_ns), imu_message(sample)))
                    if not current:
                        pending_imu.sort(key=lambda item: item[0])
                        for stamp_ns, msg in pending_imu:
                            write_imu(stamp_ns, msg)
                        pending_imu.clear()
                    continue

                if packet.packet_type != PACKET_POINT:
                    packet_stats["other"] += 1
                    continue

                try:
                    cloud = decode_point_packet(packet, range_limit=range_limit)
                except ProtocolError:
                    packet_stats["malformed"] += 1
                    continue
                packet_stats["point"] += 1
                valid_point_packets += 1
                seq = cloud.seq
                note_seq("point", seq)
                if cloud.timestamp_ns <= 0:
                    ts_stats["zero_timestamp_packets"] += 1
                    note_missing("point packet with missing/zero native timestamp")
                else:
                    if first_any_ns is None:
                        first_any_ns = cloud.timestamp_ns
                    last_any_ns = cloud.timestamp_ns
                if cloud.time_increment <= 0:
                    scan_stats["time_increment_zero_packets"] += 1
                else:
                    scan_stats["per_point_timing"] = True
                if cloud.scan_period and cloud.scan_period > 0:
                    scan_stats["scan_period_s"] = _float(cloud.scan_period)
                    max_scan_span_s = max(0.25, float(cloud.scan_period) * 2.5)
                # calibration consistency across packets
                signature = json.dumps(cloud.calibration, sort_keys=True, default=str)
                if signature not in calib_seen:
                    calib_seen[signature] = cloud.calibration
                    variants.append(cloud.calibration)
                    if calib_stats["values"] is None:
                        calib_stats["values"] = cloud.calibration
                    elif len(variants) > 1:
                        calib_stats["consistent"] = False

                packet_ts = int(cloud.timestamp_ns)
                if cloud.timestamp_ns <= 0:
                    continue  # cannot place this packet in time; reported above
                if current and (
                    len(current) >= scan_packets
                    or (packet_ts - current_start_ns) / 1e9 > max_scan_span_s
                ):
                    flush_scan()
                if not current:
                    current_start_ns = packet_ts
                current.append(cloud)
                if len(current) >= scan_packets:
                    flush_scan()

            flush_scan()
        except Exception as exc:  # noqa: BLE001 - write report with error
            report["error"] = f"{type(exc).__name__}: {exc}"

    if valid_point_packets == 0:
        note_missing("no valid L2 point packets decoded")
    if valid_imu_packets == 0:
        note_missing("no valid L2 IMU packets decoded (Point-LIO requires IMU)")
    if ts_stats["first_ns"] is None:
        # derive from report event stamps only if they were actually observed
        firsts = [v for v in (scan_stats["first_stamp_ns"], imu_stats["first_stamp_ns"]) if v]
        lasts = [v for v in (scan_stats["last_stamp_ns"], imu_stats["last_stamp_ns"]) if v]
        if firsts and lasts:
            ts_stats["first_ns"] = min(firsts)
            ts_stats["last_ns"] = max(lasts)
        elif first_any_ns is not None:
            ts_stats["first_ns"] = first_any_ns
            ts_stats["last_ns"] = last_any_ns
    if first_any_ns is not None and last_any_ns is not None:
        ts_stats["first_ns"] = min(first_any_ns, last_any_ns)
        ts_stats["last_ns"] = max(first_any_ns, last_any_ns)
        ts_stats["duration_s"] = round((last_any_ns - first_any_ns) / 1e9, 4)
    ts_stats["non_monotonic_events"] = non_monotonic_events

    if imu_stats["count"] >= 2:
        span = (imu_stats["last_stamp_ns"] - imu_stats["first_stamp_ns"]) / 1e9
        if span > 0:
            imu_stats["rate_hz"] = round((imu_stats["count"] - 1) / span, 2)
    if len(variants) > 1:
        calib_stats["variants"] = variants[:5]
        note_warning(f"point packet calibration varied across {len(variants)} values")
    if scan_stats["per_point_timing"] is False and valid_point_packets:
        note_missing("point packets carry no positive time_increment; per-point timing is unavailable")
    if scan_stats["partial_scans"]:
        note_warning(f"{scan_stats['partial_scans']} scan(s) had fewer than {scan_packets} point packets")
    if packet_stats["crc_errors"]:
        note_warning(f"{packet_stats['crc_errors']} packet(s) failed CRC")
    if packet_stats["malformed"]:
        note_warning(f"{packet_stats['malformed']} malformed packet(s)")
    if packet_stats["sequence_gaps"]:
        note_warning(f"{packet_stats['sequence_gaps']} sequence gap(s)")
    if non_monotonic_events:
        note_warning(f"{non_monotonic_events} non-monotonic event timestamp(s)")

    report["ok"] = bool(
        not report.get("error")
        and valid_point_packets > 0
        and valid_imu_packets > 0
        and scan_stats["points"] > 0
        and ts_stats["zero_timestamp_packets"] == 0
    )
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packets", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--scan-packets", type=int, default=18)
    parser.add_argument("--range-limit", type=float, default=100.0)
    args = parser.parse_args(argv)
    if not args.packets.is_file():
        print(f"ERROR packet log not found: {args.packets}", file=sys.stderr)
        return 2
    if args.scan_packets < 1:
        print("ERROR --scan-packets must be >= 1", file=sys.stderr)
        return 2
    try:
        report = convert(
            args.packets, args.output, args.report,
            scan_packets=args.scan_packets, range_limit=args.range_limit,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR conversion failed: {exc}", file=sys.stderr)
        return 1
    if not report.get("ok"):
        print("ERROR conversion incomplete:", file=sys.stderr)
        for message in report.get("missing", []):
            print(f"  missing: {message}", file=sys.stderr)
        if report.get("error"):
            print(f"  {report['error']}", file=sys.stderr)
        return 1
    print(
        f"converted {report['scans']['count']} scans / {report['scans']['points']} points / "
        f"{report['imu']['count']} IMU samples -> {args.output}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
