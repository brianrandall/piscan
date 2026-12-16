"""Unitree L2 wire protocol, decoded from the published SDK headers.

Source of truth: ``unilidar_sdk2`` (BSD-3-Clause), specifically
``unitree_lidar_protocol.h`` for the packet layout and
``unitree_lidar_utilities.h::parseFromPacketToPointCloud`` for the transform
this module ports. Endianness is little-endian on the Pi.

    header   4s magic 55 AA 05 0A + u32 packet_type + u32 packet_size
    payload  type-specific
    tail     u32 crc32 + u32 msg_type_check + 2 reserve + 00 FF

``packet_size`` is the **whole datagram**, header and tail included, and it is
what this module trusts: the SDK's own header comments disagree with the struct
arithmetic (1012/1036 vs 1020/1044 for a point packet), so the payload length is
used to pick a layout instead of assuming one. A size nobody recognises is a
loud :class:`ProtocolError`, not a guess.

The transform is a direct port of the vendor's function, including its
calibration terms, so a point here should land where the vendor's SDK puts it.
Tested against real L2 point/IMU/ACK frames (2026-12-16); the sensor can also
coalesce two complete frames into one UDP datagram, handled by
:func:`parse_packets`.
"""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass, field

MAGIC = b"\x55\xaa\x05\x0a"
HEADER_SIZE = 12
TAIL_SIZE = 12

PACKET_USER_CMD = 100
PACKET_ACK = 101
PACKET_POINT = 102
PACKET_POINT_2D = 103
PACKET_IMU = 104
PACKET_VERSION = 105
PACKET_TIMESTAMP = 106
PACKET_WORK_MODE = 107
PACKET_IP_CONFIG = 108
PACKET_MAC_CONFIG = 109

TAIL = b"\x00\xff"

_HEADER = struct.Struct("<4sII")
_TAIL = struct.Struct("<II2s2s")


class ProtocolError(RuntimeError):
    """A datagram is not an L2 packet, or is not one we can decode."""


@dataclass(frozen=True)
class Packet:
    packet_type: int
    size: int
    payload: bytes
    crc_ok: bool

    @property
    def payload_size(self) -> int:
        return len(self.payload)


@dataclass(frozen=True)
class PointLayout:
    """Byte offsets of the fields we need, relative to the payload start."""

    payload_size: int
    stamp_sec: int
    stamp_nsec: int
    calib: int
    start_angle: int
    angle_step: int
    scan_period: int
    range_min: int
    range_max: int
    angle_min: int
    angle_increment: int
    time_increment: int
    point_num: int
    ranges: int
    intensities: int

    @property
    def required(self) -> int:
        return self.ranges + 300 * 2


#: The SDK header defines ``LidarInsideState`` with two rotation periods. The
#: documented packet sizes are 8 bytes smaller, which is exactly those two
#: u32s, so both variants are accepted and everything after them shifts.
LAYOUTS: dict[int, PointLayout] = {
    1020: PointLayout(  # struct as declared in the header
        payload_size=1020,
        stamp_sec=8,
        stamp_nsec=12,
        calib=52,
        start_angle=84,
        angle_step=88,
        scan_period=92,
        range_min=96,
        range_max=100,
        angle_min=104,
        angle_increment=108,
        time_increment=112,
        point_num=116,
        ranges=120,
        intensities=720,
    ),
    1012: PointLayout(  # the size the header comments claim
        payload_size=1012,
        stamp_sec=8,
        stamp_nsec=12,
        calib=44,
        start_angle=76,
        angle_step=80,
        scan_period=84,
        range_min=88,
        range_max=92,
        angle_min=96,
        angle_increment=100,
        time_increment=104,
        point_num=108,
        ranges=112,
        intensities=712,
    ),
}

MAX_POINTS = 300
_F32 = struct.Struct("<f")
_U32 = struct.Struct("<I")


