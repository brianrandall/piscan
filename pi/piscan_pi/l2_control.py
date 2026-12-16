"""Out-of-band sensor control for the Unitree L2 (UDP commands on 6101).

The sensor listens on ``sensor_ip:sensor_port`` and answers with a type-101
ACK on the sender's port. Commands use the same frame format/CRC scope as
data packets (CRC over payload only). We bind the configured local sensor
port (6201) because the sensor's ACK returns to the source port; the capture
listener is closed while a command is sent.
"""

from __future__ import annotations

import socket
import struct
import time

from .l2_protocol import (
    PACKET_ACK,
    ProtocolError,
    USER_CMD_STANDBY_TYPE,
    build_user_command,
    build_work_mode,
    parse_packets,
)

DEFAULT_SENSOR_IP = "192.168.1.62"
DEFAULT_SENSOR_PORT = 6101
DEFAULT_HOST_IP = "0.0.0.0"
DEFAULT_HOST_PORT = 6201
DEFAULT_COMMAND_TIMEOUT = 2.0


class SensorCommandError(RuntimeError):
    """The L2 did not acknowledge a control command."""


def _settings(sensor: dict | None) -> tuple[str, int, str, int]:
    values = sensor if isinstance(sensor, dict) else {}
    host_ip = str(values.get("host_ip") or DEFAULT_HOST_IP)
    host_port = int(values.get("host_port", DEFAULT_HOST_PORT))
    sensor_ip = str(values.get("sensor_ip") or DEFAULT_SENSOR_IP)
    sensor_port = int(values.get("sensor_port") or DEFAULT_SENSOR_PORT)
    return host_ip, host_port, sensor_ip, sensor_port


def _ack_fields(packet) -> tuple[int, int, int, int] | None:
    if packet.packet_type != PACKET_ACK or len(packet.payload) < 16:
        return None
    return struct.unpack_from("<IIII", packet.payload, 0)


def send_command(
    sensor: dict | None,
    frame: bytes,
    *,
    timeout: float = DEFAULT_COMMAND_TIMEOUT,
    attempts: int = 3,
) -> dict:
    """Send one control frame and wait for a successful type-101 ACK."""

    host_ip, host_port, sensor_ip, sensor_port = _settings(sensor)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host_ip, host_port))
        except OSError as exc:
            raise SensorCommandError(
                f"cannot bind local sensor command socket {host_ip}:{host_port}: {exc}"
            ) from exc
        deadline = time.monotonic() + max(timeout, 0.1)
        sent = 0
        last_error = "no ACK"
        while time.monotonic() < deadline and sent < max(attempts, 1):
            try:
                sock.sendto(frame, (sensor_ip, sensor_port))
                sent += 1
            except OSError as exc:
                raise SensorCommandError(
                    f"cannot send L2 command to {sensor_ip}:{sensor_port}: {exc}"
                ) from exc
            step_end = min(deadline, time.monotonic() + 0.5)
            while time.monotonic() < step_end:
                sock.settimeout(max(0.01, step_end - time.monotonic()))
                try:
                    datagram, _addr = sock.recvfrom(4096)
                except socket.timeout:
                    break
                except OSError:
                    break
                try:
                    packets = parse_packets(datagram)
                except ProtocolError as exc:
                    last_error = f"malformed ACK: {exc}"
                    continue
                for packet in packets:
                    if not packet.crc_ok:
                        last_error = "ACK failed CRC"
                        continue
                    fields = _ack_fields(packet)
                    if fields is None:
                        continue
                    packet_type, cmd_type, cmd_value, status = fields
                    if status != 1:
                        last_error = f"ACK status {status}"
                        continue
                    return {
                        "packet_type": packet_type,
                        "cmd_type": cmd_type,
                        "cmd_value": cmd_value,
                        "status": status,
                    }
        raise SensorCommandError(
            f"L2 at {sensor_ip}:{sensor_port} did not acknowledge command ({last_error})"
        )
    finally:
        sock.close()


def start_sensor(sensor: dict | None, *, timeout: float = DEFAULT_COMMAND_TIMEOUT) -> dict:
    return send_command(
        sensor,
        build_user_command(USER_CMD_STANDBY_TYPE, 0),
        timeout=timeout,
    )


def stop_sensor(sensor: dict | None, *, timeout: float = DEFAULT_COMMAND_TIMEOUT) -> dict:
    return send_command(
        sensor,
        build_user_command(USER_CMD_STANDBY_TYPE, 1),
        timeout=timeout,
    )


def set_work_mode(sensor: dict | None, mode: int, *, timeout: float = DEFAULT_COMMAND_TIMEOUT) -> dict:
    return send_command(sensor, build_work_mode(mode), timeout=timeout)
