from __future__ import annotations

import socket
import struct
import time
import zlib
from pathlib import Path

import pytest

from piscan_pi import capture
from piscan_pi.capture import CaptureManager
from piscan_pi.l2_protocol import (
    LAYOUTS,
    LOG_HEADER,
    PACKET_IMU,
    PACKET_POINT,
    PacketLogWriter,
    ProtocolError,
    PACKET_ACK,
    build_user_command,
    build_work_mode,
    decode_imu_packet,
    decode_point_packet,
    parse_packet,
    parse_packets,
    read_packet_log,
)
from piscan_pi.recorder import iter_raw_frames
from piscan_pi.verify import verify_session

# --------------------------------------------------------------------------- #
# packet builders, written against the published struct offsets
# --------------------------------------------------------------------------- #


def build_point_packet(
    *,
    payload_size: int = 1020,
    seq: int = 1,
    sec: int = 1700000000,
    nsec: int = 500000000,
    ranges: tuple[int, ...] = (1000, 2000, 0, 50000, 60000),
    point_num: int | None = None,
    a_axis: float = 0.05,
    b_axis: float = 0.02,
    range_scale: float = 0.001,
    range_bias: float = 0.0,
    range_max: float = 51.0,
    angle_increment: float = 0.0,
    corrupt_crc: bool = False,
) -> bytes:
    layout = LAYOUTS[payload_size]
    payload = bytearray(payload_size)

    struct.pack_into("<III", payload, 0, seq, payload_size, 0)  # seq, payload_size, pad
    struct.pack_into("<II", payload, layout.stamp_sec, sec, nsec)

    struct.pack_into(
        "<8f",
        payload,
        layout.calib,
        a_axis,
        b_axis,
        0.0,  # theta bias
        0.0,  # alpha bias
        0.0,  # beta
        0.0,  # xi
        range_bias,
        range_scale,
    )
    struct.pack_into("<f", payload, layout.start_angle, 0.0)  # horizontal start
    struct.pack_into("<f", payload, layout.angle_step, 0.0)  # horizontal step
    struct.pack_into("<f", payload, layout.scan_period, 0.1)
    struct.pack_into("<f", payload, layout.range_min, 0.1)
    struct.pack_into("<f", payload, layout.range_max, range_max)
    struct.pack_into("<f", payload, layout.angle_min, 0.0)
    struct.pack_into("<f", payload, layout.angle_increment, angle_increment)
    struct.pack_into("<f", payload, layout.time_increment, 0.0001)
    count = len(ranges) if point_num is None else point_num
    struct.pack_into("<I", payload, layout.point_num, count)

    padded = list(ranges) + [0] * (300 - len(ranges))
    struct.pack_into("<300H", payload, layout.ranges, *padded)
    payload[layout.intensities : layout.intensities + len(ranges)] = bytes(
        (index * 10) % 256 for index in range(len(ranges))
    )

    size = 12 + payload_size + 12
    header = b"\x55\xaa\x05\x0a" + struct.pack("<II", PACKET_POINT, size)
    crc = zlib.crc32(bytes(payload)) & 0xFFFFFFFF
    if corrupt_crc:
        crc ^= 0xFFFF
    tail = struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")
    return header + bytes(payload) + tail


def build_imu_packet(*, seq: int = 2, sec: int = 1700000000, nsec: int = 500000000) -> bytes:
    # Real L2 IMU frames: 56-byte payload + 24 header/tail = 80 bytes total.
    payload = bytearray(56)
    struct.pack_into("<III", payload, 0, seq, 56, 0)
    struct.pack_into("<II", payload, 8, sec, nsec)
    struct.pack_into("<10f", payload, 16, 0.0, 0.0, 0.0, 1.0, 0.01, -0.02, 0.03, 0.1, 0.2, 9.81)
    size = 12 + 56 + 12
    header = b"\x55\xaa\x05\x0a" + struct.pack("<II", PACKET_IMU, size)
    crc = zlib.crc32(bytes(payload)) & 0xFFFFFFFF
    return header + bytes(payload) + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


# --------------------------------------------------------------------------- #
# protocol
# --------------------------------------------------------------------------- #


