"""Merge multiple registered scan maps in one project into one derived session.

Each Point-LIO derived session is a registered point cloud in its own
gravity-aligned world frame: Z is up, but the origin is the start of that scan
and yaw is arbitrary relative to other scans.  This module aligns those clouds
rigidly (yaw about Z + XYZ translation, no scale) by:

1. coarse 2D occupancy cross-correlation (FFT) over yaw and XY translation,
2. a 3D nearest-neighbour Z-offset scan for the best FFT candidates,
3. local Nelder-Mead refinement of yaw/X/Y/Z on a deterministic point sample,

and writes a normal derived session (``raw/frames.bin`` + metadata/manifest)
named ``Merged scans`` with ``frames.map_source = "merged-registered"``.  The
source captures and individual registered sessions are never modified.

The merge is a geometric map-to-map fit, not loop closure or multi-scan bundle
adjustment; the report records every transform and both directions' overlap so
a weak fit is visible and is not silently presented as a good merge.
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import math
import os
import shutil
import struct
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
from scipy.optimize import minimize
from scipy.signal import fftconvolve
from scipy.spatial import cKDTree

from . import contracts, layout, manifest
from .lio import RAW_MAGIC, RAW_VERSION

MERGED_NAME = "Merged scans"
MERGED_MAP_SOURCE = "merged-registered"
MERGE_REPORT_RELPATH = "processed/merge/report.json"
ALGORITHM_VERSION = 1
METHOD = "2D FFT map correlation + 3D nearest-neighbour refinement (rigid yaw/Z translation)"

#: Both directions must overlap at least this much within 25 cm for a pair to
#: be accepted. Requiring both directions rejects dense small clouds dropped
#: onto an unrelated larger cloud.
MIN_FORWARD_025 = 0.30
MIN_BACKWARD_025 = 0.15

_COARSE_RES = 0.5
_YAW_STEP_DEG = 3.0
_MAX_COARSE_CANDIDATES = 18
_SCORE_RADIUS = 0.25


class MergeError(RuntimeError):
    pass


def _utc_now() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _read_json(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _atomic_write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _metadata(session: Path) -> dict:
    return _read_json(session / "metadata.json")


def _project_sessions(project: Path) -> list[Path]:
    scans = project / layout.SCANS_SUBDIR
    if not scans.is_dir():
        return []
    return sorted(
        (
            entry
            for entry in scans.iterdir()
            if entry.is_dir()
            and not entry.name.startswith(".")
            and (entry / "metadata.json").is_file()
        ),
        key=lambda item: item.name,
    )


def _source_row(session: Path) -> dict | None:
    metadata = _metadata(session)
    frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
    map_source = frames.get("map_source")
    if not map_source or map_source == MERGED_MAP_SOURCE:
        return None
    if metadata.get("status") not in (None, "complete"):
        return None
    if not (session / "raw" / "frames.bin").is_file():
        return None
    raw_files = metadata.get("raw_files") if isinstance(metadata.get("raw_files"), list) else []
    raw_sha = None
    for item in raw_files:
        if isinstance(item, dict) and item.get("path") == "raw/frames.bin":
            raw_sha = item.get("sha256")
            break
    return {
        "folder": session.name,
        "path": session,
        "session_id": metadata.get("session_id"),
        "name": metadata.get("name") or session.name,
        "point_count": metadata.get("point_count"),
        "created_utc": metadata.get("created_utc"),
        "linked_session_ids": metadata.get("linked_session_ids") or [],
        "raw_sha256": raw_sha,
        "map_source": map_source,
        "metadata": metadata,
    }


def _eligible_sources(project: Path) -> list[dict]:
    project_doc = _read_json(project / layout.PROJECT_FILE) or {}
    anchor = project_doc.get("anchor_session_id")
    rows = []
    for session in _project_sessions(project):
        row = _source_row(session)
        if row is not None:
            rows.append(row)

    def anchor_first(row: dict) -> tuple:
        linked = row.get("linked_session_ids") or []
        is_anchor = bool(anchor and anchor in linked)
        return (
            0 if is_anchor else 1,
            str(row.get("created_utc") or ""),
            row["folder"],
        )

    rows.sort(key=anchor_first)
    return rows


def _signature(sources: list[dict]) -> list[dict]:
    return [
        {
            "folder": row["folder"],
            "session_id": row["session_id"],
            "point_count": row["point_count"],
            "raw_sha256": row["raw_sha256"],
        }
        for row in sources
    ]


def _merged_session_dir(project: Path) -> tuple[Path, str, str]:
    project_doc = _read_json(project / layout.PROJECT_FILE) or {}
    site_id = project_doc.get("site_id")
    if not site_id:
        for row in _eligible_sources(project):
            site_id = (row.get("metadata") or {}).get("site_id")
            if site_id:
                break
    site_key = str(site_id or project.name)
    session_id = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"piscan:{site_key}:merged-registered")
    )
    folder = layout.session_folder_name(MERGED_NAME, session_id)
    return project / layout.SCANS_SUBDIR / folder, session_id, folder


def _transform_points(points: np.ndarray, transform: dict) -> np.ndarray:
    yaw = math.radians(float(transform.get("yaw_deg") or 0.0))
    cos_yaw = math.cos(yaw)
    sin_yaw = math.sin(yaw)
    x = points[:, 0] * cos_yaw - points[:, 1] * sin_yaw + float(transform.get("tx") or 0.0)
    y = points[:, 0] * sin_yaw + points[:, 1] * cos_yaw + float(transform.get("ty") or 0.0)
    z = points[:, 2] + float(transform.get("dz") or 0.0)
    return np.column_stack([x, y, z]).astype(np.float32, copy=False)


def _compose(outer: dict, inner: dict) -> dict:
    """Return outer(inner(point)) for two yaw/Z translations."""

    outer_yaw = float(outer.get("yaw_deg") or 0.0)
    inner_yaw = float(inner.get("yaw_deg") or 0.0)
    yaw = (outer_yaw + inner_yaw) % 360.0
    radians = math.radians(outer_yaw)
    cos_yaw = math.cos(radians)
    sin_yaw = math.sin(radians)
    ix = float(inner.get("tx") or 0.0)
    iy = float(inner.get("ty") or 0.0)
    return {
        "yaw_deg": yaw,
        "tx": cos_yaw * ix - sin_yaw * iy + float(outer.get("tx") or 0.0),
        "ty": sin_yaw * ix + cos_yaw * iy + float(outer.get("ty") or 0.0),
        "dz": float(inner.get("dz") or 0.0) + float(outer.get("dz") or 0.0),
    }


def _inverse_transform(points: np.ndarray, transform: dict) -> np.ndarray:
    yaw = math.radians(-float(transform.get("yaw_deg") or 0.0))
    cos_yaw = math.cos(yaw)
    sin_yaw = math.sin(yaw)
    tx = float(transform.get("tx") or 0.0)
    ty = float(transform.get("ty") or 0.0)
    dz = float(transform.get("dz") or 0.0)
    x = points[:, 0] - tx
    y = points[:, 1] - ty
    z = points[:, 2] - dz
    return np.column_stack(
        [x * cos_yaw - y * sin_yaw, x * sin_yaw + y * cos_yaw, z]
    )


def _load_map_points(session: Path) -> np.ndarray:
    from .skp_export import load_points

    points = np.asarray(load_points(session), dtype=np.float64)
    if points.ndim != 2 or points.shape[1] != 3:
        raise MergeError(f"{session.name}: point cloud is not (N, 3)")
    points = points[np.all(np.isfinite(points), axis=1)]
    if len(points) < 100:
        raise MergeError(f"{session.name}: too few finite points ({len(points)})")
    return points


def _finite_cap(points: np.ndarray, maximum: int, seed: int) -> np.ndarray:
    if len(points) <= maximum:
        return points
    rng = np.random.default_rng(seed)
    return points[rng.choice(len(points), maximum, replace=False)]


def _overlap_metrics(distance: np.ndarray) -> dict:
    return {
        "median_m": round(float(np.median(distance)), 4),
        "frac_010": round(float(np.mean(distance <= 0.10)), 4),
        "frac_020": round(float(np.mean(distance <= 0.20)), 4),
        "frac_025": round(float(np.mean(distance <= 0.25)), 4),
        "frac_030": round(float(np.mean(distance <= 0.30)), 4),
        "frac_050": round(float(np.mean(distance <= 0.50)), 4),
    }


def register_maps(source: np.ndarray, target: np.ndarray) -> dict:
    """Find the rigid Z-up transform mapping *source* points into *target*."""

    started = time.time()
    source = np.asarray(source, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    if len(source) < 100 or len(target) < 100:
        return {"ok": False, "error": "not enough points", "quality": {}}

    target_for_tree = _finite_cap(target, 450_000, 11)
    target_tree = cKDTree(target_for_tree)
    source_for_tree = _finite_cap(source, 450_000, 12)
    source_tree = cKDTree(source_for_tree)

    # -- coarse 2D occupancy correlation -----------------------------------
    tmin = target.min(axis=0)
    tmax = target.max(axis=0)
    extent = max(float(tmax[0] - tmin[0]), float(tmax[1] - tmin[1]))
    margin = max(10.0, 0.45 * extent)
    xmin = float(tmin[0] - margin)
    ymin = float(tmin[1] - margin)
    xmax = float(tmax[0] + margin)
    ymax = float(tmax[1] + margin)
    res = max(_COARSE_RES, max(xmax - xmin, ymax - ymin) / 320.0)
    width = int(math.ceil((xmax - xmin) / res))
    height = int(math.ceil((ymax - ymin) / res))

    def raster(points: np.ndarray, weighted: bool) -> np.ndarray:
        xs = np.floor((points[:, 0] - xmin) / res).astype(np.int64)
        ys = np.floor((points[:, 1] - ymin) / res).astype(np.int64)
        keep = (xs >= 0) & (xs < width) & (ys >= 0) & (ys < height)
        counts = np.zeros((height, width), dtype=np.float32)
        np.add.at(counts, (ys[keep], xs[keep]), 1)
        if weighted:
            return np.clip(np.log1p(counts) / math.log(4.0), 0, 1)
        return (counts > 0).astype(np.float32)

    target_grid = raster(target, True)
    target_occupied = max(1, int((target_grid > 0).sum()))
    source_fft = _finite_cap(source, 90_000, 13)
    candidates: list[tuple[float, float, float, float]] = []
    for yaw_deg in np.arange(0.0, 360.0, _YAW_STEP_DEG):
        angle = math.radians(float(yaw_deg))
        cos_yaw = math.cos(angle)
        sin_yaw = math.sin(angle)
        rotated_x = source_fft[:, 0] * cos_yaw - source_fft[:, 1] * sin_yaw
        rotated_y = source_fft[:, 0] * sin_yaw + source_fft[:, 1] * cos_yaw
        xs = np.floor((rotated_x - xmin) / res).astype(np.int64)
        ys = np.floor((rotated_y - ymin) / res).astype(np.int64)
        keep = (xs >= 0) & (xs < width) & (ys >= 0) & (ys < height)
        source_grid = np.zeros((height, width), dtype=np.float32)
        source_grid[ys[keep], xs[keep]] = 1.0
        occupied = float(source_grid.sum())
        if occupied <= 0:
            continue
        correlation = fftconvolve(target_grid, source_grid[::-1, ::-1], mode="full")
        py, px = np.unravel_index(int(np.argmax(correlation)), correlation.shape)
        score = float(correlation[py, px]) / math.sqrt(target_occupied * occupied)
        tx = float((px - (width - 1)) * res)
        ty = float((py - (height - 1)) * res)
        candidates.append((score, float(yaw_deg), tx, ty))
    candidates.sort(reverse=True)
    if not candidates:
        return {"ok": False, "error": "empty correlation grid", "quality": {}}

    # -- evaluate the best coarse hypotheses in 3D --------------------------
    rng = np.random.default_rng(20261218)
    evaluation = source[rng.choice(len(source), min(1500, len(source)), replace=False)]
    z_median_delta = float(np.median(target[:, 2]) - np.median(source[:, 2]))
    z_span = max(float(np.ptp(target[:, 2])), float(np.ptp(source[:, 2])))
    z_half = max(4.0, 0.30 * z_span)
    dz_values = np.arange(z_median_delta - z_half, z_median_delta + z_half + 1e-9, 0.25)

    evaluated = []
    for score2d, yaw_deg, tx, ty in candidates[:_MAX_COARSE_CANDIDATES]:
        angle = math.radians(yaw_deg)
        cos_yaw = math.cos(angle)
        sin_yaw = math.sin(angle)
        xy = np.column_stack(
            [
                evaluation[:, 0] * cos_yaw - evaluation[:, 1] * sin_yaw + tx,
                evaluation[:, 0] * sin_yaw + evaluation[:, 1] * cos_yaw + ty,
            ]
        )
        best = None
        for dz in dz_values:
            points = np.column_stack([xy, evaluation[:, 2] + dz])
            distance, _ = target_tree.query(points, workers=-1)
            score = float(
                np.mean(distance <= 0.25) + 0.5 * np.mean(distance <= 0.50)
            )
            if best is None or score > best[0]:
                best = (
                    score,
                    float(dz),
                    float(np.mean(distance <= 0.25)),
                    float(np.median(distance)),
                )
        if best is not None:
            evaluated.append((best[0], yaw_deg, tx, ty, best[1], best[3], score2d))
    evaluated.sort(reverse=True)
    if not evaluated:
        return {"ok": False, "error": "no 3D hypotheses evaluated", "quality": {}}
    best = evaluated[0]
    coarse = {
        "yaw_deg": best[1],
        "tx": best[2],
        "ty": best[3],
        "dz": best[4],
        "score_2d": round(float(best[6]), 4),
        "median_m": round(float(best[5]), 4),
    }

    # -- local refinement (Nelder-Mead) ------------------------------------
    refine_sample = source[
        rng.choice(len(source), min(3000, len(source)), replace=False)
    ]

    def objective(params: np.ndarray) -> float:
        yaw_deg, tx, ty, dz = (float(value) for value in params)
        angle = math.radians(yaw_deg)
        cos_yaw = math.cos(angle)
        sin_yaw = math.sin(angle)
        points = np.column_stack(
            [
                refine_sample[:, 0] * cos_yaw - refine_sample[:, 1] * sin_yaw + tx,
                refine_sample[:, 0] * sin_yaw + refine_sample[:, 1] * cos_yaw + ty,
                refine_sample[:, 2] + dz,
            ]
        )
        distance, _ = target_tree.query(points, workers=-1)
        return -float(np.mean(np.exp(-((distance / _SCORE_RADIUS) ** 2))))

    initial = np.array([best[1], best[2], best[3], best[4]], dtype=np.float64)
    simplex = np.vstack(
        [
            initial,
            initial + np.array([2.0, 0.0, 0.0, 0.0]),
            initial + np.array([0.0, 0.5, 0.0, 0.0]),
            initial + np.array([0.0, 0.0, 0.5, 0.0]),
            initial + np.array([0.0, 0.0, 0.0, 0.5]),
        ]
    )
    optimized = minimize(
        objective,
        initial,
        method="Nelder-Mead",
        options={
            "initial_simplex": simplex,
            "xatol": 0.01,
            "fatol": 1e-4,
            "maxiter": 250,
        },
    )
    params = optimized.x if optimized.success or np.all(np.isfinite(optimized.x)) else initial
    transform = {
        "yaw_deg": round(float(params[0]) % 360.0, 4),
        "tx": round(float(params[1]), 4),
        "ty": round(float(params[2]), 4),
        "dz": round(float(params[3]), 4),
    }

    # -- final quality, measured in both directions -------------------------
    forward_sample = source[
        rng.choice(len(source), min(4000, len(source)), replace=False)
    ]
    forward_points = _transform_points(forward_sample, transform)
    forward_distance, _ = target_tree.query(forward_points, workers=-1)
    backward_sample = target[
        rng.choice(len(target), min(4000, len(target)), replace=False)
    ]
    backward_source = _inverse_transform(backward_sample, transform)
    backward_distance, _ = source_tree.query(backward_source, workers=-1)
    forward = _overlap_metrics(forward_distance)
    backward = _overlap_metrics(backward_distance)
    combined = 0.5 * (forward["frac_025"] + backward["frac_025"])
    valid = (
        forward["frac_025"] >= MIN_FORWARD_025
        and backward["frac_025"] >= MIN_BACKWARD_025
    )
    quality = {
        "valid": bool(valid),
        "combined_frac_025": round(combined, 4),
        "forward": forward,
        "backward": backward,
    }
    return {
        "ok": bool(valid),
        "transform": transform,
        "quality": quality,
        "coarse": coarse,
        "refinement_iterations": int(getattr(optimized, "nit", 0)),
        "seconds": round(time.time() - started, 2),
    }


def _write_merged_session(
    project: Path,
    *,
    placed: list[dict],
    sources: list[dict],
    unplaced: list[dict],
    source_signature: list[dict],
    contracts_root: str | os.PathLike[str] | None,
    report_relpath: str,
) -> tuple[Path, dict, int]:
    project_doc = _read_json(project / layout.PROJECT_FILE) or {}
    final_dir, session_id, folder = _merged_session_dir(project)
    scans_dir = project / layout.SCANS_SUBDIR
    scans_dir.mkdir(parents=True, exist_ok=True)
    if final_dir.exists():
        old_metadata = _metadata(final_dir)
        old_frames = old_metadata.get("frames") if isinstance(old_metadata.get("frames"), dict) else {}
        if old_frames.get("map_source") != MERGED_MAP_SOURCE or old_metadata.get("session_id") != session_id:
            raise MergeError(
                f"refusing to replace {final_dir}: it is not this project's generated merged session"
            )

    now = _utc_now()
    anchors = [row for row in placed if row.get("is_anchor")]
    anchor_meta = anchors[0]["metadata"] if anchors else placed[0]["metadata"]
    started_values = [
        str((row.get("metadata") or {}).get("started_utc"))
        for row in placed
        if (row.get("metadata") or {}).get("started_utc")
    ]
    ended_values = [
        str((row.get("metadata") or {}).get("ended_utc"))
        for row in placed
        if (row.get("metadata") or {}).get("ended_utc")
    ]
    starts = [
        int(((row.get("metadata") or {}).get("timebase") or {}).get("sensor_start_ns") or 0)
        for row in placed
    ]
    ends = [
        int(((row.get("metadata") or {}).get("timebase") or {}).get("sensor_end_ns") or 0)
        for row in placed
    ]
    sensor_start = min((value for value in starts if value), default=0)
    sensor_end = max((value for value in ends if value), default=0)
    frame_ts = sensor_start or 0

    chunks = []
    total = 0
    for row in placed:
        points = _transform_points(row["points"], row["transform"])
        chunks.append(points)
        total += int(len(points))
    merged_points = (
        np.concatenate(chunks, axis=0).astype("<f4", copy=False)
        if chunks
        else np.zeros((0, 3), dtype="<f4")
    )

    staging = Path(tempfile.mkdtemp(prefix=f".{folder}.", dir=scans_dir))
    try:
        raw_dir = staging / "raw"
        raw_dir.mkdir(parents=True)
        raw_path = raw_dir / "frames.bin"
        digest = hashlib.sha256()
        with raw_path.open("wb") as handle:
            header = RAW_MAGIC + struct.pack("<I", RAW_VERSION)
            handle.write(header)
            digest.update(header)
            frame_header = struct.pack("<QI", frame_ts, total)
            handle.write(frame_header)
            digest.update(frame_header)
            chunk = 250_000
            for start in range(0, total, chunk):
                data = merged_points[start : start + chunk].tobytes()
                handle.write(data)
                digest.update(data)
            handle.write(b"\x00")
            digest.update(b"\x00")
            handle.flush()
            os.fsync(handle.fileno())
        raw_sha = digest.hexdigest()
        raw_bytes = raw_path.stat().st_size

        scan_type = project_doc.get("scan_type") or anchor_meta.get("scan_type")
        linked_ids = [
            str(row["session_id"])
            for row in placed
            if isinstance(row.get("session_id"), str) and row["session_id"]
        ]
        source_entries = []
        for row in placed:
            source_entries.append(
                {
                    "folder": row["folder"],
                    "name": row["name"],
                    "session_id": row["session_id"],
                    "point_count": row["point_count"],
                    "is_anchor": bool(row.get("is_anchor")),
                    "transform": row["transform"],
                    "quality": row.get("registration_quality") or {},
                }
            )
        metadata = {
            "schema_version": 1,
            "session_id": session_id,
            "site_id": project_doc.get("site_id") or anchor_meta.get("site_id"),
            "name": MERGED_NAME,
            "created_utc": now,
            "started_utc": min(started_values) if started_values else now,
            "ended_utc": max(ended_values) if ended_values else now,
            "linked_session_ids": linked_ids,
            "source": "replay",
            **({"scan_type": scan_type} if scan_type else {}),
            "device": {
                "model": "merged-maps",
                "source_scans": len(placed),
            },
            "firmware": None,
            "driver_version": f"piscan-merge/{ALGORITHM_VERSION}",
            "calibration": {
                "note": "derived merged registered map; source sessions are untouched",
                "merge": {
                    "algorithm_version": ALGORITHM_VERSION,
                    "method": METHOD,
                    "source_count": len(sources),
                    "placed_count": len(placed),
                    "unplaced_folders": [row["folder"] for row in unplaced],
                    "anchor_folder": anchors[0]["folder"] if anchors else placed[0]["folder"],
                    "report": report_relpath,
                    "source_signature": source_signature,
                    "sources": source_entries,
                },
            },
            "frames": {
                "map": "map",
                "sensor": "lidar",
                "imu": "imu",
                "raw": "raw/frames.bin",
                "layout": "piscan-frames-v1",
                "frame_count": 1,
                "map_source": MERGED_MAP_SOURCE,
                "registered_by": "piScan multi-scan merge",
                "merged_source_count": len(placed),
                "registration_report": report_relpath,
            },
            "units": "m",
            "timebase": {
                "sensor_clock": "lidar_epoch_ns",
                "host_clock": "utc",
                "sensor_start_ns": sensor_start,
                "sensor_end_ns": sensor_end,
            },
            "point_count": total,
            "imu_count": 0,
            "packet_gaps": 0,
            "status": "complete",
            "raw_format": "piscan-frames-v1",
            "raw_files": [
                {
                    "path": "raw/frames.bin",
                    "sha256": raw_sha,
                    "bytes": raw_bytes,
                    "content_type": "application/octet-stream",
                }
            ],
        }
        errors = contracts.validate("metadata", metadata, contracts_root)
        if errors:
            raise MergeError("merged session metadata is invalid: " + "; ".join(errors[:4]))
        metadata_text = json.dumps(metadata, indent=2) + "\n"
        (staging / "metadata.json").write_text(metadata_text, encoding="utf-8")
        lines = [
            f"# {MERGED_NAME}",
            "",
            f"Derived by piScan from {len(placed)} registered scan map(s) in this project.",
            f"Method: {METHOD}.",
            f"Anchor frame: `{metadata['calibration']['merge']['anchor_folder']}`.",
            "",
            "Sources (transform maps source coordinates into the merged frame):",
        ]
        for entry in source_entries:
            transform = entry["transform"]
            lines.append(
                f"- `{entry['folder']}` ({entry['point_count']} pts): "
                f"yaw {transform['yaw_deg']:.2f}°, "
                f"t ({transform['tx']:.2f}, {transform['ty']:.2f}, {transform['dz']:.2f}) m"
            )
        if unplaced:
            lines.append("")
            lines.append("Not placed (insufficient map overlap):")
            for row in unplaced:
                lines.append(f"- `{row['folder']}`: {row.get('error') or 'no confident alignment'}")
        lines.extend(
            [
                "",
                "This is a rigid geometric map merge, not loop closure or global bundle adjustment.",
                f"Registration report: {report_relpath}",
                "The original capture sessions stay untouched.",
                "",
            ]
        )
        (staging / "notes.md").write_text("\n".join(lines), encoding="utf-8")
        meta_sha = hashlib.sha256(metadata_text.encode("utf-8")).hexdigest()
        (staging / "manifest.sha256").write_text(
            manifest.render({"metadata.json": meta_sha, "raw/frames.bin": raw_sha}),
            encoding="utf-8",
        )
        (staging / "COMPLETE").write_text("", encoding="utf-8")
        if final_dir.exists():
            shutil.rmtree(final_dir)
        os.replace(staging, final_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final_dir, metadata, total


def auto_merge_project(
    project_dir: str | os.PathLike[str],
    *,
    contracts_root: str | os.PathLike[str] | None = None,
    force: bool = False,
) -> dict:
    """Create/update the project's ``Merged scans`` session when >=2 maps exist.

    Returns a small status dict; raises only for programming errors, not for
    ordinary registration failures (those are written to the merge report).
    """

    project = Path(project_dir).expanduser().resolve()
    project_doc = _read_json(project / layout.PROJECT_FILE)
    if not isinstance(project_doc, dict):
        return {"status": "skipped", "reason": "no_project", "project": project.name}
    sources = _eligible_sources(project)
    if len(sources) < 2:
        return {
            "status": "skipped",
            "reason": "single_registered_scan",
            "project": project.name,
            "registered_sources": len(sources),
        }
    signature = _signature(sources)
    final_dir, session_id, folder = _merged_session_dir(project)
    report_path = project / MERGE_REPORT_RELPATH
    existing_meta = _metadata(final_dir) if final_dir.is_dir() else {}
    existing_calibration = (
        existing_meta.get("calibration") if isinstance(existing_meta.get("calibration"), dict) else {}
    )
    existing_merge = (
        existing_calibration.get("merge")
        if isinstance(existing_calibration.get("merge"), dict)
        else {}
    )
    if (
        not force
        and (final_dir / "COMPLETE").is_file()
        and (final_dir / "raw" / "frames.bin").is_file()
        and existing_merge.get("source_signature") == signature
        and existing_merge.get("algorithm_version") == ALGORITHM_VERSION
        and report_path.is_file()
    ):
        return {
            "status": "skipped",
            "reason": "up_to_date",
            "project": project.name,
            "session": folder,
        }
    previous_report = _read_json(report_path)
    if (
        not force
        and previous_report.get("status") == "failed"
        and previous_report.get("source_signature") == signature
        and previous_report.get("algorithm_version") == ALGORITHM_VERSION
    ):
        return {
            "status": "skipped",
            "reason": "previous_merge_failure",
            "project": project.name,
            "error": previous_report.get("error"),
        }

    loaded: list[dict] = []
    unplaced: list[dict] = []
    warnings: list[str] = []
    for row in sources:
        try:
            points = _load_map_points(row["path"])
        except Exception as exc:  # noqa: BLE001 - keep the other scans mergeable
            item = {key: row.get(key) for key in ("folder", "name", "session_id", "point_count")}
            item["error"] = f"cannot read map points: {exc}"
            unplaced.append(item)
            continue
        loaded.append({**row, "points": points})

    if len(loaded) < 2:
        outcome = {
            "status": "failed",
            "project": project.name,
            "error": "fewer than two registered scans could be read",
            "source_count": len(sources),
            "placed_count": 0,
        }
        _atomic_write_json(
            report_path,
            {
                "schema_version": 1,
                "generated_utc": _utc_now(),
                "status": "failed",
                "algorithm_version": ALGORITHM_VERSION,
                "method": METHOD,
                "error": outcome["error"],
                "source_count": len(sources),
                "placed_count": 0,
                "source_signature": signature,
                "sources": [],
            },
        )
        return outcome

    anchor = loaded[0]
    anchor["transform"] = {"yaw_deg": 0.0, "tx": 0.0, "ty": 0.0, "dz": 0.0}
    anchor["registration_quality"] = {
        "role": "anchor",
        "valid": True,
        "combined_frac_025": 1.0,
        "forward": {},
        "backward": {},
    }
    anchor["is_anchor"] = True
    placed = [anchor]
    pair_results: list[dict] = []
    for row in loaded[1:]:
        best = None
        attempts = []
        for target in placed:
            result = register_maps(row["points"], target["points"])
            quality = result.get("quality") or {}
            attempts.append(
                {
                    "target": target["folder"],
                    "ok": bool(result.get("ok")),
                    "transform_to_target": result.get("transform"),
                    "quality": quality,
                    "error": result.get("error"),
                }
            )
            if not result.get("ok"):
                continue
            combined = float(quality.get("combined_frac_025") or 0.0)
            if best is None or combined > best[0]:
                best = (combined, target, result)
        pair_results.append(
            {
                "source": row["folder"],
                "attempts": attempts,
                "chosen_target": best[1]["folder"] if best else None,
            }
        )
        if best is None:
            item = {key: row.get(key) for key in ("folder", "name", "session_id", "point_count")}
            item["error"] = "no confident map overlap with an already placed scan"
            unplaced.append(item)
            warnings.append(f"{row['folder']}: not placed (no confident overlap)")
            continue
        combined, target, result = best
        transform_to_merged = _compose(target["transform"], result["transform"])
        placed.append(
            {
                **row,
                "transform": transform_to_merged,
                "registration_quality": result.get("quality") or {},
                "registration_via": target["folder"],
                "registration_to_target": result.get("transform"),
                "coarse": result.get("coarse"),
                "is_anchor": False,
            }
        )

    now = _utc_now()
    if len(placed) < 2:
        outcome = {
            "status": "failed",
            "project": project.name,
            "error": "no additional scan could be aligned confidently to the anchor map",
            "source_count": len(sources),
            "placed_count": len(placed),
            "unplaced": [row["folder"] for row in unplaced],
        }
        _atomic_write_json(
            report_path,
            {
                "schema_version": 1,
                "generated_utc": now,
                "status": "failed",
                "algorithm_version": ALGORITHM_VERSION,
                "method": METHOD,
                "error": outcome["error"],
                "anchor_folder": anchor["folder"],
                "source_count": len(sources),
                "placed_count": len(placed),
                "source_signature": signature,
                "sources": [],
                "unplaced": [row["folder"] for row in unplaced],
                "pair_attempts": pair_results,
            },
        )
        return outcome

    try:
        merged_dir, merged_metadata, total_points = _write_merged_session(
            project,
            placed=placed,
            sources=sources,
            unplaced=unplaced,
            source_signature=signature,
            contracts_root=contracts_root,
            report_relpath=MERGE_REPORT_RELPATH,
        )
    except Exception as exc:  # noqa: BLE001
        outcome = {
            "status": "failed",
            "project": project.name,
            "error": str(exc),
            "source_count": len(sources),
            "placed_count": len(placed),
        }
        _atomic_write_json(
            report_path,
            {
                "schema_version": 1,
                "generated_utc": now,
                "status": "failed",
                "algorithm_version": ALGORITHM_VERSION,
                "method": METHOD,
                "error": str(exc),
                "source_count": len(sources),
                "placed_count": len(placed),
                "source_signature": signature,
            },
        )
        return outcome

    report_sources = []
    for row in placed:
        report_sources.append(
            {
                "folder": row["folder"],
                "name": row.get("name"),
                "session_id": row.get("session_id"),
                "point_count": row.get("point_count"),
                "placed": True,
                "is_anchor": bool(row.get("is_anchor")),
                "transform": row["transform"],
                "via": row.get("registration_via"),
                "quality": row.get("registration_quality") or {},
            }
        )
    for row in unplaced:
        report_sources.append(
            {
                "folder": row.get("folder"),
                "name": row.get("name"),
                "session_id": row.get("session_id"),
                "point_count": row.get("point_count"),
                "placed": False,
                "error": row.get("error"),
            }
        )
    status = "merged" if not unplaced else "partial"
    report = {
        "schema_version": 1,
        "generated_utc": now,
        "status": status,
        "algorithm_version": ALGORITHM_VERSION,
        "method": METHOD,
        "anchor_folder": anchor["folder"],
        "point_count": total_points,
        "source_count": len(sources),
        "placed_count": len(placed),
        "merged_session": {
            "folder": merged_dir.name,
            "session_id": merged_metadata.get("session_id"),
            "point_count": total_points,
        },
        "sources": report_sources,
        "unplaced": [row.get("folder") for row in unplaced],
        "warnings": warnings,
        "pair_attempts": pair_results,
    }
    _atomic_write_json(report_path, report)
    outcome = {
        "status": "merged",
        "project": project.name,
        "session": merged_dir.name,
        "session_id": session_id,
        "point_count": total_points,
        "source_count": len(sources),
        "placed_count": len(placed),
        "partial": bool(unplaced),
        "unplaced": [row["folder"] for row in unplaced],
        "warnings": warnings,
    }
    if unplaced:
        outcome["warning"] = "some registered scans could not be aligned"
    return outcome
