"""Background capture: one active recording, driven by a source, not a request.

The recorder in :mod:`piscan_pi.recorder` writes a session from an iterator of
frames. This module owns the *life* of that recording:

* a capture runs in its own thread, so a dropped HTTP connection, a closed UI or
  a slow client cannot interrupt it;
* exactly one capture may be active (the spec's "one active recorder" rule);
* ``stop`` is an explicit Stop & Save, and ``shutdown`` (SIGTERM/systemd) keeps
  what was written as ``status: "interrupted"`` instead of losing it;
* nothing is overwritten and a killed process cannot leave a session that the
  Mac would accept, because promotion is still a single ``os.replace`` and
  ``COMPLETE`` is still written last (see :mod:`piscan_pi.recorder`).

Sources: ``synthetic`` and ``replay`` exist today. ``live`` (Unitree L2) raises
:class:`SensorUnavailable` until the driver lands, so a missing sensor is an
explicit error rather than a silently empty scan.
"""

from __future__ import annotations

import datetime as _datetime
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from .recorder import Recorder, RecorderError, RecordedSession, SessionExists
from .replay import replay_frames, replay_metadata, resolve_raw_path
from .simulator import Frame, synthetic_frames

DEFAULT_RATE_HZ = 10.0
STOP_TIMEOUT = 10.0
#: Never sleep longer than this between frames, whatever the timestamps claim.
MAX_PACING_WAIT = 5.0
#: Beyond this gap the timestamps are treated as unreliable and pacing is off.
MAX_PACED_GAP_NS = 30_000_000_000

SOURCES = ("synthetic", "replay", "live")


class CaptureError(RuntimeError):
    """A capture could not be started or stopped."""


class CaptureActive(CaptureError):
    """A capture is already running; only one may be active."""


class SensorUnavailable(CaptureError):
    """The requested live source cannot be opened (no driver, no hardware)."""


def _utc_now() -> _datetime.datetime:
    return _datetime.datetime.now(_datetime.timezone.utc)


def _iso(moment: _datetime.datetime) -> str:
    return moment.astimezone(_datetime.timezone.utc).isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------- #
# sources
# --------------------------------------------------------------------------- #


@dataclass
class Source:
    """Frames plus enough provenance to record what produced them."""

    kind: str
    frames: Iterator[Frame]
    rate_hz: float | None = None
    details: dict = field(default_factory=dict)
    #: Called before the first frame, once the recorder has a staging folder.
    attach_recorder: Callable | None = None
    #: Called before finalize (flush a packet log, close a socket).
    close_hook: Callable | None = None
    #: Called with the capture's stop event so a blocking source can notice.
    bind_stop: Callable | None = None
    #: Extra ``metadata.frames`` fields, evaluated at finalize.
    metadata_hook: Callable[[], dict] | None = None
    #: Packet gaps measured by the source, evaluated at finalize.
    packet_gaps_hook: Callable[[], int | None] | None = None
    sensor_clock: str | None = None
    #: Where this source's points are expressed. "sensor" means they need the
    #: frame pose to be placed in the world; None means "not stated", and the
    #: preview stacks them rather than guessing.
    point_frame: str | None = None

    def describe(self) -> dict:
        return {"kind": self.kind, "rate_hz": self.rate_hz, **self.details}


