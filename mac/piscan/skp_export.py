"""Write a project's scan into a SketchUp ``.skp`` via openSkp.

Registered maps use local surface reconstruction. The fitted CAD and
occupancy-block exporters remain available as explicit alternatives.

openSkp works in **inches**; the scan is metres. Everything crossing into
``openskp`` is multiplied by :data:`INCHES_PER_METRE`.
"""

from __future__ import annotations

import datetime as _datetime
import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import layout
from .mesh import Surface, trim_points, voxel_surface
from .reconstruct import (
    filter_structure_planes,
    fit_ground,
    fit_planes,
    fit_trunk,
    trunk_solid,
)
from .site import DEFAULT_CANOPY_MIN, DEFAULT_GRID, SiteModel, build_site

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


def export_site(
    data_root: str | os.PathLike[str],
    session_dir: str | os.PathLike[str],
    *,
    grid: float = DEFAULT_GRID,
    canopy_min: float = DEFAULT_CANOPY_MIN,
    name: str | None = None,
    out_dir: str | os.PathLike[str] | None = None,
    trim: float = 0.999,
    scan_points: int = 20000,
    trunk_regions: list[tuple[float, float]] | None = None,
    platform_height: float | None = None,
    include_canopy: bool = True,
    include_planes: bool = True,
    ground_method: str = "csf",
) -> "SiteExportResult":
    """Write an outdoor site model: ground mesh, canopy surface, trunk solids."""

    import time

    started = time.perf_counter()
    session = Path(session_dir).expanduser().resolve()
    root = Path(data_root).expanduser().resolve()

    points = trim_points(load_points(session), quantile=trim)
    ground = fit_ground(points, grid=grid, method=ground_method)
    ground_faces = ground.faces()

    planes = []
    if include_planes:
        above = points[points[:, 2] > ground.z_min + 0.4]
        planes = filter_structure_planes(fit_planes(above, min_inliers=800), ground)

    # Trunks are reconstructed from regions the caller gives, never guessed.
    measured_trunks: list[list[tuple[float, float, float]]] = []
    inferred_trunks: list[list[tuple[float, float, float]]] = []
    trunk_fits: list[dict] = []
    trunk_fit_objects = []
    if trunk_regions:
        for cx, cy in trunk_regions:
            fit = fit_trunk(
                points,
                (cx, cy),
                ground_z=ground.z_at(cx, cy),
                platform_height=platform_height,
            )
            if fit is None or not fit.fitted:
                continue
            solid, inferred = trunk_solid(
                fit,
                top=(fit.ground_z + platform_height) if platform_height else None,
                inferred_tail=bool(platform_height),
            )
            measured_trunks.extend(solid)
            inferred_trunks.extend(inferred)
            trunk_fits.append(fit.as_dict())
            trunk_fit_objects.append(fit)

    trunk_exclude: list[tuple[float, float, float]] = []
    for fit in trunk_fit_objects:
        radii = [fit.radius_at_base] if fit.radius_at_base else []
        for item in fit.measured:
            if item.profile:
                radii.extend(item.profile)
            elif item.radius is not None:
                radii.append(item.radius)
        radius = (max(radii) if radii else 0.25) + 0.25
        trunk_exclude.append((float(fit.centre[0]), float(fit.centre[1]), float(radius)))
    model = build_site(
        points,
        grid=grid,
        canopy_min=canopy_min,
        detect_trunks=False,
        canopy_exclude=trunk_exclude,
    )

    try:
        from openskp import create
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ExportError(
            "openskp is not installed (pip install openskp); it is Mac-only"
        ) from exc

    label = name or session.name
    builder = create()

    # openSkp order: every material, then every layer, then geometry.
    ground_mat = builder.add_material("ground", [146, 138, 110], 1.0)
    canopy_mat = builder.add_material("canopy", [96, 170, 96], 1.0)
    trunk_mat = builder.add_material("trunks", [120, 92, 66], 1.0)
    point_mat = builder.add_material("scan", [190, 196, 204], 1.0)
    inferred_mat = (
        builder.add_material("trunks inferred", [190, 160, 120], 1.0)
        if inferred_trunks
        else None
    )

    structure_mat = builder.add_material("structures", [150, 160, 175], 1.0) if planes else None

    ground_layer = builder.add_layer("Ground", color=[146, 138, 110])
    canopy_layer = (
        builder.add_layer("Canopy", color=[96, 170, 96])
        if include_canopy and model.canopy_faces
        else None
    )
    trunk_layer = builder.add_layer("Trunks", color=[120, 92, 66])
    structure_layer = (
        builder.add_layer("Structures", color=[150, 160, 175]) if planes else None
    )
    inferred_layer = (
        builder.add_layer("Trunks (inferred)", color=[190, 160, 120])
        if inferred_trunks
        else None
    )
    point_layer = (
        builder.add_layer("Scan", color=[190, 196, 204], hidden=True)
        if scan_points > 0
        else None
    )

    skipped = 0

    def is_planar(points, tolerance: float = 1e-6) -> bool:
        if len(points) < 4:
            return True
        p0, p1, p2 = (np.asarray(p, dtype=float) for p in points[:3])
        normal = np.cross(p1 - p0, p2 - p0)
        length = np.linalg.norm(normal)
        if length < 1e-12:
            return False
        normal /= length
        return all(abs(float(np.dot(np.asarray(p, float) - p0, normal))) <= tolerance
                   for p in points[3:])

    def add_all(faces, material, layer):
        nonlocal skipped
        for face in faces:
            if _area(face) < 1e-6:
                skipped += 1
                continue
            if is_planar(face):
                builder.add_face(_quad(face), material=material, layer=layer)
                continue
            # Terrain quads follow the node heights and can be slightly warped;
            # SketchUp only takes planar faces, so split those into triangles.
            for index in range(1, len(face) - 1):
                builder.add_face(
                    _quad([face[0], face[index], face[index + 1]]),
                    material=material,
                    layer=layer,
                )

    add_all(ground_faces, ground_mat, ground_layer)
    if include_canopy and canopy_layer is not None:
        add_all(model.canopy_faces, canopy_mat, canopy_layer)
    if planes and structure_layer is not None and structure_mat is not None:
        for plane in planes:
            builder.add_face(
                _quad(plane.corners), material=structure_mat, layer=structure_layer
            )
    add_all(model.trunk_faces + measured_trunks, trunk_mat, trunk_layer)
    if inferred_trunks and inferred_layer is not None and inferred_mat is not None:
        add_all(inferred_trunks, inferred_mat, inferred_layer)

    if scan_points > 0 and point_layer is not None:
        step = max(1, len(points) // scan_points)
        for x, y, z in points[::step][:scan_points]:
            builder.add_construction_point(
                (
                    float(x) * INCHES_PER_METRE,
                    float(y) * INCHES_PER_METRE,
                    float(z) * INCHES_PER_METRE,
                ),
                layer=point_layer,
            )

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
    target = target_dir / f"{label}-site{int(round(grid * 100))}.skp"

    descriptor, temporary = tempfile.mkstemp(prefix=".site-", dir=target_dir)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    stats = model.stats()
    stats["ground_method"] = ground.method
    stats["ground_interpolated"] = round(ground.interpolated, 3)
    stats["ground_faces"] = len(ground_faces)
    stats["canopy_faces"] = len(model.canopy_faces) if include_canopy else 0
    stats["structures"] = len(planes)
    stats["trunks"] = len(trunk_fits)
    stats["trunk_faces"] = len(measured_trunks) + len(inferred_trunks)
    stats["degenerate_faces_skipped"] = skipped
    _record_export(
        target_dir,
        {
            "session": session.name,
            "file": target.name,
            "mode": "site",
            "stats": stats,
            "trunks": trunk_fits,
            "bytes": len(payload),
            "created_utc": _datetime.datetime.now(_datetime.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "units": "metres (written as inches)",
        },
    )

    return SiteExportResult(
        path=target,
        session=session.name,
        bytes=len(payload),
        seconds=time.perf_counter() - started,
        stats=stats,
    )


@dataclass
class SiteExportResult:
    path: Path
    session: str
    bytes: int
    seconds: float
    stats: dict


def _area(points) -> float:
    """Newell area of a planar polygon; used to drop degenerate faces."""

    total = [0.0, 0.0, 0.0]
    count = len(points)
    for index in range(count):
        x0, y0, z0 = points[index]
        x1, y1, z1 = points[(index + 1) % count]
        total[0] += (y0 - y1) * (z0 + z1)
        total[1] += (z0 - z1) * (x0 + x1)
        total[2] += (x0 - x1) * (y0 + y1)
    return 0.5 * math.sqrt(sum(value * value for value in total))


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


def _is_planar(points, tolerance: float = 1e-6) -> bool:
    if len(points) < 4:
        return True
    p0, p1, p2 = (np.asarray(p, dtype=float) for p in points[:3])
    normal = np.cross(p1 - p0, p2 - p0)
    length = np.linalg.norm(normal)
    if length < 1e-12:
        return False
    normal /= length
    return all(
        abs(float(np.dot(np.asarray(p, float) - p0, normal))) <= tolerance
        for p in points[3:]
    )


def _add_site_faces(builder, faces, material, layer) -> int:
    """Add polygon faces to openSkp, splitting non-planar terrain quads."""

    skipped = 0
    for face in faces:
        if _area(face) < 1e-6:
            skipped += 1
            continue
        if _is_planar(face):
            builder.add_face(_quad(face), material=material, layer=layer)
            continue
        # Terrain quads follow node heights and can be slightly warped;
        # SketchUp only accepts planar faces, so split those into triangles.
        for index in range(1, len(face) - 1):
            builder.add_face(
                _quad([face[0], face[index], face[index + 1]]),
                material=material,
                layer=layer,
            )
    return skipped


def export_site_build(
    build,
    project_dir: str | os.PathLike[str],
    *,
    session_name: str,
    label: str | None = None,
    out_dir: str | os.PathLike[str] | None = None,
) -> "SiteExportResult":
    """Write a site ``.skp`` from the same ``SiteBuild`` used for site.json/glb.

    This is the auto/site-build export path: layers carry exactly the faces
    built into ``site.glb`` (no second refit), including an empty canopy only
    when canopy faces actually exist.
    """

    import time

    started = time.perf_counter()
    try:
        from openskp import create
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ExportError(
            "openskp is not installed (pip install openskp); it is Mac-only"
        ) from exc

    document = getattr(build, "document", {}) or {}
    ground = document.get("ground", {}) if isinstance(document.get("ground"), dict) else {}
    fitting = document.get("fitting", {}) if isinstance(document.get("fitting"), dict) else {}
    grid = float(ground.get("grid_m") or DEFAULT_GRID)
    label = label or session_name
    builder = create()

    ground_faces = list(getattr(build, "ground_faces", []) or [])
    canopy_faces = list(getattr(build, "canopy_faces", []) or [])
    trunk_faces = list(getattr(build, "trunk_faces", []) or [])
    structure_faces = list(getattr(build, "structure_faces", []) or [])

    ground_mat = builder.add_material("ground", [146, 138, 110], 1.0)
    canopy_mat = (
        builder.add_material("canopy", [96, 170, 96], 1.0) if canopy_faces else None
    )
    trunk_mat = (
        builder.add_material("trunks", [120, 92, 66], 1.0) if trunk_faces else None
    )
    structure_mat = (
        builder.add_material("structures", [150, 160, 175], 1.0)
        if structure_faces
        else None
    )

    ground_layer = builder.add_layer("Ground", color=[146, 138, 110])
    canopy_layer = (
        builder.add_layer("Canopy", color=[96, 170, 96]) if canopy_faces else None
    )
    trunk_layer = (
        builder.add_layer("Trunks", color=[120, 92, 66]) if trunk_faces else None
    )
    structure_layer = (
        builder.add_layer("Structures", color=[150, 160, 175])
        if structure_faces
        else None
    )

    skipped = 0
    if ground_faces:
        skipped += _add_site_faces(builder, ground_faces, ground_mat, ground_layer)
    if canopy_faces and canopy_mat is not None and canopy_layer is not None:
        skipped += _add_site_faces(builder, canopy_faces, canopy_mat, canopy_layer)
    if trunk_faces and trunk_mat is not None and trunk_layer is not None:
        skipped += _add_site_faces(builder, trunk_faces, trunk_mat, trunk_layer)
    if structure_faces and structure_mat is not None and structure_layer is not None:
        skipped += _add_site_faces(
            builder, structure_faces, structure_mat, structure_layer
        )

    payload = builder.to_bytes()
    target_dir = (
        Path(out_dir).expanduser().resolve()
        if out_dir is not None
        else Path(project_dir).expanduser().resolve() / layout.EXPORTS_SUBDIR
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{label}-site{int(round(grid * 100))}.skp"
    descriptor, temporary = tempfile.mkstemp(prefix=".site-", dir=target_dir)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    trees = document.get("trees", []) if isinstance(document.get("trees"), list) else []
    structures = (
        document.get("structures", [])
        if isinstance(document.get("structures"), list)
        else []
    )
    stats = {
        "grid_m": grid,
        "canopy_min_m": fitting.get("canopy_min_m", DEFAULT_CANOPY_MIN),
        "ground_method": ground.get("method"),
        "ground_interpolated": ground.get("interpolated"),
        "ground_faces": len(ground_faces),
        "canopy_faces": len(canopy_faces),
        "structures": len(structures),
        "trunks": len(trees),
        "trunk_faces": len(trunk_faces),
        "degenerate_faces_skipped": skipped,
    }
    _record_export(
        target_dir,
        {
            "session": session_name,
            "file": target.name,
            "mode": "site",
            "stats": stats,
            "bytes": len(payload),
            "created_utc": _datetime.datetime.now(_datetime.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "units": "metres (written as inches)",
        },
    )
    return SiteExportResult(
        path=target,
        session=session_name,
        bytes=len(payload),
        seconds=time.perf_counter() - started,
        stats=stats,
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


# ---------------------------------------------------------------------------
# automatic SKP exports for derived registered maps (Point-LIO + merged)
# ---------------------------------------------------------------------------

REGISTERED_MAP_SOURCES = ("point-lio-registered", "merged-registered")


def _read_metadata(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return document if isinstance(document, dict) else {}


def registered_export_sessions(project_dir: str | os.PathLike[str]) -> list[Path]:
    """Return a project's LIO registered and merged sessions, sorted by folder."""

    project = Path(project_dir).expanduser().resolve()
    scans = project / layout.SCANS_SUBDIR
    if not scans.is_dir():
        return []
    found: list[Path] = []
    for directory in sorted(scans.iterdir(), key=lambda item: item.name):
        if not directory.is_dir() or directory.name.startswith("."):
            continue
        metadata = _read_metadata(directory / "metadata.json")
        frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
        if frames.get("map_source") in REGISTERED_MAP_SOURCES and (
            directory / "raw" / "frames.bin"
        ).is_file():
            found.append(directory)
    return found


SURFACE_REVISION = 3
SURFACE_FACE_LIMIT = 71000
SURFACE_BYTES = 15_000_000


def is_registered(session: Path) -> bool:
    frames = _read_metadata(session / "metadata.json").get("frames")
    return isinstance(frames, dict) and frames.get("map_source") in REGISTERED_MAP_SOURCES


def _surface_stamp(session: Path) -> tuple:
    from .terrain import route_files
    paths = [session / "metadata.json", session / "raw/frames.bin"]
    if _exterior(session):
        paths.extend(path for path, _ in route_files(session))
    return tuple((str(p.relative_to(session.parent.parent)), st.st_mtime_ns, st.st_size)
                 for p in paths for st in (p.stat(),))


def _exterior(session):
    scan_type = _read_metadata(session / "metadata.json").get("scan_type")
    if not scan_type:
        scan_type = _read_metadata(session.parent.parent / "project.json").get("scan_type")
    return scan_type == "exterior"


def _surface_name(session, label):
    return label + ("-ground.skp" if _exterior(session) else "-surface.skp")


def _surface_bytes(vertices, triangles, stems=(), terrain=None):
    from .stems import add_stem
    try:
        from openskp import create
    except ImportError as exc:
        raise ExportError("scan surfaces require openskp on the Mac") from exc
    builder = create()
    material = builder.add_material("Scan", [195, 195, 195], 1.0)
    # Reuse the same coordinates so openSkp welds shared edges. Both sides
    # are visible on single-view scans. Keep new design geometry separate.
    positions = [tuple(p) for p in (vertices * INCHES_PER_METRE).tolist()]
    if terrain is not None:
        ground_material = builder.add_material("Grade", [153, 153, 153], 1.0)
    context = builder.add_layer("Scan context") if stems or terrain is not None else None
    if terrain is not None:
        ground_tag = builder.add_layer("Ground")
    tags = [(f"Tree T{i:02d}", builder.add_layer(f"Tree T{i:02d}"))
            for i in range(1, len(stems)+1)]
    if len(triangles):
        with builder.add_group("Measured scan surface", layer=context) as group:
            for a, b, c in triangles.tolist():
                group.add_face(
                    [positions[a], positions[b], positions[c]],
                    material=material, back_material=material,
                    soft_edges=True, smooth_edges=True,
                )
    if terrain is not None:
        ground_pts = [tuple(p) for p in (terrain.vertices * INCHES_PER_METRE).tolist()]
        with builder.add_group("Ground", layer=ground_tag) as group:
            for a, b, c in terrain.faces.tolist():
                group.add_face(
                    [ground_pts[a], ground_pts[b], ground_pts[c]],
                    material=ground_material, back_material=ground_material,
                    soft_edges=True, smooth_edges=True,
                )
    for (name, layer), stem in zip(tags, stems):
        with builder.add_group(name, layer=layer) as group:
            add_stem(group, stem, material, INCHES_PER_METRE)
    return builder.to_bytes()


def export_surface(session_dir, *, out_dir=None, name=None, force=False) -> SiteExportResult:
    """Write a small, two-sided SKP with round tagged trunks on exterior maps."""
    import time
    from .scan_surface import reconstruct_surface

    started = time.perf_counter()
    session = Path(session_dir).expanduser().resolve()
    if not is_registered(session):
        raise ExportError(f"{session.name}: surface mode needs a registered LIO or merged map")
    label = name or session.name
    if Path(label).name != label:
        raise ExportError("export name must be a single filename")
    folder = (Path(out_dir).expanduser().resolve() if out_dir is not None
              else session.parent.parent / layout.EXPORTS_SUBDIR)
    target = folder / _surface_name(session, label)
    stamp = _surface_stamp(session)
    if not force and target.is_file():
        index = _read_metadata(folder / "index.json")
        entries = index.get("exports")
        for item in entries if isinstance(entries, list) else ():
            if not isinstance(item, dict) or item.get("file") != target.name:
                continue
            if (item.get("session") == session.name
                    and item.get("surface_revision") == SURFACE_REVISION
                    and item.get("source_stamp") == [list(row) for row in stamp]
                    and item.get("bytes") == target.stat().st_size and item["bytes"] > 0):
                return SiteExportResult(target, session.name, item["bytes"], 0.0,
                                        {**item.get("stats", {}), "cached": True})

    points = load_points(session)
    expected = _read_metadata(session / "metadata.json").get("point_count")
    if expected is not None and len(points) != expected:
        raise ExportError("incomplete map: decoded point count differs from metadata")
    from .stems import SIDES, context_faces, find_stems
    stems = find_stems(points) if _exterior(session) else []
    from .terrain import fit_terrain, meet_grade, read_routes
    terrain = fit_terrain(points, read_routes(session), stems) if _exterior(session) else None
    grounded = meet_grade(stems, terrain)
    ground_faces = len(terrain.faces) if terrain is not None else 0
    # Keep the context at its original resolution. Apply the overall byte
    # limit after adding the lightweight terrain and trunk extensions.
    tree_faces = sum((len(s)-1)*SIDES+2 for s in stems)
    added = sum(len(b)-len(a) for a,b in zip(stems, grounded))*SIDES
    budget = max(1000, SURFACE_FACE_LIMIT - tree_faces)
    for _ in range(3):
        vertices, faces, spacing = reconstruct_surface(points, max_faces=budget)
        faces = context_faces(vertices, faces, stems, spacing)
        payload = _surface_bytes(vertices, faces, grounded, terrain)
        if len(payload) <= SURFACE_BYTES:
            break
        budget = int(len(faces) * SURFACE_BYTES / len(payload) * .94)
    else:
        raise ExportError("surface exceeds SKP size budget")
    stats = {"mode": "surface", "points": len(points), "faces": len(faces)+tree_faces+added+ground_faces,
             "ground_faces": ground_faces,
             "ground_step_m": terrain.step if terrain else None,
             "ground_samples": terrain.samples if terrain else 0,
             "sensor_height_m": [round(h, 4) for h in terrain.offsets] if terrain else [],
             "base_extensions_m": {f"Tree T{i:02d}": round(float(a[0,0]-b[0,0]), 5)
                                   for i,(a,b) in enumerate(zip(stems,grounded),1) if len(b)>len(a)},
             "tree_count": len(stems), "context_faces": len(faces),
             "trunks": {f"Tree T{i:02d}": stem.round(5).tolist()
                        for i, stem in enumerate(grounded, 1)},
             "vertices": len(vertices), "spacing_m": round(float(spacing), 5)}
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".surface-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if _surface_stamp(session) != stamp:
            raise ExportError("source map changed during export, retry")
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    _record_export(folder, {
        "session": session.name, "file": target.name, "mode": "surface",
        "surface_revision": SURFACE_REVISION, "source_stamp": stamp,
        "stats": stats, "faces": stats["faces"], "bytes": len(payload),
        "created_utc": _datetime.datetime.now(_datetime.timezone.utc).isoformat(),
        "units": "metres (written as inches)",
    })
    return SiteExportResult(target, session.name, len(payload), time.perf_counter()-started, stats)


def auto_export_registered(
    data_root: str | os.PathLike[str],
    project_dir: str | os.PathLike[str],
    *,
    force: bool = False,
    grid: float = 1.0,
    voxel: float = DEFAULT_VOXEL,
    contracts_root: str | os.PathLike[str] | None = None,
) -> dict:
    """Export every LIO-registered and merged session in a project as SKP.

    Build one independently cached surface per map. Keep the original
    signature for watcher clients. CAD grid and voxel settings do not apply.
    """
    project = Path(project_dir).expanduser().resolve()
    result = {"project": project.name, "exported": [], "skipped": [], "failed": []}
    for session in registered_export_sessions(project):
        item = {"session": session.name, "file": _surface_name(session, session.name)}
        try:
            export = export_surface(session, force=force)
        except Exception as exc:  # isolate damaged or insufficient maps
            result["failed"].append({**item, "error": f"{type(exc).__name__}: {exc}"})
            continue
        if export.stats.get("cached"):
            result["skipped"].append(item)
        else:
            result["exported"].append({**item, "bytes": export.bytes, "mode": "surface"})
    return result
