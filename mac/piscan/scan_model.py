"""Read-only Three.js geometry for one registered scan, in Z-up metres."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from scipy.spatial import cKDTree

from . import layout
from .scan_surface import reconstruct_surface
from .skp_export import (
    SURFACE_REVISION, _exterior, _surface_stamp, _read_metadata, is_registered, load_points,
)
from .stems import context_faces, find_stems
from .terrain import fit_terrain, heights_at, meet_grade, route_files
from .merge import _transform_points

MAX_FACES = 420_000
MAX_RETURNS = 1_500_000
_BUILD = Lock()


def _profiles(session, stamp):
    """Reuse exact fitted rings only when they refer to this map revision."""
    index = _read_metadata(session.parent.parent / layout.EXPORTS_SUBDIR / "index.json")
    records = index.get("exports")
    for item in records if isinstance(records, list) else []:
        if (not isinstance(item, dict) or item.get("session") != session.name
                or item.get("surface_revision") != SURFACE_REVISION
                or item.get("source_stamp") != [list(s) for s in stamp]):
            continue
        try:
            stats = item["stats"]
            stems = []
            for name, rings in stats["trunks"].items():
                stem = np.asarray(rings, dtype=float)
                if name in stats["base_extensions_m"]:
                    stem = stem[1:]
                if (stem.ndim != 2 or stem.shape[1] != 4 or len(stem) < 2
                        or not np.isfinite(stem).all() or np.any(stem[:, 3] <= 0)
                        or np.any(np.diff(stem[:, 0]) <= 0)):
                    return None
                stems.append(stem)
            if len(stems) == stats["tree_count"]:
                return stems
        except (AttributeError, KeyError, ValueError, TypeError):
            pass
    return None


def _pack(meta, arrays):
    """Length-prefixed JSON padded to four bytes, then packed XYZ and indices."""
    meta["sizes"] = [int(a.size) for a in arrays]
    header = json.dumps(meta, allow_nan=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    chunks = [b"PSM1", len(header).to_bytes(4, "little"), header]
    for a in arrays:
        chunks.append(a.astype("<u4" if a.dtype.kind in "iu" else "<f4", copy=False).tobytes())
    return b"".join(chunks)


def _tracks(session):
    """Read each available track in the selected map frame, even a single fix."""
    tracks, sources = [], []
    for path, transform in route_files(session):
        try:
            with path.open(encoding="utf-8") as stream:
                next(stream, None)
                rows = [line for line in stream if line.strip()]
            if not rows:
                continue
            xyz = np.loadtxt(rows, delimiter=",", usecols=(1,2,3), ndmin=2)
            if transform:
                xyz = _transform_points(xyz, transform).astype(float)
            xyz = xyz[np.isfinite(xyz).all(axis=1)]
        except (OSError, ValueError, TypeError, AttributeError, IndexError):
            continue
        if len(xyz):
            tracks.append(xyz)
            sources.append(path.parent.name)
    return tracks, sources


def _route(track, ground, name):
    """Suppress stationary jitter. No connecting line across a tracking gap."""
    center = np.median(track, axis=0)
    still = np.quantile(np.linalg.norm(track[:, :2]-center[:2], axis=1), .95) < .35
    if still:
        xyzt = center[None, :].copy()
    else:
        keep = [0]
        for i, p in enumerate(track):
            if np.linalg.norm(p[:2]-track[keep[-1], :2]) >= .12:
                keep.append(i)
        xyzt = track[keep].copy()
    on_grade = False
    if ground is not None and len(xyzt) <= 10000:
        levels = heights_at(ground, xyzt[:, :2])
        if np.isfinite(levels).all():
            xyzt[:, 2] = levels + (.14 if still else .085)
            on_grade = True
    jumps = np.flatnonzero(np.linalg.norm(np.diff(xyzt, axis=0), axis=1) > 2.) + 1
    return dict(source=name, stationary=bool(still), ground=on_grade,
                segments=[seg.round(4).tolist() for seg in np.split(xyzt,jumps)])


def _geometry(points, *, exterior, routes=(), sources=(), stems=None):
    """Keep the dense scan mesh and unmeshed details independent of analytic solids."""
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 7:
        raise ValueError("insufficient finite returns")
    if stems is None:
        stems = find_stems(points) if exterior else []
    ground = fit_terrain(points, routes, stems) if exterior else None
    trees = meet_grade(stems, ground)
    empty = np.empty((0,3))
    empty_idx = np.empty((0,3), dtype=np.uint32)
    try:
        vertices, faces, spacing = reconstruct_surface(points, max_faces=MAX_FACES, min_spacing=.06)
    except ValueError:
        # Sparse maps can still be inspected as measured returns.
        vertices, faces, spacing = empty, empty_idx, 0.
    if len(faces):
        faces = context_faces(vertices, faces, stems, spacing)
        used, ix = np.unique(faces.ravel(), return_inverse=True)
        vertices, faces = vertices[used], ix.reshape(-1,3)
    sample = points
    if len(points) > MAX_RETURNS:
        sample = points[np.linspace(0, len(points)-1, MAX_RETURNS, dtype=int)]
    # Scatter that could not be meshed (small branches, fences, distant
    # edges) retains its measured position. Do not paint over fitted bark.
    detail = np.arange(len(sample), dtype=np.uint32)
    if len(vertices):
        d = cKDTree(vertices).query(sample, distance_upper_bound=.17)[0]
        detail = detail[d > min(.155, max(.06, 1.08*spacing))]
    if len(detail) and trees:
        detail = context_faces(sample, detail[:, None],trees,.065)[:,0]
    paths = [_route(track,ground,name) for track,name in zip(routes,sources)]
    meta = dict(paths=paths, points=len(points), step=float(spacing), trees=[t.tolist() for t in trees],
                heights=[float(points[:,2].min()),float(points[:,2].max())])
    return _pack(meta, [vertices, faces, ground.vertices if ground else empty,
                        ground.faces if ground else empty_idx, sample, detail])


@lru_cache(maxsize=3)
def _build(session, stamp, exterior, tracks_stamp):
    points = load_points(session)
    count = _read_metadata(session / "metadata.json").get("point_count")
    if count is not None and count != len(points):
        raise ValueError("incomplete registered scan")
    tracks, sources = _tracks(session)
    payload = _geometry(points, exterior=exterior, routes=tracks, sources=sources,
                        stems=_profiles(session, stamp) if exterior else [])
    if _surface_stamp(session) != stamp:
        raise ValueError("scan changed during reconstruction, reload the model")
    return payload


def scan_model(session: Path) -> bytes:
    """Limit CPU/memory spikes and share three recent results between requests."""
    with _BUILD:
        if not is_registered(session):
            raise ValueError("3D scan models require a registered or merged map")
        files = route_files(session)
        tracks_stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p, _ in files)
        return _build(session, _surface_stamp(session), _exterior(session), tracks_stamp)