def build_source(
    kind: str,
    *,
    frames: int = 60,
    points: int = 300,
    rate_hz: float = DEFAULT_RATE_HZ,
    seed: int = 7,
    replay_from: str | Path | None = None,
    max_frames: int | None = None,
    repeat: int = 1,
    sensor: dict | None = None,
) -> Source:
    """Build a frame source for synthetic, replayed or live capture."""

    if kind == "live":
        from .l2_source import DEFAULT_IDLE_TIMEOUT, DEFAULT_HOST_PORT, L2Source

        settings = sensor or {}
        host_ip = settings.get("host_ip")
        # host_port=0 is meaningful (ephemeral, used by tests).
        configured_port = settings.get("host_port")
        port = DEFAULT_HOST_PORT if configured_port is None else int(configured_port)
        bind = str(host_ip or "0.0.0.0")
        live = L2Source(
            bind=bind,
            port=port,
            idle_timeout=float(settings.get("idle_timeout") or DEFAULT_IDLE_TIMEOUT),
        )
        try:
            bound = live.bind_now()
        except OSError as exc:
            live.close()
            hint = ""
            if isinstance(exc, OSError) and exc.errno in (99, 49):  # EADDRNOTAVAIL
                hint = (
                    f" — {bind} is not an address on this machine. Give the sensor "
                    "interface that address first (pi/scripts/sensor-net.sh --check)"
                )
            raise SensorUnavailable(
                f"cannot listen for the L2 on {bind}:{port}: {exc}{hint}"
            ) from exc

        return Source(
            kind="live",
            frames=live.frames(),
            rate_hz=None,
            details={
                "decoder": "l2-py-1",
                "sensor_udp": {
                    "bind": bind,
                    "port": bound,
                    "sensor_ip": settings.get("sensor_ip"),
                },
            },
            attach_recorder=live.attach,
            close_hook=live.close,
            bind_stop=live.bind_stop,
            metadata_hook=lambda: {"live": live.stats.as_dict()},
            packet_gaps_hook=lambda: live.stats.gaps,
            sensor_clock="lidar_epoch_ns",
            point_frame="sensor",
        )
    if kind == "synthetic":
        return Source(
            kind="synthetic",
            frames=synthetic_frames(
                frames=frames,
                points_per_frame=points,
                rate_hz=rate_hz,
                seed=seed,
            ),
            rate_hz=rate_hz,
            details={"requested_frames": frames, "points_per_frame": points, "seed": seed},
        )
    if kind == "replay":
        if replay_from is None:
            raise CaptureError("replay capture requires replay_from")
        path = resolve_raw_path(replay_from)
        return Source(
            kind="replay",
            frames=replay_frames(path, max_frames=max_frames, repeat=repeat),
            rate_hz=None,
            details=replay_metadata(path, repeat=repeat),
        )
    raise CaptureError(f"unknown source {kind!r}; expected one of {SOURCES}")


def paced(
    frames: Iterator[Frame],
    *,
    stop: threading.Event,
    realtime: bool = True,
    clock: Callable[[], float] = time.monotonic,
    sleeper: Callable[[float], bool] | None = None,
) -> Iterator[Frame]:
    """Yield *frames* at the rate their own timestamps describe.

    Pacing is what makes a synthetic or replayed capture behave like a live one:
    it takes the same wall-clock time, the preview updates while it runs, and
    ``stop`` lands in the middle of a stream rather than after a batch.
    """

    def default_sleeper(seconds: float) -> bool:
        return stop.wait(seconds)

    sleep = sleeper or default_sleeper

    first_ns: int | None = None
    started: float | None = None

    for frame in frames:
        if stop.is_set():
            return
        if realtime:
            if first_ns is None:
                first_ns = frame.timestamp_ns
                started = clock()
            else:
                offset_ns = frame.timestamp_ns - first_ns
                if 0 <= offset_ns <= MAX_PACED_GAP_NS:
                    due = started + offset_ns / 1e9
                    wait = due - clock()
                    if wait > 0 and sleep(min(wait, MAX_PACING_WAIT)):
                        return  # stop was requested while waiting
        yield frame


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #


@dataclass
class CaptureStatus:
    state: str  # idle | recording | complete | interrupted | failed
    folder: str | None = None
    session_id: str | None = None
    site_id: str | None = None
    name: str | None = None
    source: str | None = None
    frames: int = 0
    points: int = 0
    bytes_written: int = 0
    started_utc: str | None = None
    elapsed_s: float = 0.0
    measured_hz: float | None = None
    last_frame_age_s: float | None = None
    disk_free_bytes: int | None = None
    error: str | None = None
    promoted: str | None = None
    source_details: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "folder": self.folder,
            "session_id": self.session_id,
            "site_id": self.site_id,
            "name": self.name,
            "source": self.source,
            "frames": self.frames,
            "points": self.points,
            "bytes_written": self.bytes_written,
            "started_utc": self.started_utc,
            "elapsed_s": round(self.elapsed_s, 3),
            "measured_hz": (
                round(self.measured_hz, 2) if self.measured_hz is not None else None
            ),
            "last_frame_age_s": (
                round(self.last_frame_age_s, 2)
                if self.last_frame_age_s is not None
                else None
            ),
            "disk_free_bytes": self.disk_free_bytes,
            "error": self.error,
            "promoted": self.promoted,
            "source_details": self.source_details,
        }


