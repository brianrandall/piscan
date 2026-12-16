"""Session recorder (Pi side): writes contract-v1 sessions atomically.

Everything is written into ``<data_root>/.in-progress/<folder>`` first and only
appears under ``<data_root>/scans/<folder>`` after ``os.replace`` at the very
end, so a crash or power cut can never leave a half-written session that the
Mac importer would accept.

Layout of a finished session::

    <folder>/
      metadata.json      immutable, covered by the manifest
      manifest.sha256    sha256sum format, sorted, no self-reference
      notes.md           mutable, deliberately NOT in the manifest
      raw/frames.bin     immutable, in the manifest and in metadata.raw_files
      COMPLETE           written last, immediately before the rename

Raw layout (``piscan-frames-v1``), little-endian::

    header   8s magic b"PISCANFR" + u32 version
    frame    u64 timestamp_ns
             u32 point_count
             point_count * (f32 x, f32 y, f32 z)
             u8  flags            bit0 = pose present, bit1 = imu present
             [f32 x, y, z, yaw]   if bit0
             [f32 ax, ay, az, gx, gy, gz]  if bit1

Floats are written exactly as given (no quantisation beyond f32), and the file
is the lossless record: ``point_count``/``imu_count`` in metadata describe what
was actually written, not what was requested.
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import os
import struct
import uuid as _uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

from . import __version__
from .paths import slugify
from .simulator import Frame

RAW_FORMAT = "piscan-frames-v1"
RAW_RELATIVE = "raw/frames.bin"
MANIFEST_NAME = "manifest.sha256"
COMPLETE_NAME = "COMPLETE"
METADATA_NAME = "metadata.json"
NOTES_NAME = "notes.md"

MAGIC = b"PISCANFR"
VERSION = 1
HEADER = MAGIC + struct.pack("<I", VERSION)

_FRAME_HEADER = struct.Struct("<QI")
_POINT = struct.Struct("<3f")
_POSE = struct.Struct("<4f")
_IMU = struct.Struct("<6f")
_FLAGS = struct.Struct("<B")

FLAG_POSE = 0x01
FLAG_IMU = 0x02

_SOURCES = ("live", "replay", "synthetic")
_STATUSES = ("complete", "failed", "interrupted")
_CHUNK = 1024 * 1024


class RecorderError(RuntimeError):
    """Raised for recorder misuse or an unwritable session."""


class SessionExists(RecorderError):
    """Raised when the destination folder is already taken (never overwrite)."""


class Sidecar:
    """An extra immutable raw file written alongside ``raw/frames.bin``.

    Used for the verbatim packet log of a live capture: it is hashed as it is
    written and lands in both ``metadata.raw_files`` and ``manifest.sha256``, so
    it is as sealed as the decoded frames.
    """

    def __init__(self, path: Path, relative: str) -> None:
        self.path = path
        self.relative = relative
        self._handle = open(path, "wb")
        self._digest = hashlib.sha256()
        self.bytes = 0
        self.header_bytes = 0
        self._closed = False

    def _raw_write(self, data: bytes) -> int:
        written = self._handle.write(data)
        self._digest.update(data)
        self.bytes += len(data)
        return written

    def write(self, data: bytes) -> int:
        return self._raw_write(data)

    def write_header(self, data: bytes) -> int:
        """Write fixed format header bytes (not counted as captured payload)."""

        self.header_bytes += len(data)
        return self._raw_write(data)

    def flush(self) -> None:
        self._handle.flush()

    def fileno(self) -> int:
        return self._handle.fileno()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._handle.flush()
        os.fsync(self._handle.fileno())
        self._handle.close()

    @property
    def sha256(self) -> str:
        return self._digest.hexdigest()

    def entry(self) -> dict:
        return {
            "path": self.relative,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "content_type": "application/octet-stream",
        }


@dataclass(frozen=True)
class RecordedSession:
    folder: str
    path: Path
    session_id: str
    site_id: str
    source: str
    status: str
    frame_count: int
    point_count: int
    imu_count: int
    raw_bytes: int
    raw_sha256: str

    @property
    def relative_path(self) -> str:
        return f"scans/{self.folder}"


# --------------------------------------------------------------------------- #
# raw codec
# --------------------------------------------------------------------------- #


def encode_frame(frame: Frame) -> bytes:
    if frame.timestamp_ns < 0:
        raise RecorderError("timestamp_ns must be >= 0")
    if len(frame.points) > 0xFFFFFFFF:
        raise RecorderError("too many points in one frame")

    chunks = [_FRAME_HEADER.pack(int(frame.timestamp_ns), len(frame.points))]
    for point in frame.points:
        if len(point) != 3:
            raise RecorderError(f"point must have 3 ordinates: {point!r}")
        chunks.append(_POINT.pack(float(point[0]), float(point[1]), float(point[2])))

    flags = 0
    if frame.pose is not None:
        if len(frame.pose) != 4:
            raise RecorderError(f"pose must be (x, y, z, yaw): {frame.pose!r}")
        flags |= FLAG_POSE
    if frame.imu is not None:
        flags |= FLAG_IMU
    chunks.append(_FLAGS.pack(flags))

    if frame.pose is not None:
        chunks.append(_POSE.pack(*(float(value) for value in frame.pose)))

    if frame.imu is not None:
        try:
            values = [float(value) for value in frame.imu["accel"]] + [
                float(value) for value in frame.imu["gyro"]
            ]
        except (KeyError, TypeError) as exc:
            raise RecorderError(f"imu must have accel[3] and gyro[3]: {exc}") from exc
        if len(values) != 6:
            raise RecorderError("imu accel/gyro must each have 3 values")
        chunks.append(_IMU.pack(*values))

    return b"".join(chunks)


def _read_exact(handle, size: int, what: str) -> bytes:
    data = handle.read(size)
    if len(data) != size:
        raise RecorderError(f"truncated raw file while reading {what}")
    return data


def iter_raw_frames(
    path: str | os.PathLike[str],
    *,
    tolerant: bool = False,
    stats: dict | None = None,
    frame_stride: int = 1,
    skip_frames: int = 0,
    point_stride: int = 1,
) -> Iterator[dict]:
    """Decode a ``piscan-frames-v1`` file.

    Strict by default: a short read is an error. With ``tolerant=True`` a
    truncated tail (a session still being written) ends iteration instead, and
    ``stats["truncated"]`` is set so the caller knows the stream was cut short.

    ``frame_stride`` yields only every *n*-th frame. Skipped frames are seeked
    over without unpacking their points, so a preview can cover a long session
    without paying to decode all of it. ``skip_frames`` starts that many frames
    in, for jumping straight to one frame. ``point_stride`` decodes only every
    *n*-th point of a frame, which is what keeps a single multi-million-point
    frame from being turned into a Python list of tuples.
    """

    if point_stride < 1:
        raise RecorderError("point_stride must be >= 1")
    if frame_stride < 1:
        raise RecorderError("frame_stride must be >= 1")
    if skip_frames < 0:
        raise RecorderError("skip_frames must be >= 0")

    def read(handle, size: int, what: str) -> bytes:
        data = handle.read(size)
        if len(data) != size:
            raise RecorderError(f"truncated raw file while reading {what}")
        return data

    with open(path, "rb") as handle:
        try:
            header = read(handle, len(HEADER), "header")
        except RecorderError:
            if not tolerant:
                raise
            if stats is not None:
                stats["truncated"] = True
            return

        if header[: len(MAGIC)] != MAGIC:
            raise RecorderError(f"{path} is not a {RAW_FORMAT} file")
        (version,) = struct.unpack("<I", header[len(MAGIC) :])
        if version != VERSION:
            raise RecorderError(f"unsupported raw version {version}")

        index = -1
        while True:
            try:
                head = handle.read(_FRAME_HEADER.size)
                if not head:
                    return
                if len(head) != _FRAME_HEADER.size:
                    raise RecorderError("truncated raw file in frame header")
                timestamp_ns, point_count = _FRAME_HEADER.unpack(head)
                index += 1

                if index < skip_frames or (frame_stride > 1 and index % frame_stride):
                    # Skip this frame without decoding it.
                    handle.seek(_POINT.size * point_count, os.SEEK_CUR)
                    (flags,) = _FLAGS.unpack(read(handle, _FLAGS.size, "flags"))
                    skip = 0
                    if flags & FLAG_POSE:
                        skip += _POSE.size
                    if flags & FLAG_IMU:
                        skip += _IMU.size
                    if skip:
                        handle.seek(skip, os.SEEK_CUR)
                    continue

                blob = read(handle, _POINT.size * point_count, "points")
                if point_stride == 1:
                    points = list(_POINT.iter_unpack(blob))
                else:
                    points = [
                        _POINT.unpack_from(blob, offset)
                        for offset in range(0, len(blob), _POINT.size * point_stride)
                    ]
                (flags,) = _FLAGS.unpack(read(handle, _FLAGS.size, "flags"))
                pose = (
                    _POSE.unpack(read(handle, _POSE.size, "pose"))
                    if flags & FLAG_POSE
                    else None
                )
                imu = None
                if flags & FLAG_IMU:
                    values = _IMU.unpack(read(handle, _IMU.size, "imu"))
                    imu = {"accel": list(values[:3]), "gyro": list(values[3:])}
            except RecorderError:
                if not tolerant:
                    raise
                if stats is not None:
                    stats["truncated"] = True
                return

            yield {
                "timestamp_ns": timestamp_ns,
                "points": points,
                "pose": pose,
                "imu": imu,
            }


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _utc_now() -> _datetime.datetime:
    return _datetime.datetime.now(_datetime.timezone.utc)


def _iso(moment: _datetime.datetime) -> str:
    return moment.astimezone(_datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _fsync_dir(path: Path) -> None:
    try:
        handle = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def render_manifest(entries: dict[str, str]) -> str:
    lines = [f"{digest}  {path}" for path, digest in sorted(entries.items())]
    return "\n".join(lines) + ("\n" if lines else "")


def _safe_folder(name: str, session_id: str) -> str:
    return f"{slugify(name)}--{session_id[:8]}"


# --------------------------------------------------------------------------- #
# recorder
# --------------------------------------------------------------------------- #


class Recorder:
    """Write one session. Use :meth:`begin`, :meth:`add_frame`, :meth:`finalize`."""

    def __init__(
        self,
        data_root: str | os.PathLike[str],
        *,
        name: str,
        site_id: str | None = None,
        session_id: str | None = None,
        source: str = "synthetic",
        device: dict | None = None,
        firmware: object | None = None,
        driver_version: str | None = None,
        calibration: dict | None = None,
        linked_session_ids: Iterable[str] = (),
        notes: str | None = None,
        raw_format: str = RAW_FORMAT,
        frame_metadata: dict | None = None,
        packet_gaps: int | None = 0,
        sensor_clock: str = "monotonic_ns",
        point_frame: str | None = None,
        scan_type: str | None = None,
        clock=_utc_now,
    ) -> None:
        if not name or not name.strip():
            raise RecorderError("name must not be empty")
        if source not in _SOURCES:
            raise RecorderError(f"source must be one of {_SOURCES}, got {source!r}")
        if scan_type is not None and scan_type not in ("exterior", "interior"):
            raise RecorderError(
                f"scan_type must be exterior or interior, got {scan_type!r}"
            )
        if raw_format != RAW_FORMAT:
            raise RecorderError(
                f"unsupported raw_format {raw_format!r}; only {RAW_FORMAT} is implemented"
            )

        self.data_root = Path(data_root).expanduser()
        self.name = name.strip()
        self.site_id = site_id or str(_uuid.uuid4())
        self.session_id = session_id or str(_uuid.uuid4())
        self.source = source
        self.device = dict(device) if device is not None else {"model": "sim"}
        self.firmware = firmware if firmware is not None else "sim-0"
        self.driver_version = driver_version or f"piscan-pi-{__version__}"
        self.calibration = dict(calibration) if calibration is not None else {"note": "none"}
        self.linked_session_ids = list(linked_session_ids)
        self.notes = notes
        self.raw_format = raw_format
        self.frame_metadata = dict(frame_metadata or {})
        self.packet_gaps = packet_gaps
        self.sensor_clock = sensor_clock
        #: Where frame points are expressed: "sensor" means every frame is in
        #: the scanner's own frame and needs its pose to be placed in the world.
        #: Left unset when the producer cannot say, so nothing is transformed on
        #: a guess.
        self.point_frame = point_frame
        #: "exterior" or "interior" — what the site is, for reconstruction.
        self.scan_type = scan_type
        reserved = {"map", "sensor", "imu", "raw", "layout", "frame_count"} & set(
            self.frame_metadata
        )
        if reserved:
            raise RecorderError(
                f"frame_metadata must not override recorder fields: {sorted(reserved)}"
            )
        self._clock = clock

        self.folder = _safe_folder(self.name, self.session_id)
        self.destination = self.data_root / "scans" / self.folder

        self._staging: Path | None = None
        self._preserved: Path | None = None
        self._handle = None
        self._sidecars: dict[str, Sidecar] = {}
        self._digest = hashlib.sha256()
        self._raw_bytes = 0
        self._frames = 0
        self._points = 0
        self._imus = 0
        self._first_ns: int | None = None
        self._last_ns: int | None = None
        self._created = None
        self._result: RecordedSession | None = None

    @property
    def staging_path(self) -> Path | None:
        """Directory inside ``.in-progress`` once :meth:`begin` has run."""

        return self._staging

    @property
    def raw_bytes(self) -> int:
        """Bytes written to ``raw/frames.bin`` so far (including the header)."""

        return self._raw_bytes

    @property
    def preserved_path(self) -> Path | None:
        """Staging directory kept on disk after a failed finalize, if any."""

        return self._preserved

    @property
    def has_staged_data(self) -> bool:
        """True when anything beyond the empty header reached disk."""

        if self._frames > 0 or self._raw_bytes > len(HEADER):
            return True
        return any(
            sidecar.bytes > sidecar.header_bytes
            for sidecar in self._sidecars.values()
        )

    @property
    def frame_count(self) -> int:
        return self._frames

    @property
    def point_count(self) -> int:
        return self._points

    # -- lifecycle ---------------------------------------------------------- #

    def begin(self) -> "Recorder":
        if self._staging is not None:
            raise RecorderError("begin() already called")
        if self.destination.exists():
            raise SessionExists(
                f"refusing to overwrite an existing session: {self.destination}"
            )

        staging_root = self.data_root / ".in-progress"
        staging_root.mkdir(parents=True, exist_ok=True)
        unique = f".{os.getpid()}.{_uuid.uuid4().hex[:8]}"
        self._staging = staging_root / f"{self.folder}{unique}"
        (self._staging / "raw").mkdir(parents=True)

        self._created = self._clock()
        self._handle = open(self._staging / RAW_RELATIVE, "wb")
        self._write(HEADER)
        return self

    def _write(self, data: bytes) -> None:
        assert self._handle is not None
        self._handle.write(data)
        self._digest.update(data)
        self._raw_bytes += len(data)

    def open_sidecar(self, relative: str) -> Sidecar:
        """Open an extra immutable raw file inside the staging session.

        Must be called between :meth:`begin` and :meth:`finalize`; the file is
        hashed and added to ``metadata.raw_files`` and the manifest by
        :meth:`finalize`.
        """

        if self._staging is None:
            raise RecorderError("open_sidecar() before begin()")
        if self._result is not None:
            raise RecorderError("open_sidecar() after finalize()")
        if not relative.startswith("raw/") or ".." in relative or relative == RAW_RELATIVE:
            raise RecorderError(f"sidecar path must be a raw/ file other than {RAW_RELATIVE}")
        if relative in self._sidecars:
            raise RecorderError(f"sidecar already open: {relative}")

        target = self._staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        sidecar = Sidecar(target, relative)
        self._sidecars[relative] = sidecar
        return sidecar

    def _close_sidecars(self) -> None:
        for sidecar in self._sidecars.values():
            sidecar.close()

    def add_frame(self, frame: Frame) -> None:
        if self._handle is None:
            raise RecorderError("add_frame() before begin()")
        if self._result is not None:
            raise RecorderError("add_frame() after finalize()")

        self._write(encode_frame(frame))
        # Flush so a live preview (another process, or the HTTP API) can read
        # the frames already on disk. Not fsync'd: that is only needed once,
        # at finalize, where it is the commit point.
        self._handle.flush()
        self._frames += 1
        self._points += len(frame.points)
        if frame.imu is not None:
            self._imus += 1
        if self._first_ns is None:
            self._first_ns = frame.timestamp_ns
        self._last_ns = frame.timestamp_ns

    def finalize(self, *, status: str = "complete") -> RecordedSession:
        if self._handle is None or self._staging is None:
            raise RecorderError("finalize() before begin()")
        if self._result is not None:
            raise RecorderError("finalize() already called")
        if status not in _STATUSES:
            raise RecorderError(f"status must be one of {_STATUSES}, got {status!r}")
        if status == "complete" and self._frames == 0:
            raise RecorderError("refusing to finalize a session with no frames")
        if self.destination.exists():
            raise SessionExists(
                f"refusing to overwrite an existing session: {self.destination}"
            )

        staging = self._staging
        handle = self._handle

        handle.flush()
        os.fsync(handle.fileno())
        handle.close()
        self._handle = None
        self._close_sidecars()

        ended = self._clock()
        raw_sha256 = self._digest.hexdigest()

        metadata = self._metadata(status=status, ended=ended, raw_sha256=raw_sha256)
        metadata_text = json.dumps(metadata, indent=2, ensure_ascii=False) + "\n"
        (staging / METADATA_NAME).write_text(metadata_text, encoding="utf-8")

        notes_path = staging / NOTES_NAME
        if self.notes is not None:
            notes_path.write_text(self.notes, encoding="utf-8")
        else:
            notes_path.write_text(
                f"# {self.name}\n\n"
                f"Recorded by piscan-pi {__version__} ({self.source}).\n"
                f"session_id: {self.session_id}\n"
                f"site_id: {self.site_id}\n"
                f"frames: {self._frames}, points: {self._points}, imu: {self._imus}\n"
                "\nThis file is mutable and is deliberately outside the manifest.\n",
                encoding="utf-8",
            )

        # Immutable files only: notes.md and the markers stay out by design.
        raw_entries = {
            METADATA_NAME: _sha256_file(staging / METADATA_NAME),
            RAW_RELATIVE: raw_sha256,
        }
        for sidecar in self._sidecars.values():
            raw_entries[sidecar.relative] = sidecar.sha256
        manifest = render_manifest(raw_entries)
        (staging / MANIFEST_NAME).write_text(manifest, encoding="utf-8")
        _fsync_dir(staging)

        if status == "complete":
            # Marker last, then the rename is the real atomic commit point.
            (staging / COMPLETE_NAME).write_text("", encoding="utf-8")
            _fsync_dir(staging)

        self.destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, self.destination)
        _fsync_dir(self.destination.parent)

        self._staging = None
        self._result = RecordedSession(
            folder=self.folder,
            path=self.destination,
            session_id=self.session_id,
            site_id=self.site_id,
            source=self.source,
            status=status,
            frame_count=self._frames,
            point_count=self._points,
            imu_count=self._imus,
            raw_bytes=self._raw_bytes,
            raw_sha256=raw_sha256,
        )
        return self._result

    def preserve_failure(self, reason: str | None = None) -> Path | None:
        """Close writers and keep the staging directory for recovery.

        Never deletes raw bytes. The directory is detached from ``_staging`` so
        a later ``abort()`` cannot remove it accidentally.
        """

        path = self._staging
        if path is None:
            return self._preserved
        if self._handle is not None:
            try:
                self._handle.flush()
            except OSError:
                pass
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None
        for sidecar in self._sidecars.values():
            try:
                sidecar.close()
            except (OSError, ValueError):
                pass
        # Best-effort recovery note; raw files remain even if this write fails
        # (e.g. a genuinely full filesystem).
        try:
            (path / "PRESERVE.txt").write_text(
                "Finalization failed; staged raw files were preserved.\n"
                + (f"reason: {reason}\n" if reason else ""),
                encoding="utf-8",
            )
        except OSError:
            pass
        self._staging = None
        self._preserved = path
        return path

    def abort(self) -> None:
        """Discard the staging directory. A promoted session is never touched."""

        if self._handle is not None:
            self._handle.close()
            self._handle = None
        for sidecar in self._sidecars.values():
            try:
                sidecar.close()
            except OSError:
                pass
        self._sidecars.clear()
        if self._staging is not None:
            for path in sorted(self._staging.rglob("*"), reverse=True):
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
            self._staging.rmdir()
            self._staging = None

    @property
    def result(self) -> RecordedSession | None:
        return self._result

    def __enter__(self) -> "Recorder":
        return self.begin()

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if exc_type is not None:
            self.preserve_failure(f"{exc_type.__name__}: {exc}")
            return False
        if self._result is None:
            self.finalize()
        return False

    # -- metadata ----------------------------------------------------------- #

    def _metadata(self, *, status: str, ended, raw_sha256: str) -> dict:
        assert self._created is not None
        return {
            "schema_version": 1,
            "session_id": self.session_id,
            "site_id": self.site_id,
            "name": self.name,
            "created_utc": _iso(self._created),
            "started_utc": _iso(self._created),
            "ended_utc": _iso(ended),
            "linked_session_ids": self.linked_session_ids,
            "source": self.source,
            **({"scan_type": self.scan_type} if self.scan_type else {}),
            "device": self.device,
            "firmware": self.firmware,
            "driver_version": self.driver_version,
            "calibration": self.calibration,
            "frames": {
                "map": "map",
                "sensor": "lidar",
                "imu": "imu",
                "raw": RAW_RELATIVE,
                "layout": self.raw_format,
                "frame_count": self._frames,
                **({"point_frame": self.point_frame} if self.point_frame else {}),
                **self.frame_metadata,
            },
            "units": "m",
            "timebase": {
                "sensor_clock": self.sensor_clock,
                "host_clock": "utc",
                "sensor_start_ns": self._first_ns,
                "sensor_end_ns": self._last_ns,
            },
            "point_count": self._points,
            "imu_count": self._imus,
            "packet_gaps": self.packet_gaps,
            "status": status,
            "raw_format": self.raw_format,
            "raw_files": [
                {
                    "path": RAW_RELATIVE,
                    "sha256": raw_sha256,
                    "bytes": self._raw_bytes,
                    "content_type": "application/octet-stream",
                },
                *[sidecar.entry() for sidecar in self._sidecars.values()],
            ],
        }


def record_session(
    data_root: str | os.PathLike[str],
    frames: Iterable[Frame],
    **kwargs,
) -> RecordedSession:
    """Record *frames* into a new session and return it once promoted."""

    recorder = Recorder(data_root, **kwargs).begin()
    try:
        for frame in frames:
            recorder.add_frame(frame)
        return recorder.finalize()
    except BaseException:
        recorder.abort()
        raise
