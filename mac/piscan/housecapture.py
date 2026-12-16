"""HouseCapture (3D Model Anything) single-room bundle importer.

Reads a validated bundle from the project's immutable ``raw/<capture_id>/``
store, safely extracts a ZIP (or copies a dropped folder) into
``processed/<capture_id>/bundle/``, parses RoomPlan room JSON, and writes the
canonical project model:

* ``model/scene.json``         walls, openings, floor and furniture bounds
* ``model/transforms.json``    capture native frame -> project frame (rigid)
* ``model/measurements.json``  wall/opening/floor measurements (internal m)

First-capture convention: the project datum is this room's frame — dominant
wall direction aligned to X/Y, floor at z=0, room centred, native ARKit Y-up
converted to canonical Z-up. Geometry method is ``fitted`` for RoomPlan items;
an inferred floor outline is labelled ``inferred``. Later independent captures
need explicit registration and are refused for now if the project already has
a model from another capture.
"""

from __future__ import annotations

import datetime as _datetime
import json
import math
import os
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from . import __version__, contracts, inbox, layout

SUPPORTED_FORMAT = "house-capture"
MAX_EXTRACT_BYTES = 4 * 1024 * 1024 * 1024
_CAPTURE_ID = re.compile(r"^cap_[0-9a-f]{12}$")


class HouseCaptureError(RuntimeError):
    pass


def _utc_now() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _read_json(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _atomic_write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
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


def _project_id(project_dir: Path) -> str:
    project = _read_json(project_dir / layout.PROJECT_FILE) or {}
    value = project.get("site_id")
    return str(value) if isinstance(value, str) and value else project_dir.name


# ---------------------------------------------------------------------------
# matrices (row-major internally, column-major in HouseCapture/glTF matrices)
# ---------------------------------------------------------------------------


def _mat4(values: object, *, label: str) -> list[list[float]]:
    if not isinstance(values, (list, tuple)) or len(values) != 16:
        raise HouseCaptureError(f"{label}: expected 16 matrix values")
    numbers = []
    for value in values:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise HouseCaptureError(f"{label}: matrix values must be numbers")
        number = float(value)
        if not math.isfinite(number):
            raise HouseCaptureError(f"{label}: matrix contains non-finite values")
        numbers.append(number)
    return [[numbers[c * 4 + r] for c in range(4)] for r in range(4)]


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)]
        for i in range(4)
    ]


def _apply(matrix: list[list[float]], point: list[float], w: float = 1.0) -> list[float]:
    vector = [point[0], point[1], point[2], w]
    return [
        sum(matrix[i][k] * vector[k] for k in range(4))
        for i in range(3)
    ]


def _col(matrix: list[list[float]], column: int) -> list[float]:
    return [matrix[0][column], matrix[1][column], matrix[2][column]]


def _flatten_col_major(matrix: list[list[float]]) -> list[float]:
    return [round(matrix[r][c], 9) for c in range(4) for r in range(4)]


def _round(values: list[float], digits: int = 4) -> list[float]:
    return [round(float(value), digits) for value in values]


# ---------------------------------------------------------------------------
# safe extraction
# ---------------------------------------------------------------------------


def _extract_source_to_processed(project_dir: Path, entry: dict) -> Path:
    if _CAPTURE_ID.match(str(entry.get("capture_id") or "")) is None:
        raise HouseCaptureError("invalid capture ID")
    raw_relative = entry.get("raw_path")
    if not isinstance(raw_relative, str) or not raw_relative:
        raise HouseCaptureError("capture has no promoted raw path")
    raw_path = (project_dir / raw_relative).resolve()
    resolved_project = project_dir.resolve()
    if not raw_path.is_relative_to(resolved_project) or not raw_path.exists():
        raise HouseCaptureError(f"raw capture not found: {raw_relative}")
    capture_id = entry["capture_id"]
    processed_parent = project_dir / layout.PROCESSED_SUBDIR / capture_id
    processed_parent.mkdir(parents=True, exist_ok=True)
    bundle_target = processed_parent / "bundle"
    staging = Path(tempfile.mkdtemp(prefix=".bundle-", dir=processed_parent))
    try:
        if raw_path.is_dir():
            shutil.copytree(
                raw_path,
                staging,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".DS_Store", "__MACOSX"),
            )
        elif raw_path.is_file() and raw_path.suffix.lower() == ".zip":
            with zipfile.ZipFile(raw_path) as archive:
                infos = archive.infolist()
                if len(infos) > inbox.MAX_MEMBERS:
                    raise HouseCaptureError("archive has too many entries")
                total = sum(info.file_size for info in infos)
                if total > MAX_EXTRACT_BYTES:
                    raise HouseCaptureError("archive expands beyond the 4 GB limit")
                for info in infos:
                    name = info.filename
                    if (
                        not name
                        or name.startswith("/")
                        or "\\" in name
                        or any(part == ".." for part in name.split("/"))
                    ):
                        raise HouseCaptureError(f"unsafe archive path: {name!r}")
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise HouseCaptureError(f"symlink not allowed in archive: {name!r}")
                    if any(part.startswith(".") or part == "__MACOSX" for part in name.split("/") if part):
                        continue
                    destination = (staging / name).resolve()
                    if not destination.is_relative_to(staging.resolve()):
                        raise HouseCaptureError(f"unsafe archive path: {name!r}")
                    if info.is_dir() or name.endswith("/"):
                        destination.mkdir(parents=True, exist_ok=True)
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, destination.open("wb") as target:
                        shutil.copyfileobj(source, target, length=1 << 20)
        else:
            raise HouseCaptureError(
                "raw capture is neither a folder nor a .zip bundle"
            )

        # Some share exports wrap everything in one top-level folder.
        children = [item for item in staging.iterdir() if not item.name.startswith(".")]
        if (
            len(children) == 1
            and children[0].is_dir()
            and any(
                (children[0] / marker).exists()
                for marker in (
                    "manifest.json",
                    "rooms",
                    "structure.json",
                    "house.json",
                    "sessions",
                    "zones",
                )
            )
        ):
            bundle_source = children[0]
            if bundle_target.exists():
                shutil.rmtree(bundle_target)
            os.replace(bundle_source, bundle_target)
            shutil.rmtree(staging, ignore_errors=True)
        else:
            if bundle_target.exists():
                shutil.rmtree(bundle_target)
            os.replace(staging, bundle_target)
        return bundle_target
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