def parse_packet(data: bytes) -> Packet:
    """Split and validate one datagram. Raises :class:`ProtocolError`."""

    if len(data) < HEADER_SIZE + TAIL_SIZE:
        raise ProtocolError(f"datagram too short: {len(data)} bytes")

    magic, packet_type, packet_size = _HEADER.unpack_from(data, 0)
    if magic != MAGIC:
        raise ProtocolError(f"bad magic: {magic.hex()}")
    if packet_size != len(data):
        raise ProtocolError(
            f"packet_size {packet_size} disagrees with the {len(data)} bytes received"
        )
    if packet_size < HEADER_SIZE + TAIL_SIZE:
        raise ProtocolError(f"packet_size {packet_size} is smaller than header+tail")

    payload = data[HEADER_SIZE : packet_size - TAIL_SIZE]
    crc32, _msg_type, _reserve, tail = _TAIL.unpack_from(data, packet_size - TAIL_SIZE)
    if tail != TAIL:
        raise ProtocolError(f"bad tail: {tail.hex()}")

    # The vendor SDK computes the frame CRC over the payload only (not the
    # 12-byte header). Verified against a real L2 point/ACK frame: the
    # payload-only CRC matches the tail; including the header fails.
    crc_ok = zlib.crc32(payload) & 0xFFFFFFFF == crc32
    return Packet(packet_type=packet_type, size=packet_size, payload=payload, crc_ok=crc_ok)


USER_CMD_RESET_TYPE = 1
USER_CMD_STANDBY_TYPE = 2  # value 0: start rotation, value 1: standby


def _frame(packet_type: int, payload: bytes) -> bytes:
    size = HEADER_SIZE + len(payload) + TAIL_SIZE
    header = MAGIC + struct.pack("<II", packet_type, size)
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    return header + payload + struct.pack("<II2s2s", crc, 0, b"\x00\x00", b"\x00\xff")


def build_user_command(cmd_type: int, cmd_value: int) -> bytes:
    """Vendor user-control command frame (type 100, 32 bytes, payload CRC)."""

    return _frame(PACKET_USER_CMD, struct.pack("<II", int(cmd_type), int(cmd_value)))


def build_work_mode(mode: int) -> bytes:
    """Work-mode config frame (type 107, 28 bytes, mode masked to 22 bits)."""

    return _frame(PACKET_WORK_MODE, struct.pack("<I", int(mode) & 0x3FFFFF))


def parse_packets(data: bytes) -> list[Packet]:
    """Parse one or more complete L2 frames from a single UDP datagram.

    The L2 firmware normally sends one frame per datagram, but sometimes
    coalesces two frames (observed: 80-byte IMU + 1044-byte point = 1124
    bytes). Header ``packet_size`` gives each frame boundary; every frame is
    validated with :func:`parse_packet`.
    """

    if not data:
        raise ProtocolError("empty datagram")
    packets: list[Packet] = []
    offset = 0
    total = len(data)
    while offset < total:
        remaining = total - offset
        if remaining < HEADER_SIZE + TAIL_SIZE:
            raise ProtocolError(
                f"truncated L2 frame at offset {offset}: {remaining} byte(s) left"
            )
        magic, _packet_type, packet_size = _HEADER.unpack_from(data, offset)
        if magic != MAGIC:
            raise ProtocolError(
                f"bad magic at offset {offset}: {magic.hex()}"
            )
        if packet_size < HEADER_SIZE + TAIL_SIZE:
            raise ProtocolError(
                f"packet_size {packet_size} at offset {offset} is smaller than header+tail"
            )
        end = offset + packet_size
        if end > total:
            raise ProtocolError(
                f"packet_size {packet_size} at offset {offset} exceeds the "
                f"{total} byte datagram"
            )
        packets.append(parse_packet(data[offset:end]))
        offset = end
    return packets


def _f32(payload: bytes, offset: int) -> float:
    return _F32.unpack_from(payload, offset)[0]


def _u32(payload: bytes, offset: int) -> int:
    return _U32.unpack_from(payload, offset)[0]


def layout_for(payload: bytes) -> PointLayout:
    layout = LAYOUTS.get(len(payload))
    if layout is None:
        raise ProtocolError(
            f"unrecognised point payload size {len(payload)} "
            f"(known: {sorted(LAYOUTS)}); record the raw packets and inspect them"
        )
    if len(payload) < layout.required:
        raise ProtocolError(
            f"point payload {len(payload)} bytes cannot hold {MAX_POINTS} ranges"
        )
    return layout


