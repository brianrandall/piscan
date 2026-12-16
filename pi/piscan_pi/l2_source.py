"""Live capture from a Unitree L2 over Ethernet UDP.

Two things happen for every datagram, in this order:

1. the bytes are appended verbatim to ``raw/packets.bin`` (``piscan-packets-v1``,
   tagged with the host receive time) — this is the lossless record;
2. the datagram is decoded into points/IMU for the live preview and
   ``raw/frames.bin``.

The decoded stream is the convenience; the packet log is the truth. If the
decoder turns out to be wrong on real hardware, ``piscan-pi decode`` re-runs it
over the saved bytes without the sensor.

Nothing here has been run against a physical L2. The wire layout comes from the
published SDK headers (see :mod:`piscan_pi.l2_protocol`), and the default
addresses are the SDK's documented ones.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from .l2_protocol import (
    PACKET_IMU,
    PACKET_POINT,
    PACKET_POINT_2D,
    ImuSample,
    PacketLogWriter,
    ProtocolError,
    decode_imu_packet,
    decode_point_packet,
    parse_packets,
    read_packet_log,
)
from .recorder import Recorder
from .simulator import Frame

#: The SDK's documented defaults; config overrides them.
DEFAULT_HOST_PORT = 6201
DEFAULT_SENSOR_IP = "192.168.1.62"

#: A live capture that hears nothing for this long fails loudly instead of
#: sitting there looking busy.
DEFAULT_IDLE_TIMEOUT = 15.0
RECV_TIMEOUT = 0.25
#: An IMU sample older than this is not attached to a point frame.
IMU_FRESH_NS = 200_000_000


class SensorTimeout(RuntimeError):
    """No packets arrived, so the capture is not recording what it claims."""


@dataclass
class LiveStats:
    datagrams: int = 0
    packets: int = 0
    point_packets: int = 0
    imu_packets: int = 0
    other_packets: int = 0
    bytes: int = 0
    crc_errors: int = 0
    malformed: int = 0
    gaps: int = 0
    point_gaps: int = 0
    imu_gaps: int = 0
    first_seq: int | None = None
    last_seq: int | None = None
    last_packet_at: float | None = None
    last_point_at: float | None = None
    #: Per stream (point/imu) last sequence; real hardware has independent
    #: 10-bit sequence counters on point (type 102) and IMU (type 104) frames.
    _seq_state: dict = field(default_factory=dict, repr=False)

    def note_seq(self, seq: int, kind: str) -> None:
        state = self._seq_state.setdefault(kind, {"first": None, "last": None})
        if state["first"] is None:
            state["first"] = seq
            state["last"] = seq
            if kind == "point" or self.first_seq is None:
                self.first_seq = seq
                self.last_seq = seq
            return
        last = state["last"]
        if seq == last:
            return
        if seq > last:
            delta = seq - last
        elif last < 1024 and seq < 1024:
            # The real L2 point sequence wraps modulo 1024 (1023 -> 0).
            delta = (seq - last) % 1024
        else:
            # A restart/reset/new stream: start a fresh sequence, not a gap.
            state["first"] = seq
            state["last"] = seq
            return
        if delta > 512 and last < 1024 and seq < 1024:
            # Backwards reset, not a wrap.
            state["first"] = seq
            state["last"] = seq
            return
        if delta > 1:
            missing = delta - 1
            if kind == "point":
                self.point_gaps += missing
            elif kind == "imu":
                self.imu_gaps += missing
            self.gaps += missing
        state["last"] = seq
        if kind == "point":
            self.first_seq = state["first"]
            self.last_seq = seq

    def as_dict(self) -> dict:
        return {
            "datagrams": self.datagrams,
            "packets": self.packets,
            "point_packets": self.point_packets,
            "imu_packets": self.imu_packets,
            "other_packets": self.other_packets,
            "bytes": self.bytes,
            "crc_errors": self.crc_errors,
            "malformed": self.malformed,
            "gaps": self.gaps,
            "point_gaps": self.point_gaps,
            "imu_gaps": self.imu_gaps,
            "first_seq": self.first_seq,
            "last_seq": self.last_seq,
        }


@dataclass
class L2Source:
    """Frames from the L2's UDP stream, plus the verbatim packet log."""

    bind: str = "0.0.0.0"
    port: int = DEFAULT_HOST_PORT
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT
    #: Attach the most recent IMU sample to each point frame (the packet log
    #: keeps the exact interleaving; this is a preview convenience).
    attach_imu: bool = True

    kind: str = "live"
    details: dict = field(default_factory=dict)
    stats: LiveStats = field(default_factory=LiveStats)

    _stop: threading.Event | None = None
    _socket: socket.socket | None = None
    _log: PacketLogWriter | None = None
    _sidecar = None
    _last_imu: ImuSample | None = None
    _bound_port: int | None = None

    # -- lifecycle ---------------------------------------------------------- #

    def bind_stop(self, event: threading.Event) -> None:
        self._stop = event

    @property
    def bound_port(self) -> int | None:
        return self._bound_port

    def attach(self, recorder: Recorder) -> None:
        """Ask the session for the packet sidecar before the first datagram."""

        self._sidecar = recorder.open_sidecar("raw/packets.bin")
        self._log = PacketLogWriter(self._sidecar)

    def close(self) -> None:
        log = self._log
        self._log = None
        if log is not None:
            try:
                log.close()
            except Exception:  # noqa: BLE001 - abort may have closed the sidecar
                pass
        sock = self._socket
        self._socket = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _open_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # A large receive buffer: a dropped datagram is a lost scan.
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
        except OSError:
            pass
        sock.settimeout(RECV_TIMEOUT)
        sock.bind((self.bind, self.port))
        self._bound_port = sock.getsockname()[1]
        return sock

    def bind_now(self) -> int:
        """Bind the receive socket up front so a bad address fails at start.

        Returns the bound port (useful when ``port`` is 0 in tests).
        """

        if self._socket is None:
            self._socket = self._open_socket()
        return int(self._bound_port or 0)

    # -- frames ------------------------------------------------------------- #

    def frames(self) -> Iterator[Frame]:
        if self._socket is None:
            self._socket = self._open_socket()
        sock = self._socket
        started = time.monotonic()
        last_seen = started

        try:
            while not (self._stop is not None and self._stop.is_set()):
                try:
                    datagram, _address = sock.recvfrom(65535)
                except socket.timeout:
                    if time.monotonic() - last_seen > self.idle_timeout:
                        raise SensorTimeout(
                            f"no L2 packets on {self.bind}:{self.port} for "
                            f"{self.idle_timeout:.0f}s — the sensor is not sending. "
                            "Check the Ethernet link, the sensor IP, and that the "
                            "lidar is not in standby."
                        )
                    continue
                except OSError as exc:
                    if self._stop is not None and self._stop.is_set():
                        return
                    raise SensorTimeout(f"UDP receive failed: {exc}") from exc

                received_ns = time.time_ns()
                last_seen = time.monotonic()
                self._accept(datagram, received_ns)

                for frame in self._decode(datagram, received_ns):
                    yield frame
        finally:
            self.close()

    def _accept(self, datagram: bytes, received_ns: int) -> None:
        if self._log is not None:
            self._log.add(datagram, received_ns)

        stats = self.stats
        stats.datagrams += 1
        stats.bytes += len(datagram)
        stats.last_packet_at = time.monotonic()

    def _decode(self, datagram: bytes, received_ns: int) -> list[Frame]:
        stats = self.stats
        try:
            packets = parse_packets(datagram)
        except ProtocolError:
            stats.malformed += 1
            return []

        frames: list[Frame] = []
        for packet in packets:
            stats.packets += 1
            if not packet.crc_ok:
                # Keep the bytes (they are already logged) but never trust them.
                stats.crc_errors += 1
                continue

            if packet.packet_type == PACKET_IMU:
                stats.imu_packets += 1
                try:
                    self._last_imu = decode_imu_packet(packet)
                    stats.note_seq(self._last_imu.seq, "imu")
                except ProtocolError:
                    stats.malformed += 1
                continue

            if packet.packet_type == PACKET_POINT_2D:
                stats.other_packets += 1
                continue  # 3D mode is the supported capture mode

            if packet.packet_type != PACKET_POINT:
                stats.other_packets += 1
                continue

            try:
                cloud = decode_point_packet(packet)
            except ProtocolError:
                stats.malformed += 1
                continue

            stats.point_packets += 1
            stats.last_point_at = time.monotonic()
            stats.note_seq(cloud.seq, "point")

            imu = None
            if self.attach_imu and self._last_imu is not None:
                if abs(cloud.timestamp_ns - self._last_imu.timestamp_ns) <= IMU_FRESH_NS:
                    imu = {
                        "accel": list(self._last_imu.linear_acceleration),
                        "gyro": list(self._last_imu.angular_velocity),
                    }

            frames.append(
                Frame(
                    timestamp_ns=cloud.timestamp_ns,
                    points=tuple(cloud.points),
                    pose=None,
                    imu=imu,
                )
            )
        return frames

    def describe(self) -> dict:
        return {"kind": "live", "bind": self.bind, "port": self.port, **self.stats.as_dict()}


