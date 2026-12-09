from __future__ import annotations

import json
from pathlib import Path

import pytest

from piscan_pi import contract
from piscan_pi.recorder import (
    COMPLETE_NAME,
    MANIFEST_NAME,
    METADATA_NAME,
    RAW_FORMAT,
    RAW_RELATIVE,
    Recorder,
    RecorderError,
    SessionExists,
    iter_raw_frames,
    record_session,
)
from piscan_pi.simulator import Frame, synthetic_frames

REPO_ROOT = Path(__file__).resolve().parents[2]

SESSION_ID = "0f9a1b2c-3333-4333-8333-333333333333"
SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


def small_frames(count: int = 4, points: int = 5):
    return list(
        synthetic_frames(
            frames=count, points_per_frame=points, rate_hz=10.0, start_ns=1_000_000_000, seed=3
        )
    )


def record(tmp_path: Path, **kwargs):
    kwargs.setdefault("name", "Bench / Trunk 1")
    kwargs.setdefault("site_id", SITE_ID)
    kwargs.setdefault("session_id", SESSION_ID)
    return record_session(tmp_path, small_frames(), **kwargs)


def test_records_a_contract_valid_complete_session(tmp_path: Path) -> None:
    session = record(tmp_path)

    expected_folder = f"bench_trunk_1--{SESSION_ID[:8]}"
    assert session.folder == expected_folder
    assert session.path == tmp_path / "scans" / expected_folder
    assert session.path.is_dir()

    assert (session.path / COMPLETE_NAME).is_file()
    assert (session.path / MANIFEST_NAME).is_file()
    assert (session.path / "notes.md").is_file()
    assert (session.path / RAW_RELATIVE).is_file()

    metadata = json.loads((session.path / METADATA_NAME).read_text(encoding="utf-8"))
    assert contract.validate("metadata", metadata) == []
    assert metadata["status"] == "complete"
    assert metadata["schema_version"] == contract.schema_version()
    assert metadata["source"] == "synthetic"
    assert metadata["units"] == "m"
    assert metadata["raw_format"] == RAW_FORMAT
    assert metadata["session_id"] == SESSION_ID
    assert metadata["site_id"] == SITE_ID
    assert metadata["frames"]["frame_count"] == 4
    assert metadata["point_count"] == 20
    assert metadata["imu_count"] == 4
    assert metadata["raw_files"][0]["path"] == RAW_RELATIVE
    assert metadata["raw_files"][0]["bytes"] == session.raw_bytes