@dataclass
class PointCloud:
    timestamp_ns: int
    points: list[tuple[float, float, float]]
    intensities: list[int]
    seq: int
    point_num: int
    layout: int
    range_min: float
    range_max: float
    #: Relative time of each kept point from the packet timestamp, seconds.
    times: list[float] = field(default_factory=list)
    #: Calibration terms carried by the packet (used to compute the points).
    calibration: dict = field(default_factory=dict)
    #: Seconds per point step and nominal scan period from the packet.
    time_increment: float = 0.0
    scan_period: float = 0.0

    def as_dict(self) -> dict:
        return {
            "timestamp_ns": self.timestamp_ns,
            "seq": self.seq,
            "point_num": self.point_num,
            "kept": len(self.points),
            "layout": self.layout,
        }


def decode_point_packet(packet: Packet, *, range_limit: float = 100.0) -> PointCloud:
    """Port of ``parseFromPacketToPointCloud`` (hardware timestamp, 3D)."""

    if packet.packet_type != PACKET_POINT:
        raise ProtocolError(f"not a point packet: type {packet.packet_type}")

    payload = packet.payload
    layout = layout_for(payload)

    sec = _u32(payload, layout.stamp_sec)
    nsec = _u32(payload, layout.stamp_nsec)
    seq = _u32(payload, 0)

    calib = layout.calib
    a_axis_dist = _f32(payload, calib + 0)
    b_axis_dist = _f32(payload, calib + 4)
    theta_angle_bias = _f32(payload, calib + 8)
    alpha_angle_bias = _f32(payload, calib + 12)
    beta_angle = _f32(payload, calib + 16)
    xi_angle = _f32(payload, calib + 20)
    range_bias = _f32(payload, calib + 24)
    range_scale = _f32(payload, calib + 28)

    start_angle = _f32(payload, layout.start_angle)
    angle_step = _f32(payload, layout.angle_step)
    range_min = _f32(payload, layout.range_min)
    range_max = _f32(payload, layout.range_max)
    angle_min = _f32(payload, layout.angle_min)
    angle_increment = _f32(payload, layout.angle_increment)

    point_num = _u32(payload, layout.point_num)
    if point_num > MAX_POINTS:
        raise ProtocolError(f"point_num {point_num} exceeds {MAX_POINTS}")
    scan_period = _f32(payload, layout.scan_period)
    time_increment = _f32(payload, layout.time_increment)

    ranges = struct.unpack_from(f"<{MAX_POINTS}H", payload, layout.ranges)
    intensities = payload[layout.intensities : layout.intensities + MAX_POINTS]

    sin_beta = math.sin(beta_angle)
    cos_beta = math.cos(beta_angle)
    sin_xi = math.sin(xi_angle)
    cos_xi = math.cos(xi_angle)
    cos_beta_sin_xi = cos_beta * sin_xi
    sin_beta_cos_xi = sin_beta * cos_xi
    sin_beta_sin_xi = sin_beta * sin_xi
    cos_beta_cos_xi = cos_beta * cos_xi

    points: list[tuple[float, float, float]] = []
    kept_intensities: list[int] = []
    kept_times: list[float] = []

    alpha = angle_min + alpha_angle_bias
    theta = start_angle + theta_angle_bias

    for index in range(point_num):
        raw = ranges[index]
        alpha_cur = alpha + angle_increment * index
        theta_cur = theta + angle_step * index

        if raw < 1:
            continue

        distance = range_scale * (raw + range_bias)
        if distance < range_min or distance > range_max or distance < 0 or distance > range_limit:
            continue

        sin_alpha = math.sin(alpha_cur)
        cos_alpha = math.cos(alpha_cur)
        sin_theta = math.sin(theta_cur)
        cos_theta = math.cos(theta_cur)

        a_term = (-cos_beta_sin_xi + sin_beta_cos_xi * sin_alpha) * distance + b_axis_dist
        b_term = cos_alpha * cos_xi * distance
        c_term = (sin_beta_sin_xi + cos_beta_cos_xi * sin_alpha) * distance

        points.append(
            (
                cos_theta * a_term - sin_theta * b_term,
                sin_theta * a_term + cos_theta * b_term,
                c_term + a_axis_dist,
            )
        )
        kept_intensities.append(intensities[index])
        kept_times.append(index * time_increment)

    calibration = {
        "a_axis_dist": a_axis_dist,
        "b_axis_dist": b_axis_dist,
        "theta_angle_bias": theta_angle_bias,
        "alpha_angle_bias": alpha_angle_bias,
        "beta_angle": beta_angle,
        "xi_angle": xi_angle,
        "range_bias": range_bias,
        "range_scale": range_scale,
    }
    return PointCloud(
        timestamp_ns=sec * 1_000_000_000 + nsec,
        points=points,
        intensities=kept_intensities,
        seq=seq,
        point_num=point_num,
        layout=len(payload),
        range_min=range_min,
        range_max=range_max,
        times=kept_times,
        calibration=calibration,
        time_increment=time_increment,
        scan_period=scan_period,
    )