# --------------------------------------------------------------------------- #
# re-decoding a recorded packet log
# --------------------------------------------------------------------------- #


def iter_decoded_frames(
    path, *, range_limit: float = 100.0, stats: LiveStats | None = None
):
    """Decode a ``piscan-packets-v1`` file into frames, skipping anything bad.

    This is the recovery path: the same decoder the live capture uses, pointed
    at bytes that were already recorded, so a fix never costs another scan.
    """

    tally = stats if stats is not None else LiveStats()

    last_imu: ImuSample | None = None
    for _received_ns, datagram in read_packet_log(path, tolerant=True):
        tally.datagrams += 1
        tally.bytes += len(datagram)
        try:
            packets = parse_packets(datagram)
        except ProtocolError:
            tally.malformed += 1
            continue
        for packet in packets:
            tally.packets += 1
            if not packet.crc_ok:
                tally.crc_errors += 1
                continue
            if packet.packet_type == PACKET_IMU:
                tally.imu_packets += 1
                try:
                    last_imu = decode_imu_packet(packet)
                    tally.note_seq(last_imu.seq, "imu")
                except ProtocolError:
                    tally.malformed += 1
                continue
            if packet.packet_type != PACKET_POINT:
                tally.other_packets += 1
                continue
            try:
                cloud = decode_point_packet(packet, range_limit=range_limit)
            except ProtocolError:
                tally.malformed += 1
                continue
            tally.point_packets += 1
            tally.note_seq(cloud.seq, "point")
            imu = None
            if last_imu is not None and abs(cloud.timestamp_ns - last_imu.timestamp_ns) <= IMU_FRESH_NS:
                imu = {
                    "accel": list(last_imu.linear_acceleration),
                    "gyro": list(last_imu.angular_velocity),
                }
            yield Frame(timestamp_ns=cloud.timestamp_ns, points=tuple(cloud.points), imu=imu)


