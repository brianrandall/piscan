"""Local Mac web app: browse projects and preview their point clouds.

A small, offline HTTP server bound to localhost. The browser UI is static
files under ``piscan/ui/`` (vanilla ES modules + a vendored three.js) and
talks only to this server. Nothing here writes into a project; the inbox and
exports are listed read-only.

Routes::

    GET /                                 UI (index.html)
    GET /<asset>                          UI assets (css/js/vendor)
    GET /api/health                       server + data root info
    GET /api/projects                     every project, summarized
    GET /api/projects/<folder>            one project with sessions/inbox/exports/site
    GET /api/projects/<folder>/site       full site.json document (2D plan geometry)
    GET /api/projects/<folder>/site.glb   3D model mesh (Three.js GLTFLoader)
    GET /api/projects/<folder>/sessions/<session>/scan-model   registered geometry
    GET /api/projects/<folder>/model      canonical interior scene.json
    GET /api/projects/<folder>/measurements  canonical measurements.json
    GET /api/projects/<folder>/sessions/<session>/points?max=150000[&frame=N]
                                          PSCNPTS1 binary point sample
    POST /api/projects/<folder>/site/build
                                          refit site.json/glb with given parameters
    POST /api/projects/<folder>/exports/section
                                          save a chosen trunk section export JSON
    POST /api/projects/<folder>/captures/<capture_id>/import
                                          import a queued HouseCapture bundle

The point sample uses the same ``piscan_pi.points`` codec as the Pi viewer so
the browser sees one binary format and the same honest composed/stacked flag.
"""

from __future__ import annotations

import datetime as _datetime
import json
import math
import os
import re
import struct
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, layout

UI_DIR = Path(__file__).resolve().parent / "ui"
DEFAULT_PORT = 5199
DEFAULT_MAX_POINTS = 150_000

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


