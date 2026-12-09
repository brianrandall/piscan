"""Loopback HTTP API for the Pi: status, session listing, and recording.

Deliberately small and dependency-free (``http.server`` only), and deliberately
bound to loopback by default: the Pi must not expose a public listener without
explicit approval. ``--allow-non-loopback`` exists so the decision is conscious
rather than accidental.

Endpoints::

    GET  /health                     build + data root + free space
    GET  /sessions[?complete=1]      list sessions (folders, ids, verified flag)
    GET  /sessions/<folder>          one session's metadata + verification
    POST /sessions                   record a session (JSON body, 201)

Bodies are JSON, errors are ``{"error": "..."}`` with a 4xx/5xx status.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__
from .recorder import RecorderError, SessionExists, record_session
from .replay import ReplayError, record_replay
from .simulator import synthetic_frames
from .verify import verify_session

MAX_BODY = 64 * 1024
LOOPBACK = ("127.0.0.1", "::1", "localhost")
_FOLDER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")


@dataclass
class ServerState:
    data_root: Path
    source: str = "synthetic"


def _list_sessions(data_root: Path, *, complete_only: bool) -> list[dict]:
    scans = data_root / "scans"
    if not scans.is_dir():
        return []

    rows: list[dict] = []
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
            }
        )
    return rows


def _folder_of(scan: object) -> str | None:
    if not isinstance(scan, str) or not _FOLDER.match(scan) or ".." in scan:
        return None
    return scan


def _positive_int(value: object, default: int) -> int | None:
    """Return a positive int, the default for None, or None when invalid."""

    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _record_payload(state: ServerState, body: dict) -> tuple[int, dict]:
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        return 400, {"error": "name is required"}

    source = body.get("source") or state.source
    if source not in ("synthetic", "replay", "live"):
        return 400, {"error": f"unknown source {source!r}"}

    repeat = _positive_int(body.get("repeat"), 1)
    max_frames = body.get("max_frames")
    if max_frames is not None:
        max_frames = _positive_int(max_frames, 1)
        if max_frames is None:
            return 400, {"error": "max_frames must be a positive integer"}
    if repeat is None:
        return 400, {"error": "repeat must be a positive integer"}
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


class Handler(BaseHTTPRequestHandler):
    state: ServerState
    server_version = f"piscan-pi/{__version__}"

    # -- helpers ------------------------------------------------------------ #

    def _send(self, status: int, payload: dict) -> None:
        body = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send(status, {"error": message})

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib hook
        print(f"api: {self.address_string()} {fmt % args}", file=sys.stderr)

    # -- routes ------------------------------------------------------------- #

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        parsed = urlparse(self.path)
        parts = [part for part in parsed.path.split("/") if part]

        if parts == ["health"]:
            usage = shutil.disk_usage(self.state.data_root)
            self._send(
                200,
                {
                    "status": "ok",
                    "version": __version__,
                    "data_root": str(self.state.data_root),
                    "default_source": self.state.source,
                    "disk_free_bytes": usage.free,
                },
            )
            return

        if parts == ["sessions"]:
            complete = parse_qs(parsed.query).get("complete", ["0"])[0] not in ("0", "", "false")
            rows = _list_sessions(self.state.data_root, complete_only=complete)
            for row in rows:
                row["verified"] = verify_session(
                    self.state.data_root / row["relative_path"]
                ).ok
            self._send(200, {"data_root": str(self.state.data_root), "sessions": rows})
            return

        if len(parts) == 2 and parts[0] == "sessions":
            folder = _folder_of(parts[1])
            if folder is None:
                self._error(400, "invalid session folder")
                return
            session_path = self.state.data_root / "scans" / folder
            if not session_path.is_dir():
                self._error(404, f"session not found: {folder}")
                return
            check = verify_session(session_path)
            self._send(200, {"session": check.metadata, "verification": check.as_dict()})
            return

        self._error(404, "not found")

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook
        if urlparse(self.path).path.rstrip("/") != "/sessions":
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

        status, payload = _record_payload(self.state, body)
        self._send(status, payload)


def make_server(
    data_root: str | Path,
    *,
    bind: str = "127.0.0.1",
    port: int = 8787,
    source: str = "synthetic",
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

    handler = type("BoundHandler", (Handler,), {"state": ServerState(root, source)})
    server = ThreadingHTTPServer((bind, port), handler)
    server.daemon_threads = True
    return server