def test_manifest_covers_exactly_the_immutable_files(tmp_path: Path) -> None:
    session = record(tmp_path)
    lines = (session.path / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    paths = [line.split("  ", 1)[1] for line in lines]

    assert paths == sorted(paths)
    assert paths == [METADATA_NAME, RAW_RELATIVE]
    assert "notes.md" not in paths
    assert COMPLETE_NAME not in paths
    assert MANIFEST_NAME not in paths

    # hashes must be real
    import hashlib

    for line in lines:
        digest, path = line.split("  ", 1)
        actual = hashlib.sha256((session.path / path).read_bytes()).hexdigest()
        assert digest == actual


def test_raw_file_round_trips_through_the_decoder(tmp_path: Path) -> None:
    frames = small_frames(count=3, points=4)
    session = record_session(
        tmp_path, frames, name="roundtrip", site_id=SITE_ID, session_id=SESSION_ID
    )

    decoded = list(iter_raw_frames(session.path / RAW_RELATIVE))
    assert len(decoded) == len(frames)
    for original, stored in zip(frames, decoded):
        assert stored["timestamp_ns"] == original.timestamp_ns
        assert len(stored["points"]) == len(original.points)
        # f32 storage: compare with a tolerance, not exactly
        for (ax, ay, az), (bx, by, bz) in zip(original.points, stored["points"]):
            assert (ax, ay, az) == pytest.approx((bx, by, bz), abs=1e-6)
        assert stored["pose"] == pytest.approx(original.pose, abs=1e-6)
        assert stored["imu"]["accel"] == pytest.approx(original.imu["accel"], abs=1e-6)


def test_staging_is_cleaned_up_after_promotion(tmp_path: Path) -> None:
    record(tmp_path)
    staging = tmp_path / ".in-progress"
    assert staging.is_dir()
    assert list(staging.iterdir()) == []


def test_refuses_to_overwrite_an_existing_session(tmp_path: Path) -> None:
    record(tmp_path)
    with pytest.raises(SessionExists):
        record(tmp_path)


def test_abort_leaves_no_session_behind(tmp_path: Path) -> None:
    recorder = Recorder(
        tmp_path, name="doomed", site_id=SITE_ID, session_id=SESSION_ID
    ).begin()
    recorder.add_frame(small_frames(1)[0])
    recorder.abort()

    assert not (tmp_path / "scans" / recorder.folder).exists()
    assert list((tmp_path / ".in-progress").iterdir()) == []
    assert record_session  # keep import used


def test_failed_status_is_stored_without_complete_marker(tmp_path: Path) -> None:
    recorder = Recorder(
        tmp_path, name="interrupted run", site_id=SITE_ID, session_id=SESSION_ID
    ).begin()
    recorder.add_frame(small_frames(1)[0])
    session = recorder.finalize(status="interrupted")

    assert session.status == "interrupted"
    assert session.path.is_dir()
    assert not (session.path / COMPLETE_NAME).exists()

    metadata = json.loads((session.path / METADATA_NAME).read_text(encoding="utf-8"))
    assert metadata["status"] == "interrupted"
    assert contract.validate("metadata", metadata) == []


def test_complete_finalize_requires_at_least_one_frame(tmp_path: Path) -> None:
    recorder = Recorder(
        tmp_path, name="empty", site_id=SITE_ID, session_id=SESSION_ID
    ).begin()
    with pytest.raises(RecorderError):
        recorder.finalize()
    recorder.abort()


def test_rejects_bad_source_and_raw_format(tmp_path: Path) -> None:
    with pytest.raises(RecorderError):
        Recorder(tmp_path, name="x", source="gps")
    with pytest.raises(RecorderError):
        Recorder(tmp_path, name="x", raw_format="something-else")
    with pytest.raises(RecorderError):
        Recorder(tmp_path, name="   ")


def test_name_is_slugified_and_stays_inside_data_root(tmp_path: Path) -> None:
    session = record(tmp_path, name="../../etc/passwd è ø")
    assert "/" not in session.folder
    assert session.folder.startswith("etc_passwd")
    assert session.path.parent == tmp_path / "scans"


def test_metadata_rejects_a_bad_frame_payload(tmp_path: Path) -> None:
    recorder = Recorder(
        tmp_path, name="bad", site_id=SITE_ID, session_id=SESSION_ID
    ).begin()
    with pytest.raises(RecorderError):
        recorder.add_frame(Frame(timestamp_ns=1, points=((1.0, 2.0),)))
    with pytest.raises(RecorderError):
        recorder.add_frame(
            Frame(timestamp_ns=1, points=(), imu={"accel": [0, 0], "gyro": [0, 0, 0]})
        )
    recorder.abort()


def test_links_and_notes_are_preserved(tmp_path: Path) -> None:
    session = record(
        tmp_path,
        linked_session_ids=["aaaaaaaa-5555-4555-8555-555555555555"],
        notes="# field notes\n\ntrunk lean\n",
    )
    metadata = json.loads((session.path / METADATA_NAME).read_text(encoding="utf-8"))
    assert metadata["linked_session_ids"] == ["aaaaaaaa-5555-4555-8555-555555555555"]
    assert (session.path / "notes.md").read_text(encoding="utf-8").startswith("# field notes")
