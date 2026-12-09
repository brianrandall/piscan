"""Point-cloud extraction for the viewer.

Turns a session's ``raw/frames.bin`` into a compact binary blob the browser can
upload straight into a WebGL buffer::

    b"PSCNPTS1"           8-byte magic
    u32 count             number of points that follow
    f32 min_x, min_y, min_z
    f32 max_x, max_y, max_z
    count * (f32 x, f32 y, f32 z)

Sampling is deliberately crude (every *stride*-th point, capped at *max_points*)
because this is a preview surface for a tablet, not a processing pipeline. The
real geometry work stays on the Mac.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .recorder import RAW_RELATIVE, RecorderError, iter_raw_frames

MAGIC = b"PSCNPTS1"
_HEADER = struct.Struct("<8sI6f")
DEFAULT_MAX_POINTS = 200_000
HARD_MAX_POINTS = 1_000_000


@dataclass(frozen=True)
class PointSample:
    data: bytes
    count: int
    truncated: bool
    bbox: tuple[float, float, float, float, float, float]


def encode(count: int, bbox, points) -> bytes:
    return b"".join(
        [_HEADER.pack(MAGIC, count, *bbox)]
        + [struct.pack("<3f", *point) for point in points]
    )


def sample_points(
    session_dir: str | Path,
    *,
    max_points: int = DEFAULT_MAX_POINTS,
    stride: int = 1,
) -> PointSample:
    if max_points < 1:
        raise ValueError("max_points must be >= 1")
    if stride < 1:
        raise ValueError("stride must be >= 1")
    max_points = min(max_points, HARD_MAX_POINTS)

    directory = Path(session_dir)
    raw = directory / RAW_RELATIVE
    if not raw.is_file():
        raise FileNotFoundError(f"no raw payload in {directory}")

    count = 0
    index = 0
    stats: dict = {}
    points: list[tuple[float, float, float]] = []
    minimum = [float("inf")] * 3
    maximum = [float("-inf")] * 3

    for frame in iter_raw_frames(raw, tolerant=True, stats=stats):
        for x, y, z in frame["points"]:
            if index % stride == 0 and count < max_points:
                points.append((x, y, z))
                count += 1
                for axis, value in enumerate((x, y, z)):
                    if value < minimum[axis]:
                        minimum[axis] = value
                    if value > maximum[axis]:
                        maximum[axis] = value
            index += 1
        if count >= max_points:
            break

    truncated = bool(stats.get("truncated", False))

    if count == 0:
        return PointSample(data=_HEADER.pack(MAGIC, 0, *([0.0] * 6)), count=0, truncated=truncated, bbox=(0.0,) * 6)

    bbox = (*minimum, *maximum)
    return PointSample(data=encode(count, bbox, points), count=count, truncated=truncated, bbox=tuple(bbox))


def decode(blob: bytes) -> dict:
    """Inverse of :func:`encode`, used by tests and tooling."""

    magic, count, *rest = _HEADER.unpack_from(blob, 0)
    if magic != MAGIC:
        raise RecorderError("not a PSCNPTS1 blob")
    offset = _HEADER.size
    points = [
        struct.unpack_from("<3f", blob, offset + index * 12) for index in range(count)
    ]
    return {"count": count, "bbox": tuple(rest), "points": points}
