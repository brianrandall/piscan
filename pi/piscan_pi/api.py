"""Loopback HTTP API and touch UI for the Pi.

Deliberately small and dependency-free (``http.server`` only), and deliberately
bound to loopback by default: the Pi must not expose a public listener without
explicit approval. ``--allow-non-loopback`` exists so the decision is conscious
rather than accidental.

Pages (served from ``piscan_pi/ui/``)::

    GET  /                              touch UI (static, no build step)
    GET  /app.js, /app.css

Data::

    GET  /health                        version, data root, free space
    GET  /projects                      sessions grouped by site_id (UI projects)
    GET  /sessions[?complete=1]         list sessions (incl. still-recording)
    GET  /sessions/<folder>             one session: metadata + verification
    GET  /sessions/<folder>/points      PSCNPTS1 binary point sample
    POST /sessions                      record a session (JSON body, 201)
    GET  /captures                     the active live capture, if any
    POST /captures                      start a background capture (202)
    POST /captures/stop                 Stop & Save the active capture (200)
    POST /captures/abort                discard the active capture (200)

``/captures`` is the live path: the recording runs in its own thread, so closing
the UI or losing the network does not interrupt it. ``/sessions`` remains the
batch path (record to completion, then answer) for tests and one-shot runs.

Errors are ``{"error": "..."}`` with a 4xx/5xx status.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .capture import CaptureActive, CaptureError, CaptureManager, SensorUnavailable
from .l2_control import SensorCommandError, start_sensor, stop_sensor
from .points import (
    DEFAULT_MAX_POINTS,
    sample_frame,
    sample_points,
    session_frame_count,
)
from .recorder import RAW_RELATIVE, RecorderError, SessionExists, record_session
from .replay import ReplayError, record_replay
from .simulator import synthetic_frames
from .verify import verify_session

#: Verification hashes every raw byte, so it is cached per session. Sessions
#: are immutable once COMPLETE, and the key includes the manifest's mtime/size,
#: so a rewritten session is re-verified rather than trusted.
_VERIFY_CACHE: dict[tuple[str, int, int], bool] = {}
_VERIFY_LOCK = threading.Lock()
_VERIFY_CACHE_MAX = 512

#: Sampled point blobs, keyed by session + raw stat + limits. A 200k-point blob
#: is ~2.4 MB, so only a handful are kept.
_SAMPLE_CACHE: dict[tuple[str, int, int, int, int, int], object] = {}
_SAMPLE_LOCK = threading.Lock()
_SAMPLE_CACHE_MAX = 6

MAX_BODY = 64 * 1024
MAX_FRAMES = 20_000
MAX_POINTS_PER_FRAME = 50_000
MAX_LINKS = 32
LOOPBACK = ("127.0.0.1", "::1", "localhost")
_FOLDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
_UI_DIR = Path(__file__).resolve().with_name("ui")

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/touch-keyboard.js": ("touch-keyboard.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}


@dataclass
class ServerState:
    data_root: Path
    source: str = "synthetic"
    sensor: dict | None = None
    captures: CaptureManager | None = None
    scan_type: str | None = None
    warmup_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.captures is None:
            self.captures = CaptureManager(self.data_root)
        raw = (self.sensor or {}).get("warmup_seconds", self.warmup_seconds)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 60.0
        if not (value >= 0.0) or value != value or value > 3600:
            value = 60.0
        self.warmup_seconds = value


# --------------------------------------------------------------------------- #
# session helpers
# --------------------------------------------------------------------------- #


_STAGING_SUFFIX = re.compile(r"\.\d+\.[0-9a-f]{8}$")


def _staging_base(name: str) -> str:
    """Strip the ``.<pid>.<hex>`` uniqueness suffix the recorder appends."""

    return _STAGING_SUFFIX.sub("", name)


def _list_sessions(data_root: Path, *, complete_only: bool) -> list[dict]:
    rows: list[dict] = []

    scans = data_root / "scans"
    if scans.is_dir():
        for entry in sorted(scans.iterdir(), key=lambda item: item.name):
            if not entry.is_dir():
                continue
            metadata_path = entry / "metadata.json"
            if not metadata_path.is_file():
                continue
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(metadata, dict):
                continue

            status = metadata.get("status")
            marker = (entry / "COMPLETE").is_file()
            if complete_only and not (status == "complete" and marker):
                continue

            rows.append(
                {
                    "folder": entry.name,
                    "relative_path": f"scans/{entry.name}",
                    "session_id": metadata.get("session_id"),
                    "site_id": metadata.get("site_id"),
                    "name": metadata.get("name"),
                    "source": metadata.get("source"),
                    "created_utc": metadata.get("created_utc"),
                    "status": status,
                    "complete_marker": marker,
                    "points": metadata.get("point_count"),
                    "in_progress": False,
                }
            )

    if not complete_only:
        staging = data_root / ".in-progress"
        if staging.is_dir():
            for entry in sorted(staging.iterdir(), key=lambda item: item.name):
                if not entry.is_dir() or not (entry / "raw" / "frames.bin").is_file():
                    continue
                base = _staging_base(entry.name)
                rows.append(
                    {
                        "folder": entry.name,
                        "relative_path": f".in-progress/{entry.name}",
                        "session_id": None,
                        "site_id": None,
                        "name": base.split("--")[0].replace("_", " "),
                        "source": None,
                        "created_utc": None,
                        "status": "in_progress",
                        "complete_marker": False,
                        "points": None,
                        "in_progress": True,
                    }
                )

    return rows


def _list_projects(data_root: Path) -> list[dict]:
    """Group completed sessions into projects (one per ``site_id``).

    The Pi has no ``site.json`` — that catalog is Mac-derived — so a project is
    simply the set of sessions sharing a ``site_id``. A project exists because
    scans exist; there is nothing to create up front.
    """

    groups: dict[str, list[dict]] = {}

    scans = data_root / "scans"
    if not scans.is_dir():
        return []

    for entry in sorted(scans.iterdir(), key=lambda item: item.name):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        metadata_path = entry / "metadata.json"
        if not metadata_path.is_file():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(metadata, dict):
            continue

        site_id = metadata.get("site_id")
        if not isinstance(site_id, str) or not site_id:
            continue

        points = metadata.get("point_count")
        groups.setdefault(site_id, []).append(
            {
                "folder": entry.name,
                "name": metadata.get("name"),
                "created_utc": metadata.get("created_utc"),
                "source": metadata.get("source"),
                "scan_type": metadata.get("scan_type"),
                "points": points if isinstance(points, int) else 0,
                "verified": (metadata.get("status") == "complete")
                and (entry / "COMPLETE").is_file(),
            }
        )

    projects: list[dict] = []
    for site_id, sessions in groups.items():
        sessions.sort(
            key=lambda row: (str(row["created_utc"] or ""), row["folder"])
        )
        first = sessions[0]
        latest = sessions[-1]
        projects.append(
            {
                "site_id": site_id,
                "name": first["name"] or first["folder"],
                "sessions": len(sessions),
                "points": sum(row["points"] for row in sessions),
                "created_utc": first["created_utc"],
                "last_utc": latest["created_utc"],
                "folder": latest["folder"],
                "source": latest["source"],
                # One project, one type: the first scan that stated it wins.
                "scan_type": next(
                    (
                        row["scan_type"]
                        for row in sessions
                        if row.get("scan_type")
                    ),
                    None,
                ),
                "verified": all(row["verified"] for row in sessions),
            }
        )

    projects.sort(
        key=lambda project: (str(project["last_utc"] or ""), project["site_id"]),
        reverse=True,
    )
    return projects


def _verified(session_dir: Path) -> bool:
    manifest = session_dir / "manifest.sha256"
    try:
        stat = manifest.stat()
    except OSError:
        return False

    key = (str(session_dir), stat.st_mtime_ns, stat.st_size)
    with _VERIFY_LOCK:
        cached = _VERIFY_CACHE.get(key)
    if cached is not None:
        return cached

    ok = verify_session(session_dir).ok
    # Only cache successes. A session can be polled while rsync is still
    # writing it (rsync -a preserves mtimes, so the manifest looks unchanged),
    # and caching that failure would stick for the life of the process.
    if ok:
        with _VERIFY_LOCK:
            if len(_VERIFY_CACHE) >= _VERIFY_CACHE_MAX:
                _VERIFY_CACHE.clear()
            _VERIFY_CACHE[key] = True
    return ok


def _cached_sample(
    session_dir: Path, *, max_points: int, stride: int, frame: int | None = None
):
    raw = session_dir / RAW_RELATIVE
    try:
        stat = raw.stat()
    except OSError:
        if frame is not None:
            return sample_frame(session_dir, frame, max_points=max_points)
        return sample_points(session_dir, max_points=max_points, stride=stride, even=True)

    key = (
        str(session_dir),
        stat.st_mtime_ns,
        stat.st_size,
        max_points,
        stride,
        -1 if frame is None else frame,
    )
    with _SAMPLE_LOCK:
        cached = _SAMPLE_CACHE.get(key)
    if cached is not None:
        return cached

    if frame is not None:
        sample = sample_frame(session_dir, frame, max_points=max_points)
    else:
        sample = sample_points(session_dir, max_points=max_points, stride=stride, even=True)
    with _SAMPLE_LOCK:
        if len(_SAMPLE_CACHE) >= _SAMPLE_CACHE_MAX:
            _SAMPLE_CACHE.clear()
        _SAMPLE_CACHE[key] = sample
    return sample


def _resolve_session(data_root: Path, folder: object) -> Path | None:
    if not isinstance(folder, str) or not _FOLDER.match(folder) or ".." in folder:
        return None

    final = data_root / "scans" / folder
    if final.is_dir() and final.name == folder:
        return final

    live = data_root / ".in-progress" / folder
    if live.is_dir() and live.name == folder:
        return live
    return None


def _positive_int(value: object, default: int) -> int | None:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


# --------------------------------------------------------------------------- #
# recording
# --------------------------------------------------------------------------- #


def _capture_payload(state: ServerState, body: dict) -> tuple[int, dict]:
    """Start a background capture (``POST /captures``)."""

    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        return 400, {"error": "name is required"}

    source = body.get("source") or state.source
    if source not in ("synthetic", "replay", "live"):
        return 400, {"error": f"unknown source {source!r}"}

    link = body.get("link") or ()
    if isinstance(link, str):
        link = [link]
    if not isinstance(link, (list, tuple)):
        return 400, {"error": "link must be a session id or a list of them"}
    if len(link) > MAX_LINKS:
        return 400, {"error": f"link accepts at most {MAX_LINKS} session ids"}
    if not all(isinstance(item, str) and item for item in link):
        return 400, {"error": "link entries must be non-empty strings"}

    options: dict = {}
    if source == "synthetic":
        frames = _positive_int(body.get("frames"), 60)
        points = _positive_int(body.get("points"), 100)
        seed = _positive_int(body.get("seed"), 7)
        rate = body.get("rate", 10.0)
        if frames is None:
            return 400, {"error": "frames must be a positive integer"}
        if points is None:
            return 400, {"error": "points must be a positive integer"}
        if seed is None:
            return 400, {"error": "seed must be a positive integer"}
        if frames > MAX_FRAMES:
            return 400, {"error": f"frames must be <= {MAX_FRAMES}"}
        if points > MAX_POINTS_PER_FRAME:
            return 400, {"error": f"points must be <= {MAX_POINTS_PER_FRAME}"}
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate <= 0:
            return 400, {"error": "rate must be a positive number"}
        options.update(frames=frames, points=points, seed=seed, rate_hz=float(rate))
    elif source == "replay":
        replay_from = body.get("replay_from")
        if not isinstance(replay_from, str) or not replay_from:
            return 400, {"error": "replay_from is required when source is replay"}
        repeat = _positive_int(body.get("repeat"), 1)
        max_frames = body.get("max_frames")
        if max_frames is not None:
            max_frames = _positive_int(max_frames, 1)
            if max_frames is None:
                return 400, {"error": "max_frames must be a positive integer"}
        if repeat is None:
            return 400, {"error": "repeat must be a positive integer"}
        options.update(replay_from=replay_from, repeat=repeat, max_frames=max_frames)

    scan_type = body.get("scan_type") or state.scan_type
    if scan_type is not None and scan_type not in ("exterior", "interior"):
        return 400, {"error": "scan_type must be 'exterior' or 'interior'"}

    realtime = body.get("realtime")
    if realtime is not None and not isinstance(realtime, bool):
        return 400, {"error": "realtime must be a boolean"}

    try:
        status = state.captures.start(  # type: ignore[union-attr]
            name=name,
            source=source,
            sensor=state.sensor,
            site_id=body.get("site_id"),
            session_id=body.get("session_id"),
            linked_session_ids=tuple(link),
            notes=body.get("notes"),
            scan_type=scan_type,
            realtime=True if realtime is None else realtime,
            **options,
        )
    except SensorUnavailable as exc:
        return 503, {"error": str(exc)}
    except CaptureActive as exc:
        return 409, {"error": str(exc)}
    except (CaptureError, RecorderError, SessionExists, ReplayError) as exc:
        return 400, {"error": str(exc)}

    return 202, status.as_dict()


def _record_payload(state: ServerState, body: dict) -> tuple[int, dict]:
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        return 400, {"error": "name is required"}

    source = body.get("source") or state.source
    if source not in ("synthetic", "replay", "live"):
        return 400, {"error": f"unknown source {source!r}"}

    repeat = _positive_int(body.get("repeat"), 1)
    if repeat is None:
        return 400, {"error": "repeat must be a positive integer"}

    max_frames = body.get("max_frames")
    if max_frames is not None:
        max_frames = _positive_int(max_frames, 1)
        if max_frames is None:
            return 400, {"error": "max_frames must be a positive integer"}

    common = {
        "name": name,
        "site_id": body.get("site_id"),
        "session_id": body.get("session_id"),
        "linked_session_ids": body.get("link") or (),
        "notes": body.get("notes"),
    }

    try:
        if source == "replay" or body.get("replay_from"):
            replay_from = body.get("replay_from")
            if not isinstance(replay_from, str) or not replay_from:
                return 400, {"error": "replay_from is required when source is replay"}
            session = record_replay(
                state.data_root,
                replay_from,
                max_frames=max_frames,
                repeat=repeat,
                **common,
            )
        else:
            frames = _positive_int(body.get("frames"), 1)
            points = _positive_int(body.get("points"), 100)
            seed = _positive_int(body.get("seed"), 7)
            rate = body.get("rate", 10.0)
            if frames is None:
                return 400, {"error": "frames must be a positive integer"}
            if points is None:
                return 400, {"error": "points must be a positive integer"}
            if frames > MAX_FRAMES:
                return 400, {"error": f"frames must be <= {MAX_FRAMES}"}
            if points > MAX_POINTS_PER_FRAME:
                return 400, {"error": f"points must be <= {MAX_POINTS_PER_FRAME}"}
            if seed is None:
                return 400, {"error": "seed must be a positive integer"}
            if isinstance(rate, bool) or not isinstance(rate, (int, float)) or rate <= 0:
                return 400, {"error": "rate must be a positive number"}
            session = record_session(
                state.data_root,
                synthetic_frames(
                    frames=frames,
                    points_per_frame=points,
                    rate_hz=float(rate),
                    seed=seed,
                ),
                source=source,
                **common,
            )
    except SessionExists as exc:
        return 409, {"error": str(exc)}
    except (RecorderError, ReplayError, ValueError, OSError) as exc:
        return 400, {"error": str(exc)}

    check = verify_session(session.path)
    return 201, {
        "folder": session.folder,
        "relative_path": session.relative_path,
        "session_id": session.session_id,
        "site_id": session.site_id,
        "source": session.source,
        "status": session.status,
        "frames": session.frame_count,
        "points": session.point_count,
        "raw_bytes": session.raw_bytes,
        "raw_sha256": session.raw_sha256,
        "verified": check.ok,
        "errors": check.errors,
    }


# --------------------------------------------------------------------------- #
# handler
# --------------------------------------------------------------------------- #


class Handler(BaseHTTPRequestHandler):
    state: ServerState
    server_version = f"piscan-pi/{__version__}"

    # -- helpers ------------------------------------------------------------ #

    def _send(self, status: int, payload: dict) -> None:
        body = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send(status, {"error": message})

    def _send_file(self, name: str, content_type: str) -> None:
        path = _UI_DIR / name
        try:
            body = path.read_bytes()
        except OSError:
            self._error(500, f"UI asset missing: {name}")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib hook
        print(f"api: {self.address_string()} {fmt % args}", file=sys.stderr)

    # -- GET ---------------------------------------------------------------- #

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)

        if parsed.path in STATIC_FILES:
            self._send_file(*STATIC_FILES[parsed.path])
            return
        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return

        parts = [part for part in parsed.path.split("/") if part]

        if parts == ["health"]:
            usage = shutil.disk_usage(self.state.data_root)
            capture_status = self.state.captures.status()  # type: ignore[union-attr]
            self._send(
                200,
                {
                    "status": "ok",
                    "version": __version__,
                    "data_root": str(self.state.data_root),
                    "default_source": self.state.source,
                    "disk_free_bytes": usage.free,
                    "capture": capture_status.state,
                    "warmup_seconds": self.state.warmup_seconds,
                },
            )
            return

        if parts == ["captures"]:
            self._send(200, self.state.captures.status().as_dict())  # type: ignore[union-attr]
            return

        if parts == ["projects"]:
            self._send(
                200,
                {
                    "data_root": str(self.state.data_root),
                    "projects": _list_projects(self.state.data_root),
                },
            )
            return

        if parts == ["sessions"]:
            complete = query.get("complete", ["0"])[0] not in ("0", "", "false")
            rows = _list_sessions(self.state.data_root, complete_only=complete)
            for row in rows:
                if row["in_progress"]:
                    row["verified"] = False
                    continue
                row["verified"] = _verified(
                    self.state.data_root / row["relative_path"]
                )
            self._send(200, {"data_root": str(self.state.data_root), "sessions": rows})
            return

        if len(parts) == 2 and parts[0] == "sessions":
            folder = parts[1]
            session_path = _resolve_session(self.state.data_root, folder)
            if session_path is None:
                self._error(404, f"session not found: {folder}")
                return
            in_progress = session_path.parent.name == ".in-progress"
            if in_progress:
                # A session still being written has no manifest yet; hashing it
                # would be wasted work and would always report "unverified".
                check = None
                try:
                    metadata = json.loads(
                        (session_path / "metadata.json").read_text(encoding="utf-8")
                    )
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    metadata = None
                payload = {
                    "session": metadata if isinstance(metadata, dict) else None,
                    "verification": {"path": str(session_path), "ok": False,
                                     "errors": [], "warnings": [], "in_progress": True},
                    "in_progress": True,
                }
            else:
                check = verify_session(session_path)
                payload = {
                    "session": check.metadata,
                    "verification": check.as_dict(),
                    "in_progress": False,
                }
            if payload["session"] is None:
                payload["session"] = {"name": folder.split("--")[0].replace("_", " ")}
            self._send(200, payload)
            return

        if len(parts) == 3 and parts[0] == "sessions" and parts[2] == "points":
            self._send_points(parts[1], query)
            return

        if parts == ["ui"]:
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return

        self._error(404, "not found")

    def _send_points(self, folder: str, query: dict) -> None:
        session_path = _resolve_session(self.state.data_root, folder)
        if session_path is None:
            self._error(404, f"session not found: {folder}")
            return

        try:
            max_points = int(query.get("max", [DEFAULT_MAX_POINTS])[0])
            stride = int(query.get("stride", [1])[0])
        except ValueError:
            self._error(400, "max and stride must be integers")
            return
        if max_points < 1 or stride < 1:
            self._error(400, "max and stride must be >= 1")
            return

        frame_param = query.get("frame", [None])[0]
        frame: int | None = None
        if frame_param is not None:
            try:
                frame = int(frame_param)
            except ValueError:
                self._error(400, "frame must be an integer")
                return
            if frame < 0:
                self._error(400, "frame must be >= 0")
                return

        raw = session_path / "raw" / "frames.bin"
        try:
            stat = raw.stat()
        except OSError:
            found = []
            payload_dir = session_path / "raw"
            if payload_dir.is_dir():
                found = sorted(item.name for item in payload_dir.iterdir() if item.is_file())
            hint = f" (found {', '.join(found)})" if found else ""
            self._error(
                404,
                f"{folder} has no previewable {RAW_RELATIVE}{hint}: only "
                "piscan-frames-v1 sessions can be previewed",
            )
            return

        etag = f'"{stat.st_size}-{stat.st_mtime_ns}-{max_points}-{stride}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return

        try:
            sample = _cached_sample(
                session_path, max_points=max_points, stride=stride, frame=frame
            )
        except IndexError as exc:
            self._error(404, str(exc))
            return
        except (OSError, RecorderError) as exc:
            self._error(500, f"cannot decode raw payload: {exc}")
            return

        body = sample.data
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Point-Count", str(sample.count))
        self.send_header("X-Point-Truncated", "1" if sample.truncated else "0")
        # Whether the preview was placed in the world, and how many frames
        # carried a pose. 0 means "stacked at the origin": honest, but a blob.
        self.send_header("X-Preview-Posed", "1" if sample.composed else "0")
        self.send_header(
            "X-Preview-Frames", f"{sample.posed_frames}/{sample.total_frames}"
        )
        self.send_header("X-Preview-Frame-Index", "-1" if frame is None else str(frame))
        # The session's own frame count, whatever this response sampled.
        self.send_header("X-Session-Frames", str(session_frame_count(session_path)))
        self.end_headers()
        self.wfile.write(body)

    # -- POST --------------------------------------------------------------- #

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook
        path = urlparse(self.path).path.rstrip("/") or "/"

        if path in ("/sensor/start", "/sensor/standby"):
            active = self.state.captures.status()  # type: ignore[union-attr]
            if active.state in ("starting", "recording"):
                self._error(409, f"a capture is running: {active.folder}")
                return
            try:
                if path.endswith("start"):
                    ack = start_sensor(self.state.sensor or {})
                else:
                    ack = stop_sensor(self.state.sensor or {})
            except SensorCommandError as exc:
                self._error(503, str(exc))
                return
            self._send(
                200,
                {
                    "ok": True,
                    "action": "start" if path.endswith("start") else "standby",
                    "warmup_seconds": self.state.warmup_seconds,
                    "ack": ack,
                },
            )
            return

        if path in ("/captures/stop", "/captures/abort"):
            active = self.state.captures.status()  # type: ignore[union-attr]
            was_live = active.source == "live"
            actor = self.state.captures.stop if path.endswith("stop") else self.state.captures.abort  # type: ignore[union-attr]
            try:
                status = actor()
            except CaptureError as exc:
                self._error(409, str(exc))
                return
            if was_live and (self.state.sensor or {}).get("sensor_ip"):
                try:
                    stop_sensor(self.state.sensor or {}, timeout=2.0)
                except SensorCommandError as exc:
                    # The capture is already saved; report the standby failure
                    # so the UI/journal can show the L2 may still be streaming.
                    print(
                        f"sensor standby failed after {path}: {exc}",
                        file=sys.stderr,
                        flush=True,
                    )
            self._send(200, status.as_dict())
            return

        if path not in ("/sessions", "/captures"):
            self._error(404, "not found")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error(400, "invalid Content-Length")
            return
        if length <= 0:
            self._error(400, "JSON body required")
            return
        if length > MAX_BODY:
            self._error(413, f"body larger than {MAX_BODY} bytes")
            return

        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(400, f"invalid JSON: {exc}")
            return
        if not isinstance(body, dict):
            self._error(400, "JSON body must be an object")
            return

        if path == "/captures":
            status, payload = _capture_payload(self.state, body)
            self._send(status, payload)
            return

        # The batch path must not run alongside a live capture: one recorder.
        active = self.state.captures.status()  # type: ignore[union-attr]
        if active.state == "recording":
            self._error(409, f"a live capture is running: {active.folder}")
            return

        status, payload = _record_payload(self.state, body)
        self._send(status, payload)


def make_server(
    data_root: str | Path,
    *,
    bind: str = "127.0.0.1",
    port: int = 8787,
    source: str = "synthetic",
    sensor: dict | None = None,
    scan_type: str | None = None,
    allow_non_loopback: bool = False,
) -> ThreadingHTTPServer:
    if bind not in LOOPBACK and not allow_non_loopback:
        raise ValueError(
            f"refusing to bind {bind!r}: the Pi must not expose a public listener "
            "without approval (use 127.0.0.1, or pass --allow-non-loopback)"
        )

    root = Path(data_root).expanduser()
    if not root.is_dir():
        raise ValueError(f"data root not found: {root}")

    state = ServerState(root, source, sensor, scan_type=scan_type)
    handler = type("BoundHandler", (Handler,), {"state": state})
    server = ThreadingHTTPServer((bind, port), handler)
    server.daemon_threads = True
    # Keep the manager reachable so a signal handler can Stop & Save on exit.
    server.capture_manager = state.captures
    return server
