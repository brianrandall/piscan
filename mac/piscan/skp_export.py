"""Write a project's scan into a SketchUp ``.skp`` via openSkp.

SketchUp has no point-cloud primitive, so the scan arrives as **merged quads**
from :mod:`piscan.mesh` — a block model you can orbit, slice, snap to and trace
over. It is explicitly not a reconstruction: surfaces sit within one voxel of
the data, and the default voxel is coarse enough to keep the file openable.

openSkp works in **inches**; the scan is metres. Everything crossing into
``openskp`` is multiplied by :data:`INCHES_PER_METRE`.
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import layout
from .mesh import Surface, trim_points, voxel_surface

#: openSkp stores geometry in inches (1 in = 0.0254 m).
INCHES_PER_METRE = 1.0 / 0.0254

DEFAULT_VOXEL = 0.50
DEFAULT_COLOUR = (86, 196, 132)


class ExportError(RuntimeError):
    pass


def _frame_decoder():
    """The session container is defined in ``pi/``; reuse it, do not fork it."""

    try:
        from piscan_pi.recorder import iter_raw_frames
    except ImportError:  # running from a checkout that is not pip-installed
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "pi"))
        from piscan_pi.recorder import iter_raw_frames
    return iter_raw_frames


def load_points(session_dir: str | os.PathLike[str]) -> np.ndarray:
    """All points of a session, composed into one frame when poses allow it."""

    iter_raw_frames = _frame_decoder()
    directory = Path(session_dir)
    raw = directory / "raw" / "frames.bin"
    if not raw.is_file():
        raise ExportError(f"no raw/frames.bin in {directory}")

    metadata_path = directory / "metadata.json"
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        metadata = {}

    frames_meta = metadata.get("frames") if isinstance(metadata, dict) else {}
    point_frame = frames_meta.get("point_frame") if isinstance(frames_meta, dict) else None

    chunks: list[np.ndarray] = []
    unposed = 0
    for frame in iter_raw_frames(raw, tolerant=True):
        points = np.asarray(frame["points"], dtype=np.float32)
        if len(points) == 0:
            continue
        if point_frame == "sensor":
            pose = frame.get("pose")
            if pose is None:
                unposed += 1
                continue
            px, py, pz, yaw = pose
            cos_yaw = np.cos(yaw)
            sin_yaw = np.sin(yaw)
            x = points[:, 0]
            y = points[:, 1]
            points = np.stack(
                [
                    px + cos_yaw * x - sin_yaw * y,
                    py + sin_yaw * x + cos_yaw * y,
                    pz + points[:, 2],
                ],
                axis=1,
            )
        chunks.append(points)

    if not chunks:
        raise ExportError(
            f"{directory.name}: no usable points"
            + (
                " (sensor-frame session without poses — register it with LIO first)"
                if point_frame == "sensor"
                else ""
            )
        )
    if point_frame == "sensor" and unposed:
        # Partially posed: everything left is stacked at the origin, which would
        # be a lie in the export.
        raise ExportError(
            f"{directory.name}: {unposed} frames have no pose; refusing to export a "
            "partly unregistered scan"
        )

    return np.concatenate(chunks, axis=0)


@dataclass
class ExportResult:
    path: Path
    session: str
    faces: int
    cells: int
    voxel: float
    points: int
    bounds: tuple[float, float, float, float, float, float]
    bytes: int
    seconds: float


def _quad(points: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    return [(x * INCHES_PER_METRE, y * INCHES_PER_METRE, z * INCHES_PER_METRE) for x, y, z in points]


def build_skp(surface: Surface, *, name: str, colour: tuple[int, int, int] = DEFAULT_COLOUR):
    """Return a ``SkpBuilder`` holding *surface* on its own layer."""

    try:
        from openskp import create
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ExportError(
            "openskp is not installed (pip install openskp); it is Mac-only"
        ) from exc

    builder = create()
    material = builder.add_material(name, list(colour), 1.0)
    layer = builder.add_layer(name, color=list(colour))

    for face in surface.faces:
        builder.add_face(_quad(face), material=material, layer=layer)

    return builder


def export_session(
    data_root: str | os.PathLike[str],
    session_dir: str | os.PathLike[str],
    *,
    voxel: float = DEFAULT_VOXEL,
    name: str | None = None,
    out_dir: str | os.PathLike[str] | None = None,
    trim: float = 0.999,
) -> ExportResult:
    """Mesh one session and write it next to its project as a ``.skp``."""

    import time

    started = time.perf_counter()
    session = Path(session_dir).expanduser().resolve()
    root = Path(data_root).expanduser().resolve()

    points = load_points(session)
    points = trim_points(points, quantile=trim)
    surface = voxel_surface(points, size=voxel)

    label = name or session.name
    builder = build_skp(surface, name=f"piScan {label}")
    payload = builder.to_bytes()

    if out_dir is None:
        project = next(
            (parent for parent in session.parents if parent.parent == layout.projects_root(root)),
            None,
        )
        target_dir = (project or session.parent) / layout.EXPORTS_SUBDIR
    else:
        target_dir = Path(out_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    target = target_dir / f"{label}-voxel{int(round(voxel * 100))}.skp"
    descriptor, temporary = tempfile.mkstemp(prefix=".export-", dir=target_dir)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    _record_export(
        target_dir,
        {
            "session": session.name,
            "file": target.name,
            "points": int(len(points)),
            "faces": surface.face_count,
            "cells": surface.cells,
            "voxel_m": voxel,
            "trim_quantile": trim,
            "bounds_m": [round(value, 3) for value in surface.bounds],
            "bytes": len(payload),
            "created_utc": _datetime.datetime.now(_datetime.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "units": "metres (written as inches)",
        },
    )

    return ExportResult(
        path=target,
        session=session.name,
        faces=surface.face_count,
        cells=surface.cells,
        voxel=voxel,
        points=int(len(points)),
        bounds=surface.bounds,
        bytes=len(payload),
        seconds=time.perf_counter() - started,
    )


def _record_export(target_dir: Path, entry: dict) -> None:
    index_path = target_dir / "index.json"
    try:
        document = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            document = {}
    except (OSError, ValueError):
        document = {}

    exports = document.get("exports")
    if not isinstance(exports, list):
        exports = []
    exports = [item for item in exports if item.get("file") != entry["file"]]
    exports.append(entry)
    document = {"schema_version": 1, "exports": exports}

    descriptor, temporary = tempfile.mkstemp(prefix=".index-", dir=target_dir)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
        os.replace(temporary, index_path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