@dataclass
class ImuSample:
    timestamp_ns: int
    seq: int
    quaternion: tuple[float, float, float, float]
    angular_velocity: tuple[float, float, float]
    linear_acceleration: tuple[float, float, float]


def decode_imu_packet(packet: Packet) -> ImuSample:
    if packet.packet_type != PACKET_IMU:
        raise ProtocolError(f"not an IMU packet: type {packet.packet_type}")

    payload = packet.payload
    # DataInfo (16) + quaternion (16) + gyro (12) + accel (12) = 56 bytes.
    if len(payload) < 16 + 4 * 10:
        raise ProtocolError(f"IMU payload too short: {len(payload)} bytes")

    seq = _u32(payload, 0)
    sec = _u32(payload, 8)
    nsec = _u32(payload, 12)
    values = struct.unpack_from("<10f", payload, 16)

    return ImuSample(
        timestamp_ns=sec * 1_000_000_000 + nsec,
        seq=seq,
        quaternion=(values[0], values[1], values[2], values[3]),
        angular_velocity=(values[4], values[5], values[6]),
        linear_acceleration=(values[7], values[8], values[9]),
    )


# --------------------------------------------------------------------------- #
# lossless packet log (piscan-packets-v1)
# --------------------------------------------------------------------------- #

LOG_MAGIC = b"PISCANPK"
LOG_VERSION = 1
LOG_HEADER = LOG_MAGIC + struct.pack("<I", LOG_VERSION)
_LOG_RECORD = struct.Struct("<QI")


class PacketLogWriter:
    """Append datagrams verbatim, each with its receive time.

    This is the lossless record: if the decoder below turns out to be wrong,
    these bytes are what a corrected decoder runs on.
    """

    def __init__(self, handle) -> None:
        self.handle = handle
        self.count = 0
        self.bytes_written = 0
        if hasattr(self.handle, "write_header"):
            self.handle.write_header(LOG_HEADER)
        else:
            self.write(LOG_HEADER)

    def write(self, data: bytes) -> None:
        self.handle.write(data)
        self.bytes_written += len(data)

    def add(self, datagram: bytes, received_ns: int) -> None:
        self._add(datagram, received_ns)

    def _add(self, datagram: bytes, received_ns: int) -> None:
        self.handle.write(_LOG_RECORD.pack(int(received_ns), len(datagram)))
        self.handle.write(datagram)
        self.bytes_written += _LOG_RECORD.size + len(datagram)
        self.count += 1

    def close(self) -> None:
        handle = self.handle
        close = getattr(handle, "close", None)
        if close is not None:
            try:
                close()
            except (OSError, ValueError):
                pass


def read_packet_log(path, *, tolerant: bool = False):
    """Yield ``(received_ns, datagram)`` from a ``piscan-packets-v1`` file."""

    with open(path, "rb") as handle:
        header = handle.read(len(LOG_HEADER))
        if len(header) != len(LOG_HEADER) or not header.startswith(LOG_MAGIC):
            raise ProtocolError(f"{path} is not a {LOG_MAGIC.decode()} file")
        version = struct.unpack("<I", header[len(LOG_MAGIC) :])[0]
        if version != LOG_VERSION:
            raise ProtocolError(f"unsupported packet log version {version}")

        while True:
            head = handle.read(_LOG_RECORD.size)
            if not head:
                return
            if len(head) != _LOG_RECORD.size:
                if tolerant:
                    return
                raise ProtocolError("truncated packet log record header")
            received_ns, length = _LOG_RECORD.unpack(head)
            datagram = handle.read(length)
            if len(datagram) != length:
                if tolerant:
                    return
                raise ProtocolError("truncated packet log record")
            yield received_ns, datagram
