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

``even=True`` spreads the sample over the **whole** session instead of taking
the first N points: it reads ``metadata.frames.frame_count`` to pick a frame
stride, seeks over the frames it skips, and thins the points inside the frames
it keeps. A 30-minute scan therefore previews as the whole site rather than its
first three seconds, and the cost stays bounded (about 120 frames decoded).
"""

from __future__ import annotations

import json
import math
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


#: Frames decoded by an ``even`` sample. Enough to show a site's shape without
#: reading a long session end to end.
EVEN_TARGET_FRAMES = 120


def _session_shape(directory: Path) -> tuple[int, int] | None:
    """(frame_count, point_count) from metadata, or None if unreadable."""

    try:
        document = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict):
        return None
    frames = document.get("frames")
    frame_count = frames.get("frame_count") if isinstance(frames, dict) else None
    point_count = document.get("point_count")
    if isinstance(frame_count, int) and isinstance(point_count, int):
        return frame_count, point_count
    return None


def _even_strides(
    frame_count: int, point_count: int, max_points: int
) -> tuple[int, int]:
    """Frame stride and point stride that spread *max_points* over the file."""

    if frame_count < 1 or point_count < 1:
        return 1, 1

    target_frames = min(frame_count, EVEN_TARGET_FRAMES)
    frame_stride = max(1, math.ceil(frame_count / target_frames))
    kept_frames = math.ceil(frame_count / frame_stride)

    per_frame = max(1, max_points // max(1, kept_frames))
    points_per_frame = max(1, point_count // frame_count)
    point_stride = max(1, math.ceil(points_per_frame / per_frame))
    return frame_stride, point_stride


def sample_points(
    session_dir: str | Path,
    *,
    max_points: int = DEFAULT_MAX_POINTS,
    stride: int = 1,
    even: bool = False,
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

    frame_stride = 1
    if even and stride == 1:
        shape = _session_shape(directory)
        if shape is not None:
            frame_stride, stride = _even_strides(shape[0], shape[1], max_points)

    count = 0
    index = 0
    stats: dict = {}
    points: list[tuple[float, float, float]] = []
    minimum = [float("inf")] * 3
    maximum = [float("-inf")] * 3

    for frame in iter_raw_frames(
        raw, tolerant=True, stats=stats, frame_stride=frame_stride
    ):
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