# --------------------------------------------------------------------------- #
# capture
# --------------------------------------------------------------------------- #


class _RunningCapture:
    """One recording in progress: a recorder, a source and a thread."""

    def __init__(
        self,
        recorder: Recorder,
        source: Source,
        *,
        realtime: bool,
        clock: Callable[[], float],
        wallclock: Callable[[], _datetime.datetime],
    ) -> None:
        self.recorder = recorder
        self.source = source
        self.realtime = realtime
        self.clock = clock
        self.wallclock = wallclock

        self.stop_event = threading.Event()
        #: Set by :meth:`CaptureManager.abort`; the worker then discards instead
        #: of promoting, so an explicit abort can never race into a saved session.
        self.discard = threading.Event()
        self.lock = threading.Lock()
        self.thread = threading.Thread(
            target=self._run, name=f"capture-{recorder.folder}", daemon=True
        )

        self.state = "starting"
        self.frames = 0
        self.points = 0
        self.bytes_written = 0
        self.error: str | None = None
        self.promoted: str | None = None
        self.result: RecordedSession | None = None

        self.started_at = clock()
        self.last_frame_at: float | None = None
        self.started_utc = _iso(wallclock())

    # -- worker ------------------------------------------------------------- #

    def _run(self) -> None:
        with self.lock:
            self.state = "recording"

        status = "complete"
        try:
            if self.source.bind_stop is not None:
                self.source.bind_stop(self.stop_event)
            if self.source.attach_recorder is not None:
                self.source.attach_recorder(self.recorder)
            realtime = self.realtime and self.source.kind != "live"
            for frame in paced(
                self.source.frames, stop=self.stop_event, realtime=realtime
            ):
                if self.stop_event.is_set():
                    break
                self.recorder.add_frame(frame)
                with self.lock:
                    self.frames += 1
                    self.points += len(frame.points)
                    self.bytes_written = self.recorder.raw_bytes
                    self.last_frame_at = self.clock()
            if self.stop_event.is_set():
                # A Stop & Save is still a complete session, as long as frames
                # actually reached the disk.
                status = "complete"
        except BaseException as exc:  # noqa: BLE001 - recorded, never swallowed
            with self.lock:
                self.error = f"{type(exc).__name__}: {exc}"
            status = "interrupted"

        self._finish(status)

    def _finish(self, status: str) -> None:
        if self.discard.is_set():
            # Close the source first: a live capture holds the UDP socket and
            # the command API needs it free right after Discard to send standby.
            if self.source.close_hook is not None:
                try:
                    self.source.close_hook()
                except Exception:  # noqa: BLE001 - abort must still discard
                    pass
            try:
                self.recorder.abort()
            except (OSError, ValueError):
                pass
            with self.lock:
                self.state = "aborted"
            return

        # Flush the source first: a packet log has to be complete before the
        # manifest is written, or the session would describe a truncated file.
        if self.source.close_hook is not None:
            try:
                self.source.close_hook()
            except Exception as exc:  # noqa: BLE001 - report, keep saving frames
                with self.lock:
                    self.error = f"{type(exc).__name__}: {exc}"

        if self.source.metadata_hook is not None:
            try:
                self.recorder.frame_metadata.update(self.source.metadata_hook())
            except Exception as exc:  # noqa: BLE001 - metadata must not kill the save
                with self.lock:
                    self.error = self.error or f"source metadata failed: {exc}"
        if self.source.packet_gaps_hook is not None:
            try:
                gaps = self.source.packet_gaps_hook()
                if gaps is not None:
                    self.recorder.packet_gaps = gaps
            except Exception:  # noqa: BLE001
                pass
        if self.source.sensor_clock is not None:
            self.recorder.sensor_clock = self.source.sensor_clock

        with self.lock:
            frames = self.frames
        try:
            if frames == 0 and not self.recorder.has_staged_data:
                # Genuinely nothing reached disk (e.g. a silent sensor): leave
                # no empty half-folder behind. Any staged bytes are preserved.
                self.recorder.abort()
                with self.lock:
                    self.state = "failed" if self.error else "complete"
                    if self.error is None:
                        self.error = "no frames were captured"
            else:
                result = self.recorder.finalize(status=status)
                with self.lock:
                    self.state = status
                    self.promoted = str(result.path)
                    self.result = result
        except (RecorderError, SessionExists, OSError) as exc:
            # Never throw away original bytes because metadata/manifest writes
            # failed (disk full, permissions, ...). Keep the staging folder for
            # manual recovery and say where it is.
            preserved = None
            try:
                preserved = self.recorder.preserve_failure(
                    f"{type(exc).__name__}: {exc}"
                )
            except Exception:  # noqa: BLE001 - preservation must not mask error
                preserved = self.recorder.preserved_path
            with self.lock:
                self.state = "failed"
                reason = f"{type(exc).__name__}: {exc}"
                if preserved is not None:
                    reason += f" (staged data preserved at {preserved})"
                self.error = reason

    # -- control ------------------------------------------------------------ #

    def request_stop(self) -> None:
        self.stop_event.set()

    def join(self, timeout: float) -> bool:
        self.thread.join(timeout)
        return not self.thread.is_alive()

    def status(self, *, disk_free: int | None = None) -> CaptureStatus:
        with self.lock:
            now = self.clock()
            elapsed = now - self.started_at
            measured = None
            if self.frames > 1 and self.last_frame_at is not None:
                span = self.last_frame_at - self.started_at
                if span > 0:
                    measured = (self.frames - 1) / span
            age = None if self.last_frame_at is None else now - self.last_frame_at
            return CaptureStatus(
                state=self.state,
                folder=self.recorder.folder,
                session_id=self.recorder.session_id,
                site_id=self.recorder.site_id,
                name=self.recorder.name,
                source=self.recorder.source,
                frames=self.frames,
                points=self.points,
                bytes_written=self.bytes_written,
                started_utc=self.started_utc,
                elapsed_s=elapsed,
                measured_hz=measured,
                last_frame_age_s=age,
                disk_free_bytes=disk_free,
                error=self.error,
                promoted=self.promoted,
                source_details=self.source.describe(),
            )


