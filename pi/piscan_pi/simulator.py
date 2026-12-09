"""Deterministic synthetic frame source.

This is explicitly *simulated* data: points are generated in the site frame and
labelled as such in metadata. It exists so the recorder, contract, transfer and
Mac verifier can be exercised without the L2 or an SSD.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

GRAVITY = 9.81


@dataclass(frozen=True)
class Frame:
    timestamp_ns: int
    points: tuple[tuple[float, float, float], ...]
    pose: tuple[float, float, float, float] | None = None  # x, y, z, yaw
    imu: dict | None = None


def synthetic_frames(
    *,
    frames: int = 60,
    points_per_frame: int = 300,
    rate_hz: float = 10.0,
    start_ns: int | None = None,
    seed: int = 7,
    walk_radius_m: float = 3.0,
    trunk_radius_m: float = 0.35,
    trunk_height_m: float = 6.0,
):
    """Yield a walk around a synthetic trunk over a gently sloped ground plane."""

    if frames < 1:
        raise ValueError("frames must be >= 1")
    if points_per_frame < 1:
        raise ValueError("points_per_frame must be >= 1")
    if rate_hz <= 0:
        raise ValueError("rate_hz must be > 0")

    rng = random.Random(seed)
    start = time.time_ns() if start_ns is None else int(start_ns)
    step_ns = int(round(1_000_000_000 / rate_hz))

    # Split each frame between ground, trunk, and a little vegetation noise.
    ground_count = max(1, int(points_per_frame * 0.6))
    trunk_count = max(1, int(points_per_frame * 0.3))
    noise_count = max(0, points_per_frame - ground_count - trunk_count)

    for index in range(frames):
        angle = 2.0 * math.pi * index / frames
        sensor_x = walk_radius_m * math.cos(angle)
        sensor_y = walk_radius_m * math.sin(angle)
        yaw = angle + math.pi / 2.0

        points: list[tuple[float, float, float]] = []

        for _ in range(ground_count):
            dx = rng.uniform(-2.5, 2.5)
            dy = rng.uniform(-2.5, 2.5)
            x = sensor_x + dx
            y = sensor_y + dy
            z = 0.02 * x - 0.015 * y  # gentle synthetic slope
            points.append((round(x, 3), round(y, 3), round(z, 3)))

        for _ in range(trunk_count):
            theta = rng.uniform(0.0, 2.0 * math.pi)
            # Slight taper with height.
            z = rng.uniform(0.0, trunk_height_m)
            radius = trunk_radius_m * (1.0 - 0.35 * (z / trunk_height_m))
            points.append(
                (
                    round(radius * math.cos(theta), 3),
                    round(radius * math.sin(theta), 3),
                    round(z, 3),
                )
            )

        for _ in range(noise_count):
            points.append(
                (
                    round(sensor_x + rng.uniform(-4.0, 4.0), 3),
                    round(sensor_y + rng.uniform(-4.0, 4.0), 3),
                    round(rng.uniform(0.3, 2.5), 3),
                )
            )

        imu = {
            "accel": [
                round(rng.gauss(0.0, 0.02), 4),
                round(rng.gauss(0.0, 0.02), 4),
                round(GRAVITY + rng.gauss(0.0, 0.02), 4),
            ],
            "gyro": [
                round(rng.gauss(0.0, 0.001), 5),
                round(rng.gauss(0.0, 0.001), 5),
                round(rate_hz * 2.0 * math.pi / frames + rng.gauss(0.0, 0.001), 5),
            ],
        }

        yield Frame(
            timestamp_ns=start + index * step_ns,
            points=tuple(points),
            pose=(round(sensor_x, 3), round(sensor_y, 3), 0.0, round(yaw, 4)),
            imu=imu,
        )