# ---------------------------------------------------------------------------
# bundle parsing
# ---------------------------------------------------------------------------


_ROOM_JSON = re.compile(r"^room-(\d+)\.json$", re.IGNORECASE)


def _room_sources(bundle_root: Path) -> list[tuple[int, Path, dict]]:
    """Find RoomPlan room JSON files in flat or house-project bundles.

    Returns ``(room_index, path, session_manifest)`` sorted by session folder
    then index. Real 3D Model Anything house-project zips nest each session
    under ``sessions/<name>/`` with its own ``manifest.json`` and ``rooms/``;
    older single-session bundles keep them at the bundle root.
    """

    sources: list[tuple[int, Path, dict]] = []
    root_manifest = _read_json(bundle_root / "manifest.json") or {}
    rooms_dir = bundle_root / "rooms"
    if rooms_dir.is_dir():
        for child in sorted(rooms_dir.iterdir(), key=lambda item: item.name):
            match = _ROOM_JSON.match(child.name)
            if match and child.is_file():
                sources.append((int(match.group(1)), child, root_manifest))

    sessions_dir = bundle_root / "sessions"
    if sessions_dir.is_dir():
        for session_dir in sorted(sessions_dir.iterdir(), key=lambda item: item.name):
            if not session_dir.is_dir() or session_dir.name.startswith("."):
                continue
            session_manifest = _read_json(session_dir / "manifest.json") or {}
            nested_rooms = session_dir / "rooms"
            if nested_rooms.is_dir():
                for child in sorted(nested_rooms.iterdir(), key=lambda item: item.name):
                    match = _ROOM_JSON.match(child.name)
                    if match and child.is_file():
                        sources.append((int(match.group(1)), child, session_manifest))

    if not sources:
        for candidate in (bundle_root / "structure.json",):
            if candidate.is_file():
                sources.append((0, candidate, root_manifest))
        if sessions_dir.is_dir():
            for session_dir in sorted(sessions_dir.iterdir(), key=lambda item: item.name):
                candidate = session_dir / "structure.json"
                if session_dir.is_dir() and candidate.is_file():
                    manifest = _read_json(session_dir / "manifest.json") or {}
                    sources.append((0, candidate, manifest))
        # Ignore synthesize structure.json if no actual room files.
        sources = [item for item in sources if item[1].name != "structure.json" or item[1].is_file()]
    sources.sort(key=lambda item: (item[1].parent.as_posix(), item[0]))
    return sources


def _room_name(manifest: dict, index: int) -> str:
    rooms = manifest.get("rooms")
    if isinstance(rooms, list):
        for position, room in enumerate(rooms):
            if isinstance(room, dict):
                raw_index = room.get("index", room.get("roomIndex", room.get("room_index")))
                try:
                    matches = raw_index is not None and int(raw_index) == index
                except (TypeError, ValueError):
                    matches = False
                if matches or (raw_index is None and position == index):
                    name = room.get("name") or room.get("title") or room.get("label")
                    if isinstance(name, str) and name.strip():
                        return name.strip()
            elif isinstance(room, str) and position == index and room.strip():
                return room.strip()
    if isinstance(rooms, dict):
        room = rooms.get(str(index), rooms.get(index))
        if isinstance(room, dict):
            name = room.get("name") or room.get("title")
            if isinstance(name, str) and name.strip():
                return name.strip()
    return f"Room {index}" if index is not None else "Room"


