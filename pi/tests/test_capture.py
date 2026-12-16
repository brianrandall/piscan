from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from piscan_pi import capture
from piscan_pi.capture import (
    CaptureActive,
    CaptureError,
    CaptureManager,
    SensorUnavailable,
    build_source,
    paced,
)
from piscan_pi.recorder import iter_raw_frames, record_session
from piscan_pi.simulator import Frame, synthetic_frames
from piscan_pi.verify import verify_session


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    root = tmp_path / "piScan-data"
    root.mkdir()
    return root


@pytest.fixture
def session_fixture(tmp_path: Path) -> Path:
    """A real 3-frame session to replay from."""

    return record_session(
        tmp_path / "source",
        synthetic_frames(frames=3, points_per_frame=4, rate_hz=10.0, seed=11),
        name="Replay source",
    ).path


def drained(manager: CaptureManager, *, timeout: float = 10.0) -> dict:
    """Wait for the capture thread to finish on its own."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = manager.status()
        if status.state != "recording":
            return status.as_dict()
        time.sleep(0.005)
    raise AssertionError(f"capture did not finish: {manager.status().as_dict()}")


def test_capture_writes_a_verified_session(data_root) -> None:
    manager = CaptureManager(data_root)
    started = manager.start(name="Avi Redwood - capture", frames=6, points=12, realtime=False)
    assert started.state in ("starting", "recording")

    final = drained(manager)
    assert final["state"] == "complete"
    assert final["frames"] == 6
    assert final["points"] == 72

    promoted = Path(final["promoted"])
    assert promoted.parent == data_root / "scans"
    assert verify_session(promoted).ok

    metadata = json.loads((promoted / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["status"] == "complete"
    assert metadata["frames"]["frame_count"] == 6
    assert metadata["frames"]["requested_frames"] == 6
    assert metadata["source"] == "synthetic"

    frames = list(iter_raw_frames(promoted / "raw" / "frames.bin"))
    assert len(frames) == 6
    # The capture is still an ordinary contract-v1 session.
    assert manager.status().state == "complete"


def test_only_one_capture_at_a_time(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="first", frames=200, points=5, realtime=True, rate_hz=50)

    with pytest.raises(CaptureActive, match="already running"):
        manager.start(name="second", frames=5, points=5, realtime=False)

    status = manager.stop()
    assert status.state == "complete"
    assert status.frames > 0


def test_stop_and_save_keeps_a_partial_session(data_root, monkeypatch) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - stopped early", frames=5000, points=5, rate_hz=100)

    time.sleep(0.05)
    status = manager.stop()

    assert status.state == "complete"
    assert 0 < status.frames < 5000
    promoted = Path(status.promoted)
    assert verify_session(promoted).ok
    # The staged folder is gone; only the promoted session remains.
    assert list((data_root / ".in-progress").iterdir()) == []


def test_shutdown_marks_the_session_interrupted_and_keeps_it(data_root) -> None:
    class Exploding:
        """Frames that blow up halfway, like a sensor dropping out."""

        def __iter__(self):
            yield Frame(timestamp_ns=1000, points=((1.0, 2.0, 3.0),))
            yield Frame(timestamp_ns=2000, points=((4.0, 5.0, 6.0),))
            raise OSError("sensor disappeared")

    manager = CaptureManager(data_root)
    original = capture.build_source
    monkeypatch = pytest.MonkeyPatch()

    def fake_build(kind, **kwargs):
        return capture.Source(kind="synthetic", frames=iter(Exploding()))

    monkeypatch.setattr(capture, "build_source", fake_build)
    try:
        manager.start(name="Avi Redwood - sensor dropout", realtime=False)
        final = drained(manager)
    finally:
        monkeypatch.undo()

    assert final["state"] == "interrupted"
    assert "sensor disappeared" in final["error"]
    promoted = Path(final["promoted"])
    # Preserved for recovery, but not importable: no COMPLETE marker.
    assert not (promoted / "COMPLETE").exists()
    assert len(list(iter_raw_frames(promoted / "raw" / "frames.bin"))) == 2
    assert not verify_session(promoted).ok


def test_shutdown_finalizes_an_active_capture(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - sigterm", frames=5000, points=5, rate_hz=100)
    time.sleep(0.03)

    status = manager.shutdown()

    assert status is not None
    assert status.state == "complete"
    assert status.promoted is not None
    assert verify_session(Path(status.promoted)).ok


def test_no_frames_leaves_nothing_behind(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - empty", frames=0, points=5, realtime=False)
    final = drained(manager)

    assert final["state"] == "failed"
    assert final["promoted"] is None
    assert not (data_root / "scans").exists()
    assert list((data_root / ".in-progress").iterdir()) == []


def test_live_capture_fails_loudly_when_the_sensor_is_silent(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(
        name="Avi Redwood - live",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 0.3},
    )

    final = drained(manager, timeout=10)
    assert final["state"] == "failed"
    assert "no L2 packets" in final["error"]
    # Nothing half-written is left looking like a scan.
    assert not (data_root / "scans").exists()
    assert list((data_root / ".in-progress").iterdir()) == []


def test_unknown_source_is_rejected(data_root) -> None:
    with pytest.raises(CaptureError, match="unknown source"):
        build_source("mystery")


def test_replay_capture_carries_provenance(data_root, session_fixture) -> None:
    manager = CaptureManager(data_root)
    manager.start(
        name="Avi Redwood - replayed live",
        source="replay",
        replay_from=session_fixture,
        repeat=2,
        realtime=False,
    )
    final = drained(manager)

    assert final["state"] == "complete"
    assert final["frames"] == 6  # the fixture has 3 frames, repeated twice
    metadata = json.loads(
        (Path(final["promoted"]) / "metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["source"] == "replay"
    assert metadata["frames"]["replay_repeat"] == 2


def test_status_reports_progress_while_recording(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - status", frames=400, points=5, rate_hz=200)
    time.sleep(0.06)

    status = manager.status()
    assert status.state == "recording"
    assert status.frames > 0
    assert status.bytes_written > 0
    assert status.elapsed_s > 0
    assert status.last_frame_age_s is not None
    assert status.measured_hz is not None and status.measured_hz > 0
    assert status.disk_free_bytes and status.disk_free_bytes > 0

    payload = status.as_dict()
    assert json.dumps(payload)  # JSON-serialisable for the API
    manager.stop()


def test_stop_is_idempotent(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - twice", frames=4, points=4, realtime=False)
    first = manager.stop()
    second = manager.stop()

    assert first.state == "complete"
    assert second.state == "complete"
    assert second.promoted == first.promoted


def test_abort_promotes_nothing(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="Avi Redwood - aborted", frames=5000, points=5, rate_hz=100)
    time.sleep(0.03)

    status = manager.abort()

    assert status.state == "aborted"
    assert not (data_root / "scans").exists()
    assert list((data_root / ".in-progress").iterdir()) == []


def test_paced_yields_at_the_timestamp_rate() -> None:
    import threading

    stop = threading.Event()
    sleeps: list[float] = []

    class FakeClock:
        def __init__(self) -> None:
            self.now = 0.0
            self.started = False

        def __call__(self) -> float:
            return self.now

    clock = FakeClock()

    def sleeper(seconds: float) -> bool:
        sleeps.append(seconds)
        clock.now += seconds
        return False

    frames = [
        Frame(timestamp_ns=0, points=()),
        Frame(timestamp_ns=100_000_000, points=()),  # 10 Hz
        Frame(timestamp_ns=200_000_000, points=()),
    ]

    out = list(
        paced(iter(frames), stop=stop, realtime=True, clock=clock, sleeper=sleeper)
    )

    assert len(out) == 3
    assert [round(value, 3) for value in sleeps] == [0.1, 0.1]


def test_paced_stops_immediately_when_asked() -> None:
    import threading

    stop = threading.Event()
    stop.set()

    frames = [Frame(timestamp_ns=index, points=()) for index in range(10)]
    assert list(paced(iter(frames), stop=stop, realtime=False)) == []


def test_finalize_failure_preserves_staged_frames(data_root, monkeypatch) -> None:
    from piscan_pi.recorder import Recorder

    def failing_finalize(self, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Recorder, "finalize", failing_finalize)
    manager = CaptureManager(data_root)
    manager.start(name="disk full finalize", frames=8, points=5, realtime=False)
    final = drained(manager)

    assert final["state"] == "failed"
    assert "No space left on device" in final["error"]
    assert "preserved" in final["error"]
    assert final["promoted"] is None
    assert not (data_root / "scans").exists()
    staged = list((data_root / ".in-progress").iterdir())
    assert len(staged) == 1
    # Raw frames remain decodable after the failed metadata/manifest write.
    frames = list(iter_raw_frames(staged[0] / "raw" / "frames.bin"))
    assert len(frames) == 8
    assert (staged[0] / "PRESERVE.txt").is_file()


def test_finalize_failure_preserves_live_packet_log(data_root, monkeypatch) -> None:
    import socket

    from piscan_pi.recorder import Recorder
    from test_l2 import build_point_packet

    manager = CaptureManager(data_root)
    started = manager.start(
        name="live disk full",
        source="live",
        realtime=False,
        sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 10},
    )
    port = started.source_details["sensor_udp"]["port"]
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for seq in range(1, 4):
        sender.sendto(build_point_packet(seq=seq), ("127.0.0.1", port))
    sender.close()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and manager.status().frames < 3:
        time.sleep(0.01)
    assert manager.status().frames >= 3

    def failing_finalize(self, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Recorder, "finalize", failing_finalize)
    final = manager.stop()

    assert final.state == "failed"
    assert "preserved" in final.error
    staged = list((data_root / ".in-progress").iterdir())
    assert len(staged) == 1
    raw = staged[0] / "raw"
    assert (raw / "frames.bin").is_file()
    packets = raw / "packets.bin"
    assert packets.is_file() and packets.stat().st_size > 0
    assert len(list(iter_raw_frames(raw / "frames.bin"))) >= 3


def test_explicit_abort_still_discards_staging(data_root) -> None:
    manager = CaptureManager(data_root)
    manager.start(name="discard me", frames=5000, points=5, rate_hz=100)
    time.sleep(0.03)
    status = manager.abort()
    assert status.state == "aborted"
    assert list((data_root / ".in-progress").iterdir()) == []
