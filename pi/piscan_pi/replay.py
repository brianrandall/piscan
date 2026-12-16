"""Replay a recorded ``piscan-frames-v1`` file back through the recorder.

This is the rehearsal path for real capture: decode an existing session's raw
payload, optionally repeat it to build a longer run, and write it out as a new
session marked ``source: "replay"``. Point values are already f32 in the file,
so re-encoding them is bit-stable and the replay is faithful.
"""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
from typing import Iterator

from .recorder import (
    RAW_FORMAT,
    RAW_RELATIVE,
    RecorderError,
    iter_raw_frames,
    record_session,
)
from .simulator import Frame

DEFAULT_STEP_NS = 100_000_000  # 10 Hz, used only if the file has < 2 frames


class ReplayError(RecorderError):
    """Raised when the replay source is missing or not a raw payload."""


def resolve_raw_path(source: str | os.PathLike[str]) -> Path:
    """Accept either a session directory or the raw file itself."""

    path = Path(source).expanduser()
    if path.is_dir():
        path = path / RAW_RELATIVE
    if not path.is_file():
        raise ReplayError(f"replay source not found: {path}")
    return path


def _step_ns(path: Path) -> int:
    timestamps = [
        record["timestamp_ns"] for record in itertools.islice(iter_raw_frames(path), 2)
    ]
    if len(timestamps) == 2 and timestamps[1] > timestamps[0]:
        return timestamps[1] - timestamps[0]
    return DEFAULT_STEP_NS


def replay_frames(
    source: str | os.PathLike[str],
    *,
    max_frames: int | None = None,
    repeat: int = 1,
) -> Iterator[Frame]:
    """Yield frames from *source*, shifting timestamps across repeats."""

    if repeat < 1:
        raise ReplayError("repeat must be >= 1")
    if max_frames is not None and max_frames < 1:
        raise ReplayError("max_frames must be >= 1")

    path = resolve_raw_path(source)
    step = _step_ns(path)
    offset = 0

    for _ in range(repeat):
        last_raw: int | None = None
        first_raw: int | None = None
        for index, record in enumerate(iter_raw_frames(path)):
            if max_frames is not None and index >= max_frames:
                break
            raw_timestamp = int(record["timestamp_ns"])
            if first_raw is None:
                first_raw = raw_timestamp
            last_raw = raw_timestamp
            yield Frame(
                timestamp_ns=raw_timestamp + offset,
                points=tuple(record["points"]),
                pose=tuple(record["pose"]) if record["pose"] is not None else None,
                imu=record["imu"],
            )
        if first_raw is None or last_raw is None:
            return  # empty file: nothing to repeat
        offset += last_raw - first_raw + step


def replay_metadata(path: Path, *, repeat: int = 1) -> dict:
    """Extra ``metadata.frames`` fields recording where the replay came from."""

    return {"replay_from": path.name, "replay_repeat": repeat}


def _source_point_frame(source: str | os.PathLike[str]) -> str | None:
    path = Path(source).expanduser()
    metadata_path = path / "metadata.json" if path.is_dir() else path.parent.parent / "metadata.json"
    try:
        document = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    frames = document.get("frames") if isinstance(document, dict) else None
    value = frames.get("point_frame") if isinstance(frames, dict) else None
    return value if isinstance(value, str) and value else None


def record_replay(
    data_root,
    source,
    *,
    max_frames: int | None = None,
    repeat: int = 1,
    **kwargs,
):
    """Replay *source* into a new session, tagging the provenance in metadata."""

    path = resolve_raw_path(source)
    kwargs.setdefault("source", "replay")
    kwargs.setdefault("frame_metadata", replay_metadata(path, repeat=repeat))
    point_frame = _source_point_frame(source)
    if point_frame is not None:
        kwargs.setdefault("point_frame", point_frame)
    return record_session(
        data_root,
        replay_frames(path, max_frames=max_frames, repeat=repeat),
        **kwargs,
    )