def test_decodes_a_point_packet() -> None:
    packet = parse_packet(build_point_packet())
    assert packet.packet_type == PACKET_POINT
    assert packet.crc_ok

    cloud = decode_point_packet(packet)

    # Zero beta/xi and zero angles collapse the transform to (b_axis, r, a_axis).
    assert cloud.timestamp_ns == 1700000000 * 1_000_000_000 + 500_000_000
    assert cloud.point_num == 5
    assert cloud.layout == 1020
    assert [round(point[1], 3) for point in cloud.points] == [1.0, 2.0, 50.0]
    # range 0 is dropped, 60 m exceeds the packet range_max of 51 m.
    assert len(cloud.points) == 3
    for point in cloud.points:
        assert point[0] == pytest.approx(0.02)
        assert point[2] == pytest.approx(0.05)


@pytest.mark.parametrize("payload_size", sorted(LAYOUTS))
def test_both_documented_payload_layouts_decode_identically(payload_size: int) -> None:
    cloud = decode_point_packet(parse_packet(build_point_packet(payload_size=payload_size)))
    assert cloud.layout == payload_size
    assert [round(point[1], 3) for point in cloud.points] == [1.0, 2.0, 50.0]


def test_angle_increment_rotates_points() -> None:
    # A 90 degree elevation step swings the point from +y to +z.
    cloud = decode_point_packet(
        parse_packet(build_point_packet(ranges=(1000, 1000), angle_increment=1.5707963))
    )
    first, second = cloud.points
    assert (first[1], first[2]) == pytest.approx((1.0, 0.05), abs=1e-3)
    assert second[1] == pytest.approx(0.0, abs=1e-3)
    assert second[2] == pytest.approx(1.05, abs=1e-3)


def test_crc_mismatch_is_flagged_not_trusted() -> None:
    packet = parse_packet(build_point_packet(corrupt_crc=True))
    assert not packet.crc_ok


def test_bad_magic_is_rejected() -> None:
    data = bytearray(build_point_packet())
    data[0] = 0x00
    with pytest.raises(ProtocolError, match="magic"):
        parse_packet(bytes(data))


def test_size_mismatch_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="packet_size"):
        parse_packet(build_point_packet()[:-4])


def test_unknown_payload_size_is_a_loud_error() -> None:
    packet = parse_packet(build_point_packet())
    broken = packet.__class__(
        packet_type=packet.packet_type,
        size=packet.size,
        payload=packet.payload[:-4],
        crc_ok=True,
    )
    with pytest.raises(ProtocolError, match="unrecognised point payload size"):
        decode_point_packet(broken)


def test_decodes_an_imu_packet() -> None:
    raw = build_imu_packet()
    assert len(raw) == 80  # real L2 IMU frame size
    imu = decode_imu_packet(parse_packet(raw))
    assert imu.quaternion == (0.0, 0.0, 0.0, 1.0)
    assert imu.linear_acceleration[2] == pytest.approx(9.81, abs=1e-4)
    assert imu.timestamp_ns == 1700000000 * 1_000_000_000 + 500_000_000


def test_parses_coalesced_frames_in_one_udp_datagram() -> None:
    # Real firmware occasionally sends an 80-byte IMU frame and a 1044-byte
    # point frame in a single 1124-byte datagram.
    imu = build_imu_packet(seq=9)
    point = build_point_packet(seq=10)
    datagram = imu + point
    assert len(datagram) == 1124
    packets = parse_packets(datagram)
    assert [packet.packet_type for packet in packets] == [PACKET_IMU, PACKET_POINT]
    assert all(packet.crc_ok for packet in packets)
    with pytest.raises(ProtocolError, match="exceeds"):
        parse_packets(datagram[:-5])


# --------------------------------------------------------------------------- #
# packet log
# --------------------------------------------------------------------------- #


def test_packet_log_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "packets.bin"
    packets = [build_point_packet(seq=1), build_imu_packet(seq=2)]

    with open(path, "wb") as handle:
        writer = PacketLogWriter(handle)
        for index, datagram in enumerate(packets):
            writer.add(datagram, 1_700_000_000_000_000_000 + index)
        writer.close()

    assert path.read_bytes().startswith(LOG_HEADER)
    records = list(read_packet_log(path))
    assert [datagram for _, datagram in records] == packets
    assert records[0][0] == 1_700_000_000_000_000_000

    # A truncated tail (a session still writing) stops iteration instead of
    # raising when tolerant.
    data = path.read_bytes()
    path.write_bytes(data[:-5])
    assert len(list(read_packet_log(path, tolerant=True))) == 1
    with pytest.raises(ProtocolError):
        list(read_packet_log(path))