def _read_json(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _iso_from_mtime(path: Path) -> str | None:
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return None
    return (
        _datetime.datetime.fromtimestamp(stamp, tz=_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _dir_bytes(path: Path) -> tuple[int, int]:
    total = 0
    files = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            candidate = Path(root) / name
            try:
                total += candidate.stat().st_size
            except OSError:
                continue
            files += 1
    return total, files


def _points_codec():
    try:
        from piscan_pi import points as codec
    except ImportError:  # running from a checkout that is not pip-installed
        repo = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(repo / "pi"))
        from piscan_pi import points as codec
    return codec


def _session_summary(session_dir: Path) -> dict:
    metadata = _read_json(session_dir / "metadata.json") or {}
    frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
    raw_files = metadata.get("raw_files") if isinstance(metadata.get("raw_files"), list) else []
    raw_bytes = sum(
        int(item.get("bytes", 0))
        for item in raw_files
        if isinstance(item, dict) and isinstance(item.get("bytes"), (int, float))
    )
    try:
        effective_frame = _points_codec().effective_point_frame(metadata)
    except Exception:  # noqa: BLE001 - listing must survive a missing pi package
        effective_frame = frames.get("point_frame")
    calibration = metadata.get("calibration") if isinstance(metadata.get("calibration"), dict) else {}
    merge_info = calibration.get("merge") if isinstance(calibration.get("merge"), dict) else {}
    merged_count = merge_info.get("placed_count")
    merged_source_count = merge_info.get("source_count")
    return {
        "folder": session_dir.name,
        "name": metadata.get("name") or session_dir.name,
        "session_id": metadata.get("session_id"),
        "source": metadata.get("source"),
        "scan_type": metadata.get("scan_type"),
        "status": metadata.get("status"),
        "created_utc": metadata.get("created_utc"),
        "point_count": metadata.get("point_count"),
        "frame_count": frames.get("frame_count"),
        "point_frame": effective_frame,
        "map_source": frames.get("map_source"),
        "route_source": Path(calibration["registration_report"]).parent.name
        if isinstance(calibration.get("registration_report"), str) else None,
        "merged_scan_count": merged_count if isinstance(merged_count, int) else None,
        "merged_source_count": merged_source_count if isinstance(merged_source_count, int) else None,
        "raw_bytes": raw_bytes,
        "has_preview": (session_dir / "raw" / "frames.bin").is_file(),
    }


def _inbox_entries(project_dir: Path) -> list[dict]:
    from .inbox import list_inbox

    return list_inbox(project_dir)


def _export_entries(project_dir: Path) -> list[dict]:
    exports_dir = project_dir / layout.EXPORTS_SUBDIR
    if not exports_dir.is_dir():
        return []
    index = _read_json(exports_dir / "index.json") or {}
    indexed: dict[str, dict] = {}
    for item in index.get("exports", []) if isinstance(index.get("exports"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("file"), str):
            indexed[item["file"]] = item

    entries: list[dict] = []
    for child in sorted(
        exports_dir.rglob("*"),
        key=lambda item: item.relative_to(exports_dir).as_posix(),
    ):
        if not child.is_file():
            continue
        relative = child.relative_to(exports_dir).as_posix()
        if relative == "index.json" or any(
            part.startswith(".") for part in relative.split("/")
        ):
            continue
        try:
            size = child.stat().st_size
        except OSError:
            continue
        index_item = indexed.get(relative) or indexed.get(child.name)
        merged = {
            "file": relative,
            "format": child.suffix.lstrip(".").lower() or "file",
            "bytes": size,
            "modified_utc": _iso_from_mtime(child),
            "indexed": index_item is not None,
        }
        if index_item is not None:
            for key, value in index_item.items():
                if key not in ("file",):
                    merged[key] = value
        entries.append(merged)
    return entries


def _capture_entries(project_dir: Path) -> list[dict]:
    from .inbox import list_captures

    return list_captures(project_dir)


def _model_summary(project_dir: Path) -> dict | None:
    scene_path = project_dir / layout.MODEL_SUBDIR / "scene.json"
    if not scene_path.is_file():
        return None
    scene = _read_json(scene_path)
    if scene is None:
        return {"scene": True, "error": "unreadable scene.json"}
    objects = scene.get("objects") if isinstance(scene.get("objects"), list) else []
    rooms = scene.get("rooms") if isinstance(scene.get("rooms"), list) else []
    counts: dict[str, int] = {"floor": 0, "wall": 0, "opening": 0, "object": 0}
    for obj in objects:
        if isinstance(obj, dict) and isinstance(obj.get("type"), str):
            counts[obj["type"]] = counts.get(obj["type"], 0) + 1
    transforms_path = project_dir / layout.MODEL_SUBDIR / "transforms.json"
    measurements_path = project_dir / layout.MODEL_SUBDIR / "measurements.json"
    measurements = _read_json(measurements_path) if measurements_path.is_file() else None
    return {
        "scene": True,
        "model_revision": scene.get("model_revision"),
        "scan_type": scene.get("scan_type"),
        "updated_utc": scene.get("updated_utc"),
        "rooms": [
            {
                "id": room.get("id"),
                "name": room.get("name"),
                "source_room_index": room.get("source_room_index"),
                "bounds": room.get("bounds"),
                "walls": len(room.get("wall_ids", [])),
                "openings": len(room.get("opening_ids", [])),
                "objects": len(room.get("object_ids", [])),
            }
            for room in rooms
            if isinstance(room, dict)
        ],
        "counts": counts,
        "transforms": transforms_path.is_file(),
        "measurements": bool(measurements is not None),
        "measurements_count": len(measurements.get("measurements", []))
        if isinstance(measurements, dict)
        else 0,
    }


def _site_summary(project_dir: Path) -> dict | None:
    path = project_dir / "site.json"
    if not path.is_file():
        return None
    document = _read_json(path)
    if document is None:
        return {"file": "site.json", "error": "unreadable site.json"}
    ground = document.get("ground") if isinstance(document.get("ground"), dict) else {}
    canopy = document.get("canopy") if isinstance(document.get("canopy"), dict) else {}
    trees = document.get("trees") if isinstance(document.get("trees"), list) else []
    structures = (
        document.get("structures") if isinstance(document.get("structures"), list) else []
    )
    tree_rows = []
    for tree in trees:
        if not isinstance(tree, dict):
            continue
        platform = tree.get("platform") if isinstance(tree.get("platform"), dict) else {}
        tree_rows.append(
            {
                "id": tree.get("id"),
                "centre": tree.get("centre"),
                "diameter_at_base_m": tree.get("diameter_at_base_m"),
                "measured_top_z": tree.get("measured_top_z"),
                "slices_measured": tree.get("slices_measured"),
                "eccentricity": tree.get("eccentricity"),
                "platform_height_m": platform.get("height_m"),
                "platform_radius_m": platform.get("radius_m"),
                "platform_measured": platform.get("measured"),
                "notes": tree.get("notes", []),
            }
        )
    glb = (project_dir / "site.glb").is_file()
    sessions = document.get("sessions") if isinstance(document.get("sessions"), list) else []
    first_session = sessions[0] if sessions and isinstance(sessions[0], dict) else {}
    return {
        "file": "site.json",
        "source_session": first_session.get("folder"),
        "source_session_id": first_session.get("session_id"),
        "schema_version": document.get("schema_version"),
        "scan_type": document.get("scan_type"),
        "site_name": document.get("site_name"),
        "units": document.get("units"),
        "created_utc": document.get("created_utc"),
        "ground": {
            "method": ground.get("method"),
            "grid_m": ground.get("grid_m"),
            "faces": ground.get("faces"),
            "interpolated": ground.get("interpolated"),
            "z_range": ground.get("z_range"),
        },
        "canopy": {
            "included": canopy.get("included"),
            "faces": canopy.get("faces"),
            "max_z": canopy.get("max_z"),
        },
        "tree_count": len(tree_rows),
        "trees": tree_rows,
        "structure_count": len(structures),
        "glb": glb,
        "fitting": document.get("fitting")
        if isinstance(document.get("fitting"), dict)
        else None,
    }


def project_summary(project_dir: Path) -> dict:
    """Everything the browser shows about one project, read-only."""

    project_dir = Path(project_dir)
    document = _read_json(project_dir / layout.PROJECT_FILE) or {}
    scans_dir = project_dir / layout.SCANS_SUBDIR
    session_dirs = (
        sorted(
            (
                entry
                for entry in scans_dir.iterdir()
                if entry.is_dir() and not entry.name.startswith(".")
            ),
            key=lambda item: item.name,
        )
        if scans_dir.is_dir()
        else []
    )
    sessions = []
    for directory in session_dirs:
        summary = _session_summary(directory)
        summary["status"] = summary.get("status") or document.get("status")
        sessions.append(summary)

    scan_type = document.get("scan_type")
    if not scan_type:
        scan_type = next(
            (session["scan_type"] for session in sessions if session.get("scan_type")),
            None,
        )
    inbox = _inbox_entries(project_dir)
    exports = _export_entries(project_dir)
    site = _site_summary(project_dir)
    model = _model_summary(project_dir)
    captures = _capture_entries(project_dir)
    live_registration = None
    for directory in session_dirs:
        report = _read_json(
            project_dir
            / layout.PROCESSED_SUBDIR
            / "lio"
            / directory.name
            / "report.json"
        )
        if isinstance(report, dict) and report.get("status"):
            live_registration = {
                "folder": directory.name,
                "status": report.get("status"),
                "error": report.get("error"),
            }
            break
    return {
        "folder": project_dir.name,
        "site_id": document.get("site_id"),
        "site_name": document.get("site_name") or project_dir.name,
        "scan_type": scan_type,
        "revision": document.get("revision"),
        "anchor_session_id": document.get("anchor_session_id"),
        "created_utc": document.get("created_utc"),
        "has_project_json": bool(document),
        "sessions": sessions,
        "inbox": inbox,
        "exports": exports,
        "site": site,
        "model": model,
        "captures": captures,
        "live_registration": live_registration,
        "counts": {
            "sessions": len(sessions),
            "inbox": len(inbox),
            "exports": len(exports),
            "has_site": site is not None,
        },
    }


def list_projects(data_root: str | os.PathLike[str]) -> list[dict]:
    root = Path(data_root).expanduser().resolve()
    return [
        project_summary(directory) for directory in layout.iter_project_dirs(root)
    ]


def find_project(data_root: str | os.PathLike[str], folder: str) -> Path | None:
    root = Path(data_root).expanduser().resolve()
    for directory in layout.iter_project_dirs(root):
        if directory.name == folder:
            return directory
    return None


def find_session(project_dir: Path, folder: str) -> Path | None:
    scans_dir = project_dir / layout.SCANS_SUBDIR
    if not scans_dir.is_dir():
        return None
    for entry in scans_dir.iterdir():
        if entry.is_dir() and entry.name == folder and not entry.name.startswith("."):
            return entry
    return None




class PiscanHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        address,
        data_root: str | os.PathLike[str],
        *,
        quiet: bool = False,
        kiosk: bool = False,
        read_only: bool = False,
        kiosk_state_dir: str | os.PathLike[str] | None = None,
        capture_url: str | None = None,
    ):
        self.data_root = Path(data_root).expanduser().resolve()
        self.quiet = quiet
        self.kiosk = bool(kiosk)
        self.read_only = bool(read_only)
        if kiosk_state_dir is None:
            kiosk_state_dir = os.environ.get("PISCAN_KIOSK_STATE_DIR") or (
                Path.home() / ".local" / "state" / "piscan-kiosk"
            )
        self.kiosk_state_dir = Path(kiosk_state_dir).expanduser().resolve()
        self.capture_url = capture_url or (
            "http://127.0.0.1:8787/" if self.kiosk else None
        )
        super().__init__(address, PiscanRequestHandler)


def _site_number(
    value,
    name: str,
    *,
    minimum: float | None = None,
    exclusive_minimum: float | None = None,
    maximum: float | None = None,
    integer: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    if integer:
        if not number.is_integer():
            raise ValueError(f"{name} must be an integer")
        number = int(number)
    if minimum is not None and number < minimum:
        raise ValueError(f"{name} must be >= {minimum:g}")
    if exclusive_minimum is not None and number <= exclusive_minimum:
        raise ValueError(f"{name} must be > {exclusive_minimum:g}")
    if maximum is not None and number > maximum:
        raise ValueError(f"{name} must be <= {maximum:g}")
    return number


_SITE_BUILD_KEYS = {
    "session",
    "max_trunks",
    "max_eccentricity",
    "max_height",
    "max_base_radius",
    "grid",
    "platform_height",
    "include_canopy",
    "include_planes",
    "ground_method",
    "trim",
    "canopy_min",
}


def build_project_site(project_dir: Path, payload: dict) -> dict:
    """Refit site.json/site.glb for a project with validated metric params."""

    project_dir = Path(project_dir)
    if not isinstance(payload, dict):
        raise ValueError("request body must be a JSON object")
    unknown = sorted(set(payload) - _SITE_BUILD_KEYS)
    if unknown:
        raise ValueError("unknown parameter(s): " + ", ".join(unknown))

    from .site_document import (
        SiteError,
        build_site_document,
        select_site_session,
        write_site_outputs,
    )

    project_doc = _read_json(project_dir / layout.PROJECT_FILE) or {}
    scan_type = project_doc.get("scan_type")
    if scan_type == "interior":
        raise ValueError("interior projects do not use exterior site fitting")

    requested = payload.get("session")
    if requested is not None and (
        not isinstance(requested, str) or not requested.strip()
    ):
        raise ValueError("session must be a non-empty folder name")
    try:
        session = select_site_session(
            project_dir, requested=requested.strip() if isinstance(requested, str) else None
        )
    except SiteError as exc:
        raise ValueError(str(exc)) from exc

    session_meta = _read_json(session / "metadata.json") or {}
    if scan_type is None:
        scan_type = session_meta.get("scan_type")
    if scan_type == "interior":
        raise ValueError("interior projects do not use exterior site fitting")

    get = payload.get
    max_trunks = _site_number(get("max_trunks", 60), "max_trunks", minimum=1, maximum=500, integer=True)
    max_eccentricity = _site_number(
        get("max_eccentricity", 2.0), "max_eccentricity",
        exclusive_minimum=0.0, maximum=50.0,
    )
    max_height = _site_number(
        get("max_height", 30.0), "max_height",
        exclusive_minimum=0.0, maximum=200.0,
    )
    max_base_radius = _site_number(
        get("max_base_radius", 2.0), "max_base_radius",
        exclusive_minimum=0.0, maximum=50.0,
    )
    grid = _site_number(get("grid", 1.0), "grid", exclusive_minimum=0.0, maximum=20.0)
    trim = _site_number(get("trim", 0.999), "trim", exclusive_minimum=0.0, maximum=1.0)
    canopy_min = _site_number(
        get("canopy_min", 1.0), "canopy_min", exclusive_minimum=0.0, maximum=50.0,
    )
    platform_value = get("platform_height")
    platform_height = None
    if platform_value is not None:
        platform_height = _site_number(
            platform_value, "platform_height", minimum=0.0, maximum=200.0
        )
    include_canopy = get("include_canopy", True)
    include_planes = get("include_planes", True)
    for name, value in (("include_canopy", include_canopy), ("include_planes", include_planes)):
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be true or false")
    ground_method = get("ground_method", "csf")
    if ground_method not in ("csf", "lowest"):
        raise ValueError("ground_method must be 'csf' or 'lowest'")

    from . import contracts

    try:
        build = build_site_document(
            project_dir.parent.parent,
            session,
            grid=grid,
            canopy_min=canopy_min,
            platform_height=platform_height,
            include_canopy=include_canopy,
            include_planes=include_planes,
            ground_method=ground_method,
            auto_trunks=True,
            max_trunks=int(max_trunks),
            max_eccentricity=max_eccentricity,
            max_height=max_height,
            max_base_radius=max_base_radius,
            trim=trim,
        )
    except SiteError as exc:
        raise ValueError(str(exc)) from exc
    errors = contracts.validate("site_geometry", build.document)
    if errors:
        raise ValueError("site.json would be invalid: " + "; ".join(errors[:4]))
    paths = write_site_outputs(build, project_dir, session_name=session.name)
    result = {
        "ok": True,
        "session": session.name,
        "params": {
            "max_trunks": int(max_trunks),
            "max_eccentricity": max_eccentricity,
            "max_height": max_height,
            "max_base_radius": max_base_radius,
            "grid": grid,
            "trim": trim,
            "platform_height": platform_height,
            "canopy_min": canopy_min,
            "include_canopy": include_canopy,
            "include_planes": include_planes,
            "ground_method": ground_method,
        },
        "site": _site_summary(project_dir),
    }
    if paths.get("skp"):
        result["skp"] = {"file": paths["skp"].name, "bytes": paths["skp"].stat().st_size}
    if paths.get("skp_error"):
        result["skp_error"] = paths["skp_error"]
    return result


class PiscanRequestHandler(BaseHTTPRequestHandler):
    server_version = "piScan-web/0.1"

    @property
    def data_root(self) -> Path:
        return self.server.data_root  # type: ignore[attr-defined]

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - stdlib hook
        if not getattr(self.server, "quiet", False):
            super().log_message(format, *args)

    # -- responses ---------------------------------------------------------- #

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _send_file(self, path: Path) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            self._error(404, "not found")
            return
        content_type = _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    # -- GET ---------------------------------------------------------------- #

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        if path == "/api/health":
            projects = list(layout.iter_project_dirs(self.data_root))
            self._send_json(
                200,
                {
                    "ok": True,
                    "name": "piscan",
                    "version": __version__,
                    "data_root": str(self.data_root),
                    "projects": len(projects),
                    "kiosk": bool(getattr(self.server, "kiosk", False)),
                    "read_only": bool(getattr(self.server, "read_only", False)),
                    "capture_url": getattr(self.server, "capture_url", None),
                },
            )
            return

        if path.rstrip("/") == "/api/projects":
            projects = list_projects(self.data_root)
            self._send_json(
                200,
                {
                    "data_root": str(self.data_root),
                    "projects": projects,
                },
            )
            return

        if path.startswith("/api/projects/"):
            parts = [part for part in path.split("/") if part]
            if len(parts) < 3:
                self._error(404, "not found")
                return
            folder = parts[2]
            project_dir = find_project(self.data_root, folder)
            if project_dir is None:
                self._error(404, f"project not found: {folder}")
                return
            if len(parts) == 3:
                self._send_json(200, project_summary(project_dir))
                return
            if len(parts) == 4 and parts[3] == "site":
                site_path = project_dir / "site.json"
                if not site_path.is_file():
                    self._error(404, f"no site.json in {folder}")
                    return
                document = _read_json(site_path)
                if document is None:
                    self._error(500, f"unreadable site.json in {folder}")
                    return
                self._send_json(200, document)
                return
            if len(parts) == 4 and parts[3] == "site.glb":
                glb_path = project_dir / "site.glb"
                if not glb_path.is_file():
                    self._error(404, f"no site.glb in {folder}")
                    return
                try:
                    body = glb_path.read_bytes()
                except OSError as exc:
                    self._error(500, f"cannot read site.glb: {exc}")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "model/gltf-binary")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if len(parts) == 4 and parts[3] == "model":
                scene_path = project_dir / layout.MODEL_SUBDIR / "scene.json"
                if not scene_path.is_file():
                    self._error(404, f"no model/scene.json in {folder}")
                    return
                document = _read_json(scene_path)
                if document is None:
                    self._error(500, f"unreadable model/scene.json in {folder}")
                    return
                self._send_json(200, document)
                return
            if len(parts) == 4 and parts[3] == "measurements":
                path = project_dir / layout.MODEL_SUBDIR / "measurements.json"
                if not path.is_file():
                    self._error(404, f"no model/measurements.json in {folder}")
                    return
                document = _read_json(path)
                if document is None:
                    self._error(500, f"unreadable model/measurements.json in {folder}")
                    return
                self._send_json(200, document)
                return
            if len(parts) == 6 and parts[3] == "sessions" and parts[5] == "scan-model":
                session = find_session(project_dir, parts[4])
                if session is None:
                    self._error(404, "scan session not found")
                    return
                try:
                    from .scan_model import scan_model
                    body = scan_model(session)
                except ImportError:
                    self._error(503, "Scan modelling needs the Mac reconstruction environment")
                    return
                except (ValueError, OSError, RuntimeError) as exc:
                    self._error(422, str(exc))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            if (
                len(parts) == 6
                and parts[3] == "sessions"
                and parts[5] == "points"
            ):
                self._send_points(project_dir, parts[4], query)
                return
            self._error(404, "not found")
            return

        # Static UI. Only files inside UI_DIR are served; no traversal.
        relative = "index.html" if path in ("", "/") else path.lstrip("/")
        candidate = (UI_DIR / relative).resolve()
        try:
            inside = candidate.is_relative_to(UI_DIR.resolve())
        except ValueError:
            inside = False
        if not inside or not candidate.is_file():
            self._error(404, "not found")
            return
        self._send_file(candidate)

    def _send_points(self, project_dir: Path, session_folder: str, query: dict) -> None:
        session_dir = find_session(project_dir, session_folder)
        if session_dir is None:
            self._error(404, f"session not found: {session_folder}")
            return
        try:
            max_points = int(query.get("max", [DEFAULT_MAX_POINTS])[0])
        except ValueError:
            self._error(400, "max must be an integer")
            return
        if max_points < 1:
            self._error(400, "max must be >= 1")
            return

        raw = session_dir / "raw" / "frames.bin"
        if not raw.is_file():
            self._error(404, f"{session_folder} has no previewable raw/frames.bin")
            return

        frame_param = query.get("frame", [None])[0]
        frame_index: int | None = None
        if frame_param is not None:
            try:
                frame_index = int(frame_param)
            except ValueError:
                self._error(400, "frame must be an integer")
                return
            if frame_index < 0:
                self._error(400, "frame must be >= 0")
                return

        codec = _points_codec()
        try:
            if frame_index is None:
                sample = codec.sample_points(
                    session_dir, max_points=max_points, even=True
                )
            else:
                sample = codec.sample_frame(
                    session_dir, frame_index, max_points=max_points
                )
            session_frames = codec.session_frame_count(session_dir)
        except IndexError as exc:
            self._error(404, str(exc))
            return
        except (OSError, ValueError) as exc:
            self._error(500, f"cannot decode raw payload: {exc}")
            return
        except Exception as exc:  # noqa: BLE001 - RecorderError lives in pi/
            self._error(500, f"cannot decode raw payload: {exc}")
            return

        body = sample.data
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Point-Count", str(sample.count))
        self.send_header("X-Point-Truncated", "1" if sample.truncated else "0")
        self.send_header("X-Preview-Posed", "1" if sample.composed else "0")
        self.send_header(
            "X-Preview-Frames", f"{sample.posed_frames}/{sample.total_frames}"
        )
        self.send_header("X-Preview-Point-Frame", str(sample.point_frame or ""))
        self.send_header("X-Preview-Frame-Index", "-1" if frame_index is None else str(frame_index))
        self.send_header("X-Session-Frames", str(session_frames))
        self.end_headers()
        self.wfile.write(body)


    # -- POST --------------------------------------------------------------- #

    _EXPORT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}\.json$")
    _MAX_EXPORT_BYTES = 5_000_000

    _MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024

    def _post_kiosk_desktop(self) -> None:
        if not getattr(self.server, "kiosk", False):
            self._error(404, "kiosk mode is not enabled")
            return
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            self._error(403, "Desktop control is only available on the local touchscreen")
            return
        origin = self.headers.get("Origin")
        if origin:
            try:
                origin_host = (urlparse(origin).hostname or "").lower()
            except ValueError:
                origin_host = ""
            if origin_host not in ("127.0.0.1", "localhost", "::1"):
                self._error(403, "Desktop control is only available on the local touchscreen")
                return
        state_dir = getattr(self.server, "kiosk_state_dir", None)
        if state_dir is None:
            self._error(503, "kiosk state directory is not configured")
            return
        pidfile = state_dir / "chromium.pid"
        if not pidfile.is_file():
            self._error(409, "piScan kiosk is not running")
            return
        try:
            state_dir.mkdir(parents=True, exist_ok=True)
            temporary = state_dir / f".close-{os.getpid()}-{int(_datetime.datetime.now().timestamp() * 1000)}"
            temporary.write_text("desktop\n", encoding="utf-8")
            os.replace(temporary, state_dir / "close.request")
        except OSError as exc:
            self._error(500, f"cannot request desktop: {exc}")
            return
        self._send_json(200, {"ok": True, "action": "show-desktop"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook
        parsed = urlparse(self.path)
        path = unquote(parsed.path).rstrip("/")
        parts = [part for part in path.split("/") if part]

        if path == "/api/kiosk/desktop":
            self._post_kiosk_desktop()
            return

        if getattr(self.server, "read_only", False):
            self._error(
                403,
                "read-only Pi project mirror — edit/import on the Mac; updates publish to the Pi mirror",
            )
            return

        if (
            len(parts) == 6
            and parts[0] == "api"
            and parts[1] == "projects"
            and parts[3] == "captures"
            and parts[5] == "import"
        ):
            project_dir = find_project(self.data_root, parts[2])
            if project_dir is None:
                self._error(404, f"project not found: {parts[2]}")
                return
            capture_id = parts[4]
            from .housecapture import HouseCaptureError, import_capture

            try:
                result = import_capture(project_dir, capture_id)
            except HouseCaptureError as exc:
                message = str(exc)
                status = 404 if "capture not found" in message else 400
                self._error(status, message)
                return
            except Exception as exc:  # noqa: BLE001 - report importer failure
                self._error(500, f"import failed: {exc}")
                return
            self._send_json(200, result)
            return

        if (
            len(parts) == 5
            and parts[0] == "api"
            and parts[1] == "projects"
            and parts[3] == "site"
            and parts[4] == "build"
        ):
            project_dir = find_project(self.data_root, parts[2])
            if project_dir is None:
                self._error(404, f"project not found: {parts[2]}")
                return
            self._post_site_build(project_dir)
            return

        if (
            len(parts) == 5
            and parts[0] == "api"
            and parts[1] == "projects"
            and parts[3] == "exports"
            and parts[4] == "section"
        ):
            project_dir = find_project(self.data_root, parts[2])
            if project_dir is None:
                self._error(404, f"project not found: {parts[2]}")
                return
            self._post_section_export(project_dir)
            return

        if (
            len(parts) == 5
            and parts[0] == "api"
            and parts[1] == "projects"
            and parts[3] == "inbox"
            and parts[4] == "scan"
        ):
            project_dir = find_project(self.data_root, parts[2])
            if project_dir is None:
                self._error(404, f"project not found: {parts[2]}")
                return
            from .inbox import InboxError, scan_inbox

            try:
                result = scan_inbox(project_dir)
            except (InboxError, OSError) as exc:
                self._error(500, f"cannot scan inbox: {exc}")
                return
            self._send_json(200, result)
            return

        if (
            len(parts) == 6
            and parts[0] == "api"
            and parts[1] == "projects"
            and parts[3] == "inbox"
        ):
            project_dir = find_project(self.data_root, parts[2])
            if project_dir is None:
                self._error(404, f"project not found: {parts[2]}")
                return
            source = parts[4]
            filename = parts[5]
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                self._error(400, "invalid Content-Length")
                return
            if length <= 0:
                self._error(400, "empty upload")
                return
            if length > self._MAX_UPLOAD_BYTES:
                self._error(413, "upload exceeds the 8 GB limit")
                return
            from .inbox import (
                InboxConflict,
                InboxError,
                InboxNameError,
                store_upload,
            )

            try:
                entry = store_upload(
                    project_dir, source, filename, self.rfile, length
                )
            except InboxNameError as exc:
                self._error(400, str(exc))
                return
            except InboxConflict as exc:
                self._error(409, str(exc))
                return
            except InboxError as exc:
                self._error(400, str(exc))
                return
            except OSError as exc:
                self._error(500, f"cannot store upload: {exc}")
                return
            self._send_json(
                201, {"file": entry["relative_path"], "entry": entry}
            )
            return

        self._error(404, "not found")

    _MAX_SITE_REQUEST_BYTES = 100_000

    def _post_site_build(self, project_dir: Path) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error(400, "invalid Content-Length")
            return
        if length <= 0:
            self._error(400, "empty request body")
            return
        if length > self._MAX_SITE_REQUEST_BYTES:
            self._error(413, "site build request is too large")
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(400, f"invalid JSON: {exc}")
            return
        try:
            result = build_project_site(project_dir, payload)
        except ValueError as exc:
            self._error(400, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - report fitting failure
            self._error(500, f"site fit failed: {exc}")
            return
        self._send_json(200, result)

    def _post_section_export(self, project_dir: Path) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error(400, "invalid Content-Length")
            return
        if length <= 0:
            self._error(400, "empty request body")
            return
        if length > self._MAX_EXPORT_BYTES:
            self._error(413, "section export is too large")
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(400, f"invalid JSON: {exc}")
            return
        if not isinstance(payload, dict):
            self._error(400, "request body must be a JSON object")
            return
        name = payload.get("name")
        document = payload.get("document")
        if not isinstance(name, str) or not self._EXPORT_NAME.match(name):
            self._error(400, "name must be a plain .json filename")
            return
        if not isinstance(document, dict):
            self._error(400, "document must be a JSON object")
            return
        if document.get("kind") != "site-trunk-section":
            self._error(400, "document kind must be site-trunk-section")
            return

        text = json.dumps(document, indent=2) + "\n"
        data = text.encode("utf-8")
        sections_dir = project_dir / layout.EXPORTS_SUBDIR / "sections"
        try:
            sections_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._error(500, f"cannot create exports/sections: {exc}")
            return
        target = sections_dir / name
        relative = f"sections/{name}"
        if target.exists():
            try:
                existing = target.read_bytes()
            except OSError as exc:
                self._error(500, f"cannot read existing export: {exc}")
                return
            if existing == data:
                self._send_json(
                    200,
                    {"file": relative, "bytes": len(data), "unchanged": True},
                )
                return
            self._error(409, f"export already exists with different content: {relative}")
            return

        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{name}.", dir=sections_dir
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
        self._send_json(
            201,
            {
                "file": relative,
                "bytes": len(data),
                "project": project_dir.name,
            },
        )


def create_server(
    data_root: str | os.PathLike[str],
    *,
    port: int = DEFAULT_PORT,
    quiet: bool = False,
    kiosk: bool = False,
    read_only: bool = False,
    kiosk_state_dir: str | os.PathLike[str] | None = None,
    capture_url: str | None = None,
) -> PiscanHTTPServer:
    """Build the localhost-only server (caller runs ``serve_forever``)."""

    return PiscanHTTPServer(
        ("127.0.0.1", port),
        data_root,
        quiet=quiet,
        kiosk=kiosk,
        read_only=read_only,
        kiosk_state_dir=kiosk_state_dir,
        capture_url=capture_url,
    )


def serve_web(
    data_root: str | os.PathLike[str],
    *,
    port: int = DEFAULT_PORT,
    quiet: bool = False,
    kiosk: bool = False,
    read_only: bool = False,
    kiosk_state_dir: str | os.PathLike[str] | None = None,
    capture_url: str | None = None,
) -> int:
    root = Path(data_root).expanduser().resolve()
    server = create_server(
        root,
        port=port,
        quiet=quiet,
        kiosk=kiosk,
        read_only=read_only,
        kiosk_state_dir=kiosk_state_dir,
        capture_url=capture_url,
    )
    host, actual_port = server.server_address[:2]
    print(f"piScan web app: http://{host}:{actual_port}/  (data root: {root})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