def packet_log_path(session_dir) -> Path:
    """Find the packet log inside a session (``metadata.raw_files`` first)."""

    directory = Path(session_dir).expanduser()
    metadata_path = directory / "metadata.json"
    if metadata_path.is_file():
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            metadata = None
        if isinstance(metadata, dict):
            for item in metadata.get("raw_files") or ():
                if isinstance(item, dict) and str(item.get("path", "")).endswith("packets.bin"):
                    candidate = directory / str(item["path"])
                    if candidate.is_file():
                        return candidate
    default = directory / "raw" / "packets.bin"
    if default.is_file():
        return default
    raise FileNotFoundError(f"no raw/packets.bin in {directory}")


def decode_packet_session(
    data_root,
    session_dir,
    *,
    name: str | None = None,
    range_limit: float = 100.0,
    stats: LiveStats | None = None,
    **recorder_options,
):
    """Write a new session decoded from an existing session's packet log."""

    from .recorder import record_session

    directory = Path(session_dir).expanduser()
    log = packet_log_path(directory)
    session_name = name or f"{directory.name.split('--')[0].replace('_', ' ')} (decoded)"
    recorder_options.setdefault("source", "replay")
    recorder_options.setdefault(
        "frame_metadata",
        {
            "decoded_from": directory.name,
            "decoder": "l2-py-1",
            "packet_log": log.relative_to(directory).as_posix(),
        },
    )
    recorder_options.setdefault("sensor_clock", "lidar_epoch_ns")
    recorder_options.setdefault("point_frame", "sensor")

    return record_session(
        data_root,
        iter_decoded_frames(log, range_limit=range_limit, stats=stats),
        name=session_name,
        **recorder_options,
    )