# --------------------------------------------------------------------------- #
# live capture over a real UDP socket
# --------------------------------------------------------------------------- #


def data_root(tmp_path: Path) -> Path:
    root = tmp_path / "live-data"
    root.mkdir()
    return root


def wait_for(predicate, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def test_live_capture_records_packets_and_frames(tmp_path: Path) -> None:
    root = data_root(tmp_path)
    manager = CaptureManager(root)

    started = manager.start(
        name="Avi Redwood - l2 loopback",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]
    assert port > 0

    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        out.sendto(build_point_packet(seq=1, nsec=100_000_000), ("127.0.0.1", port))
        out.sendto(build_imu_packet(seq=2, nsec=250_000_000), ("127.0.0.1", port))
        for seq in (2, 3):
            out.sendto(
                build_point_packet(seq=seq, nsec=seq * 100_000_000),
                ("127.0.0.1", port),
            )
        wait_for(lambda: manager.status().frames >= 3)
    finally:
        out.close()

    status = manager.stop()
    assert status.state == "complete"
    assert status.frames == 3

    session = Path(status.promoted)
    assert verify_session(session).ok

    # The verbatim packet log is part of the sealed session.
    packets = session / "raw" / "packets.bin"
    assert packets.is_file()
    records = list(read_packet_log(packets))
    assert len(records) == 4
    assert parse_packet(records[0][1]).packet_type == PACKET_POINT

    import json

    metadata = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["source"] == "live"
    assert metadata["timebase"]["sensor_clock"] == "lidar_epoch_ns"
    assert metadata["packet_gaps"] == 0
    assert metadata["frames"]["live"]["point_packets"] == 3
    assert metadata["frames"]["live"]["imu_packets"] == 1
    assert [item["path"] for item in metadata["raw_files"]] == [
        "raw/frames.bin",
        "raw/packets.bin",
    ]

    frames = list(iter_raw_frames(session / "raw" / "frames.bin"))
    assert len(frames) == 3
    assert frames[0]["timestamp_ns"] == 1700000000 * 1_000_000_000 + 100_000_000
    # The first frame arrived before any IMU sample; the later ones carry the
    # most recent one (the exact interleaving stays in the packet log).
    assert frames[0]["imu"] is None
    assert frames[-1]["imu"] is not None


def test_live_capture_counts_sequence_gaps(tmp_path: Path) -> None:
    root = data_root(tmp_path)
    manager = CaptureManager(root)
    started = manager.start(
        name="Avi Redwood - gap",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]

    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for seq in (1, 2, 5, 6):  # 3 and 4 never arrived
            out.sendto(build_point_packet(seq=seq), ("127.0.0.1", port))
        wait_for(lambda: manager.status().frames >= 4)
    finally:
        out.close()

    status = manager.stop()
    session = Path(status.promoted)
    import json

    metadata = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["packet_gaps"] == 2


def test_corrupt_packets_are_logged_but_not_decoded(tmp_path: Path) -> None:
    root = data_root(tmp_path)
    manager = CaptureManager(root)
    started = manager.start(
        name="Avi Redwood - bad crc",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]

    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        out.sendto(build_point_packet(seq=1, corrupt_crc=True), ("127.0.0.1", port))
        out.sendto(b"not a packet", ("127.0.0.1", port))
        out.sendto(build_point_packet(seq=2), ("127.0.0.1", port))
        wait_for(lambda: manager.status().frames >= 1)
    finally:
        out.close()

    time.sleep(0.2)
    status = manager.stop()
    assert status.frames == 1  # only the sound packet became a frame

    records = list(read_packet_log(Path(status.promoted) / "raw" / "packets.bin"))
    assert len(records) == 3  # every datagram was still recorded


def test_a_recorded_packet_log_can_be_re_decoded(tmp_path: Path) -> None:
    """The recovery path: decode a session from its saved bytes, no sensor."""

    from piscan_pi.l2_source import decode_packet_session

    root = data_root(tmp_path)
    manager = CaptureManager(root)
    started = manager.start(
        name="Avi Redwood - decode me",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]

    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for seq in (1, 2, 3):
            out.sendto(build_point_packet(seq=seq), ("127.0.0.1", port))
        wait_for(lambda: manager.status().frames >= 3)
    finally:
        out.close()

    captured = manager.stop()
    live_session = Path(captured.promoted)
    assert verify_session(live_session).ok

    decoded = decode_packet_session(root, live_session, name="Avi Redwood - re-decoded")
    assert decoded.frame_count == 3
    assert decoded.point_count == 9  # 3 packets x 3 kept points
    assert verify_session(decoded.path).ok

    import json

    metadata = json.loads((decoded.path / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["frames"]["decoded_from"] == live_session.name
    assert metadata["frames"]["decoder"] == "l2-py-1"
    assert metadata["source"] == "replay"

    original = list(iter_raw_frames(live_session / "raw" / "frames.bin"))
    rebuilt = list(iter_raw_frames(decoded.path / "raw" / "frames.bin"))
    assert [frame["timestamp_ns"] for frame in original] == [
        frame["timestamp_ns"] for frame in rebuilt
    ]
    assert [frame["points"] for frame in original] == [frame["points"] for frame in rebuilt]


def test_live_capture_splits_coalesced_datagram_and_wraps_sequences(tmp_path: Path) -> None:
    root = data_root(tmp_path)
    manager = CaptureManager(root)
    started = manager.start(
        name="Avi Redwood - coalesced",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Point and IMU have independent sequences; point wraps at 1024.
        out.sendto(build_point_packet(seq=1022, nsec=100_000_000), ("127.0.0.1", port))
        out.sendto(build_imu_packet(seq=500, nsec=120_000_000), ("127.0.0.1", port))
        # One coalesced 1124-byte datagram: IMU then point.
        out.sendto(
            build_imu_packet(seq=501, nsec=250_000_000)
            + build_point_packet(seq=1023, nsec=250_000_000),
            ("127.0.0.1", port),
        )
        out.sendto(build_point_packet(seq=0, nsec=300_000_000), ("127.0.0.1", port))
        out.sendto(build_point_packet(seq=1, nsec=350_000_000), ("127.0.0.1", port))
        wait_for(lambda: manager.status().frames >= 4)
    finally:
        out.close()
    status = manager.stop()
    session = Path(status.promoted)
    import json

    metadata = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    live = metadata["frames"]["live"]
    assert live["datagrams"] == 5
    assert live["packets"] == 6
    assert live["point_packets"] == 4
    assert live["imu_packets"] == 2
    assert live["malformed"] == 0
    assert live["crc_errors"] == 0
    assert metadata["packet_gaps"] == 0
    records = list(read_packet_log(session / "raw" / "packets.bin"))
    assert len(records) == 5
    assert len(records[2][1]) == 1124  # coalesced datagram logged verbatim
    # Recovery decode splits the coalesced datagram too.
    from piscan_pi.l2_source import decode_packet_session

    decoded = decode_packet_session(root, session, name="Avi Redwood - coalesced decoded")
    assert decoded.frame_count == 4


def test_builds_vendor_control_frames() -> None:
    user = parse_packet(build_user_command(2, 0))
    assert user.packet_type == 100 and user.size == 32 and user.crc_ok
    assert user.payload == struct.pack("<II", 2, 0)
    mode = parse_packet(build_work_mode(0x10))
    assert mode.packet_type == 107 and mode.size == 28 and mode.crc_ok
    assert struct.unpack("<I", mode.payload)[0] == 0x10


def test_abort_live_capture_releases_the_udp_socket(tmp_path: Path) -> None:
    """Discard must close the listener so standby can bind and stop the L2."""

    root = data_root(tmp_path)
    manager = CaptureManager(root)
    started = manager.start(
        name="Avi Redwood - abort socket",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        out.sendto(build_point_packet(seq=1, nsec=100_000_000), ("127.0.0.1", port))
        wait_for(lambda: manager.status().frames >= 1)
    finally:
        out.close()
    aborted = manager.abort()
    assert aborted.state == "aborted"
    # Immediately bindable by the sensor command socket (no leaked socket).
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.bind(("127.0.0.1", port))
    finally:
        probe.close()
    assert not (root / "scans").exists() or list((root / "scans").iterdir()) == []
