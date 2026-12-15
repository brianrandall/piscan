"""Project inbox: staged captures dropped or uploaded into a project.

Every project has ``inbox/<source>/`` folders (``piscan``, ``3d-model-anything``,
``photos``, ``other``). Files placed there by the filesystem are left untouched;
the browser can upload files into the same folders. A Mac-owned registry
(``inbox/.imports.json``) records a stable capture ID, content hash, size,
detected source/version and an honest import state:

    queued       complete, validated archive/file; waiting for an importer
    failed       the archive/file could not be validated (see error)
    unregistered a filesystem drop not yet scanned/hashed

Importers are separate steps (HouseCapture, piScan, ...); this module never
deletes, extracts or overwrites anything in the inbox.
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from typing import BinaryIO

from . import layout

REGISTRY_NAME = ".imports.json"
MAX_MEMBERS = 100_000
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".webp"}
POINT_CLOUD_EXTENSIONS = {".ply", ".pcd", ".e57", ".las", ".laz"}
MESH_EXTENSIONS = {".glb", ".gltf", ".obj"}
_HOUSE_VERSION = re.compile(r"house-capture/(\d+(?:\.\d+)?)", re.IGNORECASE)
_PISCAN_LAYOUT = "piscan-frames-v1"


class InboxError(RuntimeError):
    pass


class InboxConflict(InboxError):
    pass


class InboxNameError(InboxError):
    pass


def _utc_now() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _iso_mtime(path: Path) -> str:
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return _utc_now()
    return (
        _datetime.datetime.fromtimestamp(stamp, tz=_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def registry_path(project_dir: Path) -> Path:
    return Path(project_dir) / layout.INBOX_SUBDIR / REGISTRY_NAME


def _load_registry(project_dir: Path) -> dict:
    path = registry_path(project_dir)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"schema_version": 1, "captures": {}}
    if not isinstance(document, dict):
        return {"schema_version": 1, "captures": {}}
    if not isinstance(document.get("captures"), dict):
        document["captures"] = {}
    document["schema_version"] = 1
    return document


def _write_registry(project_dir: Path, document: dict) -> None:
    path = registry_path(project_dir)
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_directory(path: Path) -> tuple[str, int, int]:
    digest = hashlib.sha256()
    total = 0
    files = 0
    for child in sorted(
        (item for item in path.rglob("*") if item.is_file()),
        key=lambda item: item.relative_to(path).as_posix(),
    ):
        relative = child.relative_to(path).as_posix()
        if any(part.startswith(".") for part in relative.split("/")):
            continue
        child_hash = _sha256_file(child)
        try:
            size = child.stat().st_size
        except OSError:
            size = 0
        digest.update(f"{relative}\0{child_hash}\n".encode("utf-8"))
        total += size
        files += 1
    return digest.hexdigest(), total, files


def _detect_from_manifest(
    names: list[str], manifest: object, *, raw_text: str = ""
) -> dict:
    lowered = [name.lower() for name in names]
    text = raw_text.lower()
    if isinstance(manifest, dict):
        text += " " + json.dumps(manifest, sort_keys=True).lower()

    house_version = None
    match = _HOUSE_VERSION.search(text)
    if match:
        house_version = match.group(1)

    has_rooms = any(
        re.search(r"(^|/)rooms/room-\d+\.json$", name) for name in lowered
    )
    has_mesh = any(
        name.endswith(".ply") and ("mesh/" in name or "room-" in name)
        for name in lowered
    )
    has_photos = any(name.endswith("photos/photos.json") for name in lowered)
    has_depth = any(name.endswith("depth/frames.json") for name in lowered)
    if (
        "house-capture" in text
        or house_version is not None
        or (has_rooms and (has_mesh or has_photos or has_depth))
    ):
        version = house_version
        if version is None and isinstance(manifest, dict):
            candidate = manifest.get("version") or manifest.get("schema_version")
            if isinstance(candidate, (str, int, float)):
                version = str(candidate)
        return {"format": "house-capture", "version": version}

    if isinstance(manifest, dict):
        frames = manifest.get("frames") if isinstance(manifest.get("frames"), dict) else {}
        if (
            manifest.get("layout") == _PISCAN_LAYOUT
            or frames.get("layout") == _PISCAN_LAYOUT
            or "piscan-frames-v1" in text
        ):
            version = frames.get("layout") or manifest.get("layout") or _PISCAN_LAYOUT
            return {"format": "piscan-session", "version": str(version)}
    if any(name.endswith("raw/frames.bin") for name in lowered):
        return {"format": "piscan-frames-raw", "version": None}
    if has_rooms:
        return {"format": "roomplan-json", "version": None}
    return {"format": "bundle", "version": None}


def _read_manifest_bytes(data: bytes) -> object | None:
    try:
        return json.loads(data[:2_000_000].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _inspect_directory(path: Path) -> tuple[dict | None, str | None]:
    names: list[str] = []
    manifest: object | None = None
    raw_text = ""
    for child in sorted(path.rglob("*")):
        if not child.is_file():
            continue
        relative = child.relative_to(path).as_posix()
        if any(part.startswith(".") for part in relative.split("/")):
            continue
        names.append(relative)
        if child.name in ("manifest.json", "metadata.json", "house.json") and manifest is None:
            try:
                raw = child.read_bytes()[:2_000_000]
            except OSError:
                continue
            raw_text = raw.decode("utf-8", errors="replace")
            manifest = _read_manifest_bytes(raw)
    if not names:
        return None, "empty directory"
    return _detect_from_manifest(names, manifest, raw_text=raw_text), None


def _inspect_zip(path: Path) -> tuple[dict | None, str | None]:
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (OSError, zipfile.BadZipFile) as exc:
        return None, f"invalid zip archive: {exc}"
    if len(infos) > MAX_MEMBERS:
        return None, f"too many archive entries ({len(infos)} > {MAX_MEMBERS})"
    names: list[str] = []
    unsafe: list[str] = []
    for info in infos:
        name = info.filename
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or any(part == ".." for part in parts)
        ):
            unsafe.append(name)
        names.append(name)
    if unsafe:
        sample = ", ".join(repr(item) for item in unsafe[:3])
        return None, f"unsafe archive path(s): {sample}"
    manifest: object | None = None
    raw_text = ""
    manifest_info = None
    for info in sorted(infos, key=lambda item: (item.filename.count("/"), item.filename)):
        if info.filename.rsplit("/", 1)[-1] in (
            "manifest.json",
            "metadata.json",
            "house.json",
        ):
            manifest_info = info
            break
    if manifest_info is not None:
        try:
            with zipfile.ZipFile(path) as archive:
                handle = archive.open(manifest_info)
                raw = handle.read(2_000_000)
                handle.close()
            raw_text = raw.decode("utf-8", errors="replace")
            manifest = _read_manifest_bytes(raw)
        except (OSError, zipfile.BadZipFile, KeyError):
            pass
    detected = _detect_from_manifest(names, manifest, raw_text=raw_text)
    detected["members"] = len(infos)
    if detected["format"] == "bundle":
        detected["format"] = "zip"
    return detected, None


def _inspect_path(path: Path) -> tuple[dict | None, str | None]:
    if path.is_dir():
        return _inspect_directory(path)
    suffix = path.suffix.lower()
    if suffix == ".zip":
        return _inspect_zip(path)
    if suffix in IMAGE_EXTENSIONS:
        return {"format": "photo", "version": None}, None
    if suffix in POINT_CLOUD_EXTENSIONS:
        return {"format": "point-cloud", "version": None}, None
    if suffix in MESH_EXTENSIONS:
        return {"format": "mesh", "version": None}, None
    return {"format": "other", "version": None}, None


def _inbox_paths(inbox: Path):
    if not inbox.is_dir():
        return
    for source in layout.INBOX_SOURCES:
        folder = inbox / source
        if not folder.is_dir():
            continue
        for child in sorted(folder.iterdir(), key=lambda item: item.name):
            if child.name.startswith("."):
                continue
            yield f"{source}/{child.name}", source, child
    for child in sorted(inbox.iterdir(), key=lambda item: item.name):
        if child.name.startswith(".") or child.name in layout.INBOX_SOURCES:
            continue
        yield child.name, "inbox", child


def _entry_from_path(project_dir: Path, relative: str, source: str, path: Path) -> dict:
    registry = _load_registry(project_dir)
    state = registry["captures"].get(relative)
    kind = "folder" if path.is_dir() else "file"
    if path.is_dir():
        try:
            size, files = _directory_size(path)
        except OSError:
            size, files = 0, 0
    else:
        try:
            size = path.stat().st_size
            files = 1
        except OSError:
            size, files = 0, 1
    entry = {
        "name": relative,
        "relative_path": relative,
        "source": source,
        "kind": kind,
        "bytes": size,
        "files": files,
        "modified_utc": _iso_mtime(path),
        "status": "unregistered",
        "capture_id": None,
        "sha256": None,
        "detected_format": None,
        "detected_version": None,
        "duplicate_of": None,
        "error": None,
    }
    if isinstance(state, dict):
        for key in (
            "status",
            "capture_id",
            "sha256",
            "detected_format",
            "detected_version",
            "duplicate_of",
            "error",
            "bytes",
            "files",
        ):
            if key in state:
                entry[key] = state[key]
        if state.get("modified_utc"):
            entry["modified_utc"] = state["modified_utc"]
    return entry


def _directory_size(path: Path) -> tuple[int, int]:
    total = 0
    files = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            if name.startswith("."):
                continue
            child = Path(root) / name
            try:
                total += child.stat().st_size
            except OSError:
                continue
            files += 1
    return total, files


def list_inbox(project_dir: str | os.PathLike[str]) -> list[dict]:
    """List every dropped/uploaded inbox item, merged with registry state."""

    directory = Path(project_dir)
    inbox = directory / layout.INBOX_SUBDIR
    entries = [
        _entry_from_path(directory, relative, source, path)
        for relative, source, path in _inbox_paths(inbox)
    ]
    entries.sort(key=lambda item: item["relative_path"])
    return entries


def register_path(
    project_dir: str | os.PathLike[str],
    path: str | os.PathLike[str],
    *,
    sha256: str | None = None,
    size: int | None = None,
) -> dict:
    """Hash, inspect and record one inbox file/directory without modifying it."""

    directory = Path(project_dir)
    inbox = directory / layout.INBOX_SUBDIR
    target = Path(path)
    try:
        relative = target.relative_to(inbox).as_posix()
    except ValueError as exc:
        raise InboxError(f"path is not inside the inbox: {target}") from exc
    if target.is_dir():
        digest, total, files = _sha256_directory(target)
        kind = "folder"
        computed_size = total
    else:
        digest = sha256 or _sha256_file(target)
        files = 1
        kind = "file"
        computed_size = size if size is not None else target.stat().st_size
    source = relative.split("/", 1)[0]
    if "/" not in relative:
        source = "inbox"
    elif source not in layout.INBOX_SOURCES:
        source = "other"

    detected, error = _inspect_path(target)
    detected = detected or {}
    registry = _load_registry(directory)
    captures = registry["captures"]
    duplicate_of = next(
        (
            key
            for key, item in sorted(captures.items())
            if key != relative
            and isinstance(item, dict)
            and item.get("sha256") == digest
        ),
        None,
    )
    entry = {
        "capture_id": f"cap_{digest[:12]}",
        "source": source,
        "relative_path": relative,
        "filename": target.name,
        "kind": kind,
        "bytes": computed_size,
        "files": files,
        "modified_utc": _iso_mtime(target),
        "mtime_ns": target.stat().st_mtime_ns,
        "sha256": digest,
        "status": "failed" if error else "queued",
        "error": error,
        "detected_format": detected.get("format"),
        "detected_version": detected.get("version"),
        "detected_members": detected.get("members"),
        "duplicate_of": duplicate_of,
        "registered_utc": _utc_now(),
    }
    captures[relative] = entry
    _write_registry(directory, registry)
    return entry


def scan_inbox(project_dir: str | os.PathLike[str]) -> dict:
    """Register filesystem-dropped inbox items that are new or changed."""

    directory = Path(project_dir)
    inbox = directory / layout.INBOX_SUBDIR
    registry = _load_registry(directory)
    captures = registry["captures"]
    newly_registered = 0
    for relative, _source, path in list(_inbox_paths(inbox)):
        try:
            mtime_ns = path.stat().st_mtime_ns
        except OSError:
            continue
        state = captures.get(relative)
        if (
            isinstance(state, dict)
            and state.get("mtime_ns") == mtime_ns
            and state.get("status") in ("queued", "failed")
        ):
            continue
        register_path(directory, path)
        newly_registered += 1
    return {
        "registered": newly_registered,
        "inbox": list_inbox(directory),
    }


def _validate_filename(filename: str) -> str:
    if not isinstance(filename, str):
        raise InboxNameError("filename is required")
    if (
        not filename
        or filename in (".", "..")
        or len(filename.encode("utf-8")) > 255
        or "/" in filename
        or "\\" in filename
        or "\x00" in filename
        or filename.startswith(".")
    ):
        raise InboxNameError(f"invalid filename: {filename!r}")
    return filename


def store_upload(
    project_dir: str | os.PathLike[str],
    source: str,
    filename: str,
    stream: BinaryIO,
    length: int,
    *,
    max_bytes: int = 8 * 1024 * 1024 * 1024,
) -> dict:
    """Stream an uploaded file into ``inbox/<source>/`` and register it.

    Existing inbox files are never overwritten (InboxConflict). Partial uploads
    stay hidden and are removed on failure.
    """

    if source not in layout.INBOX_SOURCES:
        raise InboxNameError(
            f"source must be one of {', '.join(layout.INBOX_SOURCES)}"
        )
    filename = _validate_filename(filename)
    if length <= 0:
        raise InboxError("empty upload")
    if length > max_bytes:
        raise InboxError("upload exceeds the size limit")
    directory = Path(project_dir)
    inbox = directory / layout.INBOX_SUBDIR
    folder = inbox / source
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / filename
    if target.exists():
        raise InboxConflict(f"file already exists in inbox: {source}/{filename}")

    descriptor, temporary = tempfile.mkstemp(prefix=".upload-", dir=folder)
    digest = hashlib.sha256()
    written = 0
    try:
        with os.fdopen(descriptor, "wb") as handle:
            while written < length:
                chunk = stream.read(min(1 << 20, length - written))
                if not chunk:
                    raise InboxError(
                        f"upload ended early ({written} of {length} bytes)"
                    )
                handle.write(chunk)
                digest.update(chunk)
                written += len(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if target.exists():
            raise InboxConflict(f"file already exists in inbox: {source}/{filename}")
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return register_path(
        directory,
        target,
        sha256=digest.hexdigest(),
        size=written,
    )