class CaptureManager:
    """Own the single active capture for a data root.

    Thread-safe: the API serves start/stop/status from several request threads.
    """

    def __init__(
        self,
        data_root: str | Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        wallclock: Callable[[], _datetime.datetime] = _utc_now,
    ) -> None:
        self.data_root = Path(data_root).expanduser()
        self._clock = clock
        self._wallclock = wallclock
        self._lock = threading.Lock()
        self._capture: _RunningCapture | None = None
        self._last: CaptureStatus | None = None

    # -- helpers ------------------------------------------------------------ #

    def _disk_free(self) -> int | None:
        try:
            return shutil.disk_usage(self.data_root).free
        except OSError:
            return None

    def _status_of(self, capture: _RunningCapture | None) -> CaptureStatus:
        if capture is None:
            return self._last or CaptureStatus(
                state="idle", disk_free_bytes=self._disk_free()
            )
        return capture.status(disk_free=self._disk_free())

    # -- public API --------------------------------------------------------- #

    def start(
        self,
        *,
        name: str,
        source: str = "synthetic",
        site_id: str | None = None,
        session_id: str | None = None,
        linked_session_ids: tuple[str, ...] | list[str] = (),
        notes: str | None = None,
        device: dict | None = None,
        calibration: dict | None = None,
        scan_type: str | None = None,
        realtime: bool = True,
        **source_options,
    ) -> CaptureStatus:
        """Begin a capture. Raises if one is already running."""

        with self._lock:
            if self._capture is not None and self._capture.thread.is_alive():
                raise CaptureActive(
                    f"a capture is already running: {self._capture.recorder.folder}"
                )

            # Build the source first: a missing sensor must fail before any
            # folder is created or any session identity is burned.
            source_obj = build_source(source, **source_options)

            recorder = Recorder(
                self.data_root,
                name=name,
                source=source,
                site_id=site_id,
                session_id=session_id,
                linked_session_ids=linked_session_ids,
                notes=notes,
                device=device,
                calibration=calibration,
                frame_metadata=source_obj.details,
                point_frame=source_obj.point_frame,
                scan_type=scan_type,
                clock=self._wallclock,
            )

            try:
                recorder.begin()
            except SessionExists as exc:
                raise CaptureError(str(exc)) from exc

            capture = _RunningCapture(
                recorder,
                source_obj,
                realtime=realtime,
                clock=self._clock,
                wallclock=self._wallclock,
            )
            capture.thread.start()
            self._capture = capture
            return capture.status(disk_free=self._disk_free())

    def stop(self, *, timeout: float = STOP_TIMEOUT) -> CaptureStatus:
        """Stop & Save. Returns the final status (idempotent when idle)."""

        with self._lock:
            capture = self._capture

        if capture is None or not capture.thread.is_alive():
            status = self._status_of(capture)
            if capture is not None:
                with self._lock:
                    self._capture = None
                    self._last = status
            return status

        capture.request_stop()
        if not capture.join(timeout):
            raise CaptureError(
                f"capture did not stop within {timeout:.0f}s; it is still writing"
            )

        status = capture.status(disk_free=self._disk_free())
        with self._lock:
            self._capture = None
            self._last = status
        return status

    def abort(self, *, timeout: float = STOP_TIMEOUT) -> CaptureStatus:
        """Stop and discard the recording (nothing is promoted)."""

        with self._lock:
            capture = self._capture
        if capture is None:
            return self._status_of(None)

        capture.request_stop()
        capture.discard.set()
        capture.join(timeout)
        if capture.thread.is_alive():
            raise CaptureError("capture did not stop in time; refusing to discard")
        status = CaptureStatus(state="aborted", folder=capture.recorder.folder)
        with self._lock:
            self._capture = None
            self._last = None
        return status

    def shutdown(self, *, timeout: float = STOP_TIMEOUT) -> CaptureStatus | None:
        """Keep whatever was captured (``interrupted``) before the process exits.

        Called on SIGTERM / systemd stop. Unlike :meth:`stop` this never raises:
        losing the last frames is acceptable, losing the whole session is not.
        """

        with self._lock:
            capture = self._capture
        if capture is None:
            return self._status_of(None)

        capture.request_stop()
        capture.thread.join(timeout)
        if capture.thread.is_alive():
            # The writer thread is wedged (e.g. a stalled sensor). Drop our
            # reference; the staging directory stays on disk for recovery.
            with self._lock:
                self._capture = None
            return CaptureStatus(
                state="failed",
                folder=capture.recorder.folder,
                error="shutdown timeout; staging preserved for recovery",
            )

        status = capture.status(disk_free=self._disk_free())
        with self._lock:
            self._capture = None
            self._last = status
        return status

    def status(self) -> CaptureStatus:
        with self._lock:
            capture = self._capture
        if capture is not None and not capture.thread.is_alive():
            # The thread finished on its own (source exhausted or failed).
            status = capture.status(disk_free=self._disk_free())
            with self._lock:
                self._capture = None
                self._last = status
            return status
        return self._status_of(capture)

    def stop_if_running(self, *, timeout: float = STOP_TIMEOUT) -> CaptureStatus | None:
        with self._lock:
            running = self._capture is not None
        return self.stop(timeout=timeout) if running else None
