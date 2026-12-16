from __future__ import annotations

import socket
import struct
import threading
import zlib

import pytest

from piscan_pi.l2_control import (
    SensorCommandError,
    start_sensor,
    stop_sensor,
)
from piscan_pi.l2_protocol import PACKET_ACK, PACKET_USER_CMD, parse_packets


def _ack_payload(cmd_type: int, cmd_value: int) -> bytes:
    payload = struct.pack("<IIII", PACKET_USER_CMD, cmd_type, cmd_value, 1)
    size = 12 + len(payload) + 12
    header = b"\x55\xaa\x05\x0a" + struct.pack("<II", PACKET_ACK, size)
    tail = struct.pack(
        "<II2s2s", zlib.crc32(payload) & 0xFFFFFFFF, 0, b"\x00\x00", b"\x00\xff"
    )
    return header + payload + tail


def test_start_and_stop_commands_round_trip_with_ack() -> None:
    sensor = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sensor.bind(("127.0.0.1", 0))
    port = sensor.getsockname()[1]
    commands: list[tuple[int, int]] = []

    def serve() -> None:
        for _ in range(2):
            datagram, addr = sensor.recvfrom(4096)
            packets = parse_packets(datagram)
            assert len(packets) == 1
            packet = packets[0]
            assert packet.crc_ok and packet.packet_type == PACKET_USER_CMD
            cmd_type, cmd_value = struct.unpack("<II", packet.payload)
            commands.append((cmd_type, cmd_value))
            sensor.sendto(_ack_payload(cmd_type, cmd_value), addr)

    worker = threading.Thread(target=serve, daemon=True)
    worker.start()
    settings = {
        "host_ip": "127.0.0.1",
        "host_port": 0,
        "sensor_ip": "127.0.0.1",
        "sensor_port": port,
    }
    try:
        ack = start_sensor(settings, timeout=2.0)
        assert ack["status"] == 1
        ack = stop_sensor(settings, timeout=2.0)
        assert ack["status"] == 1
        worker.join(timeout=2.0)
        assert commands == [(2, 0), (2, 1)]
    finally:
        sensor.close()


def test_command_timeout_is_a_clear_error() -> None:
    settings = {
        "host_ip": "127.0.0.1",
        "host_port": 0,
        "sensor_ip": "127.0.0.1",
        "sensor_port": 9,  # discard port; no ACK
    }
    with pytest.raises(SensorCommandError, match="did not acknowledge"):
        start_sensor(settings, timeout=0.25)