def _confidence(element: dict) -> str:
    confidence = element.get("confidence")
    if isinstance(confidence, dict) and confidence:
        key = next(iter(confidence))
        if key in ("high", "medium", "low"):
            return key
    if isinstance(confidence, str) and confidence in ("high", "medium", "low"):
        return confidence
    return "medium"


def _category(element: dict) -> str:
    category = element.get("category")
    if isinstance(category, dict) and category:
        return str(next(iter(category)))
    if isinstance(category, str):
        return category
    return "object"


def _polygon_area(points: list[list[float]]) -> float:
    area = 0.0
    for index in range(len(points)):
        x1, y1 = points[index][0], points[index][1]
        x2, y2 = points[(index + 1) % len(points)][0], points[(index + 1) % len(points)][1]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _parse_room(room_payload: dict, *, capture_id: str, room_index: int, room_name: str, source_file: str) -> dict:
    walls_raw = room_payload.get("walls")
    if not isinstance(walls_raw, list) or not walls_raw:
        raise HouseCaptureError(f"{source_file}: RoomPlan room has no walls")

    parsed_walls = []
    for position, wall in enumerate(walls_raw):
        if not isinstance(wall, dict):
            raise HouseCaptureError(f"{source_file}: wall {position} is not an object")
        try:
            matrix = _mat4(wall.get("transform"), label=f"wall {position}")
            dimensions = wall.get("dimensions")
            length = float(dimensions[0])
            height = float(dimensions[1])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise HouseCaptureError(f"{source_file}: wall {position} is incomplete: {exc}") from exc
        if not (length > 0 and height > 0):
            raise HouseCaptureError(f"{source_file}: wall {position} has non-positive size")
        parsed_walls.append((wall, matrix, length, height))

    floors_raw = room_payload.get("floors") if isinstance(room_payload.get("floors"), list) else []
    if floors_raw and isinstance(floors_raw[0], dict):
        try:
            floor_matrix = _mat4(floors_raw[0].get("transform"), label="floor 0")
            floor_y = floor_matrix[1][3]
        except HouseCaptureError:
            floor_y = min(
                matrix[1][3] - height / 2.0 for _w, matrix, _l, height in parsed_walls
            )
    else:
        floor_y = min(
            matrix[1][3] - height / 2.0 for _w, matrix, _l, height in parsed_walls
        )

    # Dominant wall direction (mod 90°), length weighted, in native Y-up space.
    sx = sy = 0.0
    for _wall, matrix, length, _height in parsed_walls:
        axis = _col(matrix, 0)
        angle = math.atan2(axis[2], axis[0]) * 4.0
        sx += math.cos(angle) * length
        sy += math.sin(angle) * length
    theta = math.atan2(sy, sx) / 4.0 if abs(sx) + abs(sy) > 1e-12 else 0.0
    c, s = math.cos(-theta), math.sin(-theta)
    rotation = [
        [c, 0.0, -s, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [s, 0.0, c, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    ends = []
    for _wall, matrix, length, _height in parsed_walls:
        center = _col(matrix, 3)
        axis = _col(matrix, 0)
        for sign in (-1.0, 1.0):
            ends.append(
                _apply(
                    rotation,
                    [center[0] + axis[0] * sign * length / 2.0, 0.0, center[2] + axis[2] * sign * length / 2.0],
                )
            )
    center_x = (min(point[0] for point in ends) + max(point[0] for point in ends)) / 2.0
    center_z = (min(point[2] for point in ends) + max(point[2] for point in ends)) / 2.0
    translation = [
        [1.0, 0.0, 0.0, -center_x],
        [0.0, 1.0, 0.0, -floor_y],
        [0.0, 0.0, 1.0, -center_z],
        [0.0, 0.0, 0.0, 1.0],
    ]
    room_from_native = _mul(translation, rotation)
    # Native HouseCapture/ARKit is +Y up; canonical project frame is +Z up.
    up_y_to_up_z = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, -1.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    to_project = _mul(up_y_to_up_z, room_from_native)
    capture_short = capture_id.split("_")[-1][:8]
    room_id = f"room-{capture_short}-{room_index}"

    floor_objects: list[dict] = []
    for position, floor in enumerate(floors_raw):
        if not isinstance(floor, dict):
            continue
        corners = floor.get("polygonCorners")
        if not isinstance(corners, list) or len(corners) < 3:
            continue
        try:
            floor_matrix = _mat4(floor.get("transform"), label=f"floor {position}")
            points = []
            for corner in corners:
                if not isinstance(corner, (list, tuple)) or len(corner) < 3:
                    continue
                native = _apply(floor_matrix, [float(corner[0]), float(corner[1]), float(corner[2])])
                project = _apply(to_project, native)
                points.append(_round(project))
        except (HouseCaptureError, TypeError, ValueError):
            continue
        if len(points) >= 3:
            floor_objects.append(
                {
                    "id": f"floor-{capture_short}-{position}",
                    "type": "floor",
                    "room_id": room_id,
                    "source_capture_ids": [capture_id],
                    "source_identifier": floor.get("identifier") if isinstance(floor.get("identifier"), str) else None,
                    "geometry_method": "fitted",
                    "geometry": {"kind": "polygon", "points": points},
                    "confidence": _confidence(floor),
                    "edit_history": [],
                }
            )

    wall_objects: list[dict] = []
    wall_map: dict[str, dict] = {}
    wall_centres = []
    wall_specs = []
    for position, (wall, matrix, length, height) in enumerate(parsed_walls):
        native_center = _col(matrix, 3)
        native_axis = _col(matrix, 0)
        center = _apply(to_project, native_center)
        axis = _apply(to_project, native_axis, 0.0)
        norm = math.hypot(axis[0], axis[1])
        if norm < 1e-9:
            raise HouseCaptureError(f"{source_file}: wall {position} has a degenerate direction")
        ux, uy = axis[0] / norm, axis[1] / norm
        start = [center[0] - ux * length / 2.0, center[1] - uy * length / 2.0]
        end = [center[0] + ux * length / 2.0, center[1] + uy * length / 2.0]
        wall_id = f"wall-{capture_short}-{position}"
        source_identifier = wall.get("identifier") if isinstance(wall.get("identifier"), str) else None
        wall_specs.append((wall_id, start, end, ux, uy, length, height, wall, center, source_identifier))
        wall_centres.append([center[0], center[1], position])

    centroid_x = sum(item[0] for item in wall_centres) / len(wall_centres)
    centroid_y = sum(item[1] for item in wall_centres) / len(wall_centres)
    wall_ids = []
    for wall_id, start, end, ux, uy, length, height, wall, center, source_identifier in wall_specs:
        nx, ny = -uy, ux
        mid_x, mid_y = (start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0
        if (centroid_x - mid_x) * nx + (centroid_y - mid_y) * ny < 0:
            nx, ny = -nx, -ny
        wall_object = {
            "id": wall_id,
            "type": "wall",
            "room_id": room_id,
            "source_capture_ids": [capture_id],
            "source_identifier": source_identifier,
            "geometry_method": "fitted",
            "geometry": {
                "kind": "wall",
                "start": _round(start),
                "end": _round(end),
                "base_z": 0.0,
                "height_m": round(height, 4),
                "inward_normal": _round([nx, ny, 0.0]),
            },
            "confidence": _confidence(wall),
            "edit_history": [],
        }
        wall_objects.append(wall_object)
        wall_map[wall_id] = wall_object
        wall_ids.append(wall_id)

    opening_objects: list[dict] = []
    wall_children: dict[str, list[tuple[str, dict]]] = {}
    for key, kind in (("doors", "door"), ("windows", "window"), ("openings", "opening")):
        for element in room_payload.get(key, []) if isinstance(room_payload.get(key), list) else []:
            if isinstance(element, dict):
                parent = element.get("parentIdentifier")
                if isinstance(parent, str) and parent:
                    wall_children.setdefault(parent, []).append((kind, element))
    opening_counter = 0
    for wall_id, start, end, ux, uy, length, height, wall, _center, source_identifier in wall_specs:
        children = wall_children.get(str(source_identifier), []) if source_identifier else []
        # Some exports omit parentIdentifier on single-wall rooms; keep unmatched
        # elements for a global fallback after the wall loop.
        for kind, element in children:
            try:
                element_matrix = _mat4(element.get("transform"), label=f"{kind} opening")
                dimensions = element.get("dimensions")
                width = float(dimensions[0])
                element_height = float(dimensions[1])
            except (HouseCaptureError, KeyError, IndexError, TypeError, ValueError):
                continue
            center = _apply(to_project, _col(element_matrix, 3))
            offset = (center[0] - start[0]) * ux + (center[1] - start[1]) * uy
            offset = min(length, max(0.0, offset))
            sill = center[2] - element_height / 2.0
            if sill < 0.06:
                sill = 0.0
            else:
                sill = max(0.0, sill)
            opening_id = f"opening-{capture_short}-{opening_counter}"
            opening_counter += 1
            opening_objects.append(
                {
                    "id": opening_id,
                    "type": "opening",
                    "room_id": room_id,
                    "source_capture_ids": [capture_id],
                    "source_identifier": element.get("identifier") if isinstance(element.get("identifier"), str) else None,
                    "geometry_method": "fitted",
                    "geometry": {
                        "kind": kind,
                        "wall_id": wall_id,
                        "offset_m": round(offset, 4),
                        "width_m": round(width, 4),
                        "height_m": round(element_height, 4),
                        "sill_m": round(sill, 4),
                        "is_open": bool(element.get("category", {}).get("door", {}).get("isOpen", False))
                        if kind == "door" and isinstance(element.get("category"), dict)
                        else None,
                    },
                    "confidence": _confidence(element),
                    "edit_history": [],
                }
            )
    # Fallback: openings without parentIdentifier placed on nearest wall.
    matched_ids = {child.get("identifier") for items in wall_children.values() for _k, child in items}
    for key, kind in (("doors", "door"), ("windows", "window"), ("openings", "opening")):
        for element in room_payload.get(key, []) if isinstance(room_payload.get(key), list) else []:
            if not isinstance(element, dict) or element.get("identifier") in matched_ids:
                continue
            if element.get("parentIdentifier") in wall_children:
                continue
            try:
                element_matrix = _mat4(element.get("transform"), label=f"{kind} opening")
                dimensions = element.get("dimensions")
                width = float(dimensions[0])
                element_height = float(dimensions[1])
            except (HouseCaptureError, KeyError, IndexError, TypeError, ValueError):
                continue
            center = _apply(to_project, _col(element_matrix, 3))
            best = None
            for wall_id, start, end, ux, uy, length, height, _wall, _center, _sid in wall_specs:
                offset = (center[0] - start[0]) * ux + (center[1] - start[1]) * uy
                clamped = min(length, max(0.0, offset))
                distance = math.hypot(
                    center[0] - (start[0] + ux * clamped),
                    center[1] - (start[1] + uy * clamped),
                )
                if best is None or distance < best[0]:
                    best = (distance, wall_id, length, clamped)
            if best is None or best[0] > 0.35:
                continue
            _distance, wall_id, _wall_length, offset = best
            sill = center[2] - element_height / 2.0
            if sill < 0.06:
                sill = 0.0
            else:
                sill = max(0.0, sill)
            opening_id = f"opening-{capture_short}-{opening_counter}"
            opening_counter += 1
            opening_objects.append(
                {
                    "id": opening_id,
                    "type": "opening",
                    "room_id": room_id,
                    "source_capture_ids": [capture_id],
                    "source_identifier": element.get("identifier") if isinstance(element.get("identifier"), str) else None,
                    "geometry_method": "fitted",
                    "geometry": {
                        "kind": kind,
                        "wall_id": wall_id,
                        "offset_m": round(offset, 4),
                        "width_m": round(width, 4),
                        "height_m": round(element_height, 4),
                        "sill_m": round(sill, 4),
                        "is_open": bool(element.get("category", {}).get("door", {}).get("isOpen", False))
                        if kind == "door" and isinstance(element.get("category"), dict)
                        else None,
                    },
                    "confidence": _confidence(element),
                    "edit_history": [],
                }
            )

    for opening in opening_objects:
        wall = wall_map[opening["geometry"]["wall_id"]]
        wall.setdefault("opening_ids", []).append(opening["id"])
    for wall in wall_objects:
        wall["geometry"]["opening_ids"] = list(wall.get("opening_ids", []))
        wall.pop("opening_ids", None)

    if not floor_objects:
        xs = [point for _wid, start, end, *_rest in wall_specs for point in (start[0], end[0])]
        ys = [point for _wid, start, end, *_rest in wall_specs for point in (start[1], end[1])]
        floor_objects.append(
            {
                "id": f"floor-{capture_short}-0",
                "type": "floor",
                "room_id": room_id,
                "source_capture_ids": [capture_id],
                "source_identifier": None,
                "geometry_method": "inferred",
                "geometry": {
                    "kind": "polygon",
                    "points": [
                        [round(min(xs), 4), round(min(ys), 4), 0.0],
                        [round(max(xs), 4), round(min(ys), 4), 0.0],
                        [round(max(xs), 4), round(max(ys), 4), 0.0],
                        [round(min(xs), 4), round(max(ys), 4), 0.0],
                    ],
                },
                "confidence": "low",
                "notes": ["floor outline inferred from wall extents; RoomPlan floor polygon absent"],
                "edit_history": [],
            }
        )

    furniture_objects: list[dict] = []
    for position, element in enumerate(room_payload.get("objects", []) if isinstance(room_payload.get("objects"), list) else []):
        if not isinstance(element, dict):
            continue
        try:
            matrix = _mat4(element.get("transform"), label=f"object {position}")
            dimensions = element.get("dimensions")
            size = [float(dimensions[0]), float(dimensions[1]), float(dimensions[2])]
        except (HouseCaptureError, KeyError, IndexError, TypeError, ValueError):
            continue
        center = _apply(to_project, _col(matrix, 3))
        forward = _apply(to_project, _col(matrix, 2), 0.0)
        norm = math.hypot(forward[0], forward[1])
        if norm < 1e-9:
            forward_xy = [0.0, 1.0]
        else:
            forward_xy = [forward[0] / norm, forward[1] / norm]
        furniture_objects.append(
            {
                "id": f"object-{capture_short}-{position}",
                "type": "object",
                "room_id": room_id,
                "source_capture_ids": [capture_id],
                "source_identifier": element.get("identifier") if isinstance(element.get("identifier"), str) else None,
                "geometry_method": "fitted",
                "geometry": {
                    "kind": "box",
                    "center": _round(center),
                    "size": _round(size),
                    "forward": _round(forward_xy, 5),
                },
                "confidence": _confidence(element),
                "category": _category(element),
                "edit_history": [],
            }
        )

    all_objects = floor_objects + wall_objects + opening_objects + furniture_objects
    all_points = []
    for wall in wall_objects:
        geometry = wall["geometry"]
        all_points.append(geometry["start"])
        all_points.append(geometry["end"])
    for floor in floor_objects:
        for point in floor["geometry"]["points"]:
            all_points.append(point)
    min_x = min(point[0] for point in all_points)
    max_x = max(point[0] for point in all_points)
    min_y = min(point[1] for point in all_points)
    max_y = max(point[1] for point in all_points)
    room = {
        "id": room_id,
        "name": room_name,
        "source_room_index": room_index,
        "capture_id": capture_id,
        "bounds": [round(min_x, 4), round(min_y, 4), round(max_x, 4), round(max_y, 4)],
        "wall_ids": [wall["id"] for wall in wall_objects],
        "opening_ids": [opening["id"] for opening in opening_objects],
        "object_ids": [obj["id"] for obj in furniture_objects],
        "source_file": source_file,
    }
    measurements: list[dict] = []
    for floor in floor_objects:
        points = floor["geometry"]["points"]
        area = _polygon_area(points)
        measurements.append(
            {
                "id": f"meas-{floor['id']}-area",
                "kind": "floor_area",
                "object_ids": [floor["id"]],
                "value": round(area, 4),
                "units": "m",
                "method": floor["geometry_method"],
                "source_capture_ids": [capture_id],
                "verification_state": "unverified",
                "notes": ["area computed from polygon in canonical project XY plane"],
            }
        )
    for wall in wall_objects:
        geometry = wall["geometry"]
        start, end = geometry["start"], geometry["end"]
        length = math.hypot(end[0] - start[0], end[1] - start[1])
        measurements.append(
            {
                "id": f"meas-{wall['id']}-length",
                "kind": "wall_length",
                "object_ids": [wall["id"]],
                "value": round(length, 4),
                "units": "m",
                "method": wall["geometry_method"],
                "source_capture_ids": [capture_id],
                "verification_state": "unverified",
            }
        )
        measurements.append(
            {
                "id": f"meas-{wall['id']}-height",
                "kind": "wall_height",
                "object_ids": [wall["id"]],
                "value": round(float(geometry["height_m"]), 4),
                "units": "m",
                "method": wall["geometry_method"],
                "source_capture_ids": [capture_id],
                "verification_state": "unverified",
            }
        )
    for opening in opening_objects:
        geometry = opening["geometry"]
        for kind, field in (
            ("opening_width", "width_m"),
            ("opening_height", "height_m"),
            ("opening_sill", "sill_m"),
        ):
            measurements.append(
                {
                    "id": f"meas-{opening['id']}-{kind.split('_')[1]}",
                    "kind": kind,
                    "object_ids": [opening["id"]],
                    "value": round(float(geometry[field]), 4),
                    "units": "m",
                    "method": opening["geometry_method"],
                    "source_capture_ids": [capture_id],
                    "verification_state": "unverified",
                }
            )
    return {
        "objects": all_objects,
        "room": room,
        "measurements": measurements,
        "to_project": to_project,
        "floor_y_native": floor_y,
        "theta": theta,
        "floor_area_m2": round(_polygon_area(floor_objects[0]["geometry"]["points"]), 4),
    }


def _asset_summary(bundle_root: Path) -> dict:
    files = [path for path in bundle_root.rglob("*") if path.is_file()]
    relative = [path.relative_to(bundle_root).as_posix() for path in files]

    def find_json(suffix: str) -> object | None:
        target = suffix.lower()
        for name in relative:
            low = name.lower()
            if low == target or low.endswith("/" + target):
                try:
                    return json.loads((bundle_root / name).read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    return None
        return None

    def json_count(suffix: str) -> int | None:
        document = find_json(suffix)
        return len(document) if isinstance(document, list) else None

    photos = json_count("photos/photos.json")
    if photos is None:
        photos = sum(
            1
            for name in relative
            if (
                name.lower().startswith("photos/")
                or "/photos/" in name.lower()
            )
            and Path(name).suffix.lower() in (".jpg", ".jpeg", ".png")
        )
    depth = json_count("depth/frames.json")
    if depth is None:
        depth = sum(1 for name in relative if name.lower().endswith(".f16z"))
    roomplan_json = [
        name
        for name in relative
        if re.search(r"(^|/)rooms/room-\d+\.json$", name.lower())
    ]
    return {
        "files": len(files),
        "photos": photos,
        "depth_frames": depth,
        "meshes": [name for name in relative if name.lower().endswith((".ply", ".obj"))],
        "roomplan_json": roomplan_json,
        "usdz": [name for name in relative if name.lower().endswith(".usdz")],
        "manifest": any(name.lower().endswith("manifest.json") for name in relative),
        "structure": any(name.lower().endswith("structure.json") for name in relative),
    }


def import_capture(
    project_dir: str | os.PathLike[str],
    capture_id: str,
    *,
    contracts_root: str | os.PathLike[str] | None = None,
) -> dict:
    """Promote and import a queued HouseCapture bundle into the canonical model."""

    directory = Path(project_dir)
    found = inbox.find_capture(directory, capture_id)
    if found is None:
        raise HouseCaptureError(f"capture not found: {capture_id}")
    relative_path, entry = found
    if entry.get("detected_format") != SUPPORTED_FORMAT:
        raise HouseCaptureError(
            f"capture {capture_id} is {entry.get('detected_format') or 'unknown'}, "
            f"not a {SUPPORTED_FORMAT} bundle"
        )
    if entry.get("status") == "ready":
        processed = entry.get("processed_path")
        model_path = directory / layout.MODEL_SUBDIR / "scene.json"
        if processed and (directory / processed).exists() and model_path.is_file():
            return {
                "capture_id": capture_id,
                "status": "unchanged",
                "capture": entry,
                "model_revision": entry.get("model_revision"),
                "rooms": entry.get("imported_rooms", []),
                "assets": entry.get("assets", {}),
            }
    if entry.get("status") not in ("queued", "failed"):
        if entry.get("status") != "queued":
            raise HouseCaptureError(
                f"capture {capture_id} is {entry.get('status')}, cannot import"
            )
    if entry.get("status") == "failed" and not entry.get("raw_path"):
        raise HouseCaptureError(
            f"capture {capture_id} failed validation: {entry.get('error') or 'invalid bundle'}"
        )

    try:
        entry = inbox.promote_capture(directory, capture_id)
    except inbox.InboxError as exc:
        inbox.update_capture_entry(
            directory, relative_path, status="failed", error=str(exc)
        )
        raise HouseCaptureError(str(exc)) from exc
    relative_path = entry.get("relative_path") or relative_path
    inbox.update_capture_entry(directory, relative_path, status="processing", error=None)

    try:
        bundle_root = _extract_source_to_processed(directory, entry)
        discovered = _room_sources(bundle_root)
        if not discovered:
            raise HouseCaptureError(
                "no RoomPlan room JSON found (rooms/room-N.json or structure.json)"
            )
        room_index, room_path, manifest = discovered[0]
        root_manifest = _read_json(bundle_root / "manifest.json") or {}
        declared_format = manifest.get("format") or root_manifest.get("format")
        if isinstance(declared_format, str) and declared_format and declared_format.lower().startswith("house-project/"):
            pass  # outer house-projects wrapper; room format is judged by session manifest
        elif isinstance(declared_format, str) and declared_format and not declared_format.lower().startswith(SUPPORTED_FORMAT):
            raise HouseCaptureError(
                f"unsupported bundle format {declared_format!r}; expected {SUPPORTED_FORMAT}/N"
            )
        unplaced_rooms = [
            child.relative_to(bundle_root).as_posix() for _idx, child, _m in discovered[1:]
        ]
        payload = _read_json(room_path)
        if payload is None:
            raise HouseCaptureError(f"unreadable RoomPlan JSON: {room_path.name}")
        room_name = _room_name(manifest, room_index)
        if room_name.startswith("Room ") and manifest is not root_manifest:
            house = _read_json(bundle_root / "house.json") or {}
            house_rooms = house.get("rooms") if isinstance(house.get("rooms"), list) else []
            for item in house_rooms:
                if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
                    active = item.get("active") if isinstance(item.get("active"), dict) else {}
                    if item.get("id") or active:
                        room_name = item["name"].strip()
                        break
        parsed = _parse_room(
            payload,
            capture_id=capture_id,
            room_index=room_index,
            room_name=room_name,
            source_file=room_path.relative_to(bundle_root).as_posix(),
        )

        model_dir = directory / layout.MODEL_SUBDIR
        scene_path = model_dir / "scene.json"
        transforms_path = model_dir / "transforms.json"
        measurements_path = model_dir / "measurements.json"
        existing_scene = _read_json(scene_path) if scene_path.is_file() else None
        existing_transforms = _read_json(transforms_path) if transforms_path.is_file() else None
        now = _utc_now()
        project_id = _project_id(directory)
        created = now
        revision = 1
        if existing_scene:
            other_captures = {
                capture
                for obj in existing_scene.get("objects", [])
                if isinstance(obj, dict)
                for capture in obj.get("source_capture_ids", [])
                if isinstance(capture, str) and capture != capture_id
            }
            if other_captures:
                raise HouseCaptureError(
                    "project already has a canonical model from another capture "
                    f"({', '.join(sorted(other_captures))}); registration is not built yet"
                )
            created = existing_scene.get("created_utc") or now
            revision = int(existing_scene.get("model_revision") or 1) + 1

        project_type = _read_json(directory / layout.PROJECT_FILE) or {}
        scene_type = project_type.get("scan_type")
        if scene_type != "exterior":
            scene_type = "interior"
        scene = {
            "schema_version": 1,
            "model_revision": revision,
            "project_id": project_id,
            "scan_type": scene_type,
            "units": "m",
            "coordinate_frame": {
                "up": "Z",
                "handedness": "right",
                "units": "m",
                "origin": "first interior capture: dominant walls aligned to X/Y, floor at z=0, room centred",
            },
            "created_utc": created,
            "updated_utc": now,
            "generator": {"name": "piscan", "version": __version__},
            "rooms": [parsed["room"]],
            "objects": parsed["objects"],
        }
        transforms = {
            "schema_version": 1,
            "project_id": project_id,
            "units": "m",
            "project_frame": {"up": "Z", "handedness": "right", "units": "m"},
            "transforms": [
                {
                    "capture_id": capture_id,
                    "source_format": SUPPORTED_FORMAT,
                    "source_version": entry.get("detected_version"),
                    "native_frame": {"up": "Y", "handedness": "right", "units": "m"},
                    "to_project": _flatten_col_major(parsed["to_project"]),
                    "method": "first_capture_room_aligned",
                    "status": "accepted",
                    "residual_m": 0.0,
                    "control_points": [],
                    "created_utc": now,
                    "notes": [
                        "native HouseCapture/ARKit +Y-up converted to project +Z-up",
                        "dominant wall direction aligned to project X/Y; floor at z=0; room centred",
                    ],
                }
            ],
        }
        measurements = {
            "schema_version": 1,
            "project_id": project_id,
            "units": "m",
            "measurements": parsed["measurements"],
        }
        for name, document in (
            ("scene", scene),
            ("transforms", transforms),
            ("measurements", measurements),
        ):
            errors = contracts.validate(name, document, contracts_root)
            if errors:
                raise HouseCaptureError(
                    f"generated {name} document is invalid: " + "; ".join(errors[:4])
                )
        # Preserve existing other transform entries if any (only same capture allowed above).
        if existing_transforms and isinstance(existing_transforms.get("transforms"), list):
            kept = [
                item
                for item in existing_transforms["transforms"]
                if isinstance(item, dict) and item.get("capture_id") != capture_id
            ]
            if kept:
                transforms["transforms"] = kept + transforms["transforms"]
        _atomic_write_json(scene_path, scene)
        _atomic_write_json(transforms_path, transforms)
        _atomic_write_json(measurements_path, measurements)

        assets = _asset_summary(bundle_root)
        imported_room = dict(parsed["room"])
        imported_room["wall_count"] = len(parsed["room"]["wall_ids"])
        imported_room["opening_count"] = len(parsed["room"]["opening_ids"])
        imported_room["object_count"] = len(parsed["room"]["object_ids"])
        imported_room["floor_area_m2"] = parsed["floor_area_m2"]
        entry = inbox.update_capture_entry(
            directory,
            relative_path,
            status="ready",
            error=None,
            processed_path=bundle_root.relative_to(directory).as_posix(),
            imported_utc=now,
            model_revision=revision,
            imported_rooms=[imported_room],
            unplaced_room_files=unplaced_rooms,
            assets=assets,
            measurements_count=len(parsed["measurements"]),
            object_counts={
                "floors": sum(1 for o in parsed["objects"] if o["type"] == "floor"),
                "walls": sum(1 for o in parsed["objects"] if o["type"] == "wall"),
                "openings": sum(1 for o in parsed["objects"] if o["type"] == "opening"),
                "objects": sum(1 for o in parsed["objects"] if o["type"] == "object"),
            },
        )
        return {
            "capture_id": capture_id,
            "status": "ready",
            "capture": entry,
            "model_revision": revision,
            "rooms": [imported_room],
            "unplaced_room_files": unplaced_rooms,
            "assets": assets,
        }
    except Exception as exc:
        try:
            inbox.update_capture_entry(
                directory,
                relative_path,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            pass
        if isinstance(exc, HouseCaptureError):
            raise
        raise HouseCaptureError(f"cannot import {capture_id}: {exc}") from exc
