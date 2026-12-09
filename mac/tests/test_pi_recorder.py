"""Cross-machine check: do the Pi's own recordings pass the Mac's verifier?

These tests deliberately import ``piscan_pi`` from ``pi/`` with a plain
``sys.path`` entry instead of installing it, so the Mac test suite proves the
two sides agree on the contract without depending on the Pi venv.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from piscan import importer
from piscan.session import verify_session

REPO_ROOT = Path(__file__).resolve().parents[2]
PI_DIR = REPO_ROOT / "pi"

if str(PI_DIR) not in sys.path:
    sys.path.insert(0, str(PI_DIR))

from piscan_pi.recorder import RAW_RELATIVE, record_session  # noqa: E402
from piscan_pi.simulator import synthetic_frames  # noqa: E402

SESSION_ID = "7c1d2e3f-6666-4666-8666-666666666666"
SITE_ID = "a1b2c3d4-7777-4777-8777-777777777777"


def record_into(tmp_path: Path, *, name: str = "Avi Redwood - Pi recording"):
    frames = synthetic_frames(
        frames=5, points_per_frame=8, rate_hz=10.0, start_ns=1_700_000_000_000_000_000
    )
    data_root = tmp_path / "piscan-test-data"
    data_root.mkdir()
    return record_session(
        data_root, frames, name=name, site_id=SITE_ID, session_id=SESSION_ID
    )


def test_mac_verifier_accepts_a_pi_recording(tmp_path: Path) -> None:
    session = record_into(tmp_path)

    verification = verify_session(session.path)
    assert verification.errors == []
    assert verification.ok
    assert verification.session_id == SESSION_ID
    assert verification.files_checked == 2
    assert verification.fingerprint is not None


def test_pi_recording_imports_and_is_idempotent(tmp_path: Path) -> None:
    session = record_into(tmp_path)
    data_root = tmp_path / "piScan-data"

    first = importer.import_session(data_root=data_root, session=session.path)
    assert first.status == "imported"
    assert first.destination is not None
    assert first.destination.name == f"avi_redwood_pi_recording--{SESSION_ID[:8]}"

    # the Mac copy must carry the raw file the Pi declared
    metadata = json.loads(
        (first.destination / "metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["source"] == "synthetic"
    assert (first.destination / RAW_RELATIVE).stat().st_size > 0

    second = importer.import_session(data_root=data_root, session=session.path)
    assert second.status == "already-imported"
    assert len(list((data_root / "projects").glob("*/scans/*"))) == 1


def test_mac_verifier_rejects_a_pi_session_that_is_not_finalized(tmp_path: Path) -> None:
    from piscan_pi.recorder import Recorder

    data_root = tmp_path / "piscan-test-data"
    data_root.mkdir()
    recorder = Recorder(
        data_root, name="interrupted", site_id=SITE_ID, session_id=SESSION_ID
    ).begin()
    recorder.add_frame(next(synthetic_frames(frames=1, points_per_frame=2)))
    session = recorder.finalize(status="interrupted")

    verification = verify_session(session.path)
    assert not verification.ok
    assert any("COMPLETE" in error for error in verification.errors)

    result = importer.import_session(data_root=tmp_path / "piScan-data", session=session.path)
    assert result.status == "quarantined"
    assert not list((tmp_path / "piScan-data" / "projects").glob("*/scans/*"))


def test_tampering_with_a_pi_recording_is_caught(tmp_path: Path) -> None:
    session = record_into(tmp_path)
    raw = session.path / RAW_RELATIVE
    raw.write_bytes(raw.read_bytes() + b"\x00")

    verification = verify_session(session.path)
    assert not verification.ok
    assert any("bytes" in error or "hash" in error for error in verification.errors)


@pytest.mark.parametrize("field", ["point_count", "imu_count"])
def test_pi_recorded_counts_match_the_raw_file(tmp_path: Path, field: str) -> None:
    from piscan_pi.recorder import iter_raw_frames

    session = record_into(tmp_path)
    decoded = list(iter_raw_frames(session.path / RAW_RELATIVE))
    metadata = json.loads((session.path / "metadata.json").read_text(encoding="utf-8"))

    points = sum(len(frame["points"]) for frame in decoded)
    imus = sum(1 for frame in decoded if frame["imu"] is not None)
    assert metadata["point_count"] == points
    assert metadata["imu_count"] == imus
    assert metadata[field] == (points if field == "point_count" else imus)


def test_mac_accepts_a_replayed_pi_session(tmp_path: Path) -> None:
    from piscan_pi.replay import record_replay

    source = record_into(tmp_path)
    data_root = source.path.parents[1]
    replayed = record_replay(
        data_root,
        source.path,
        max_frames=3,
        name="Avi Redwood - replay",
        site_id=SITE_ID,
    )

    verification = verify_session(replayed.path)
    assert verification.ok
    metadata = verification.metadata
    assert metadata is not None
    assert metadata["source"] == "replay"
    assert metadata["point_count"] == 3 * 8
    assert metadata["frames"]["replay_from"] == "frames.bin"

    result = importer.import_session(
        data_root=tmp_path / "piScan-data", session=replayed.path
    )
    assert result.status == "imported"
    assert result.destination is not None


def test_pi_and_mac_verifiers_agree(tmp_path: Path) -> None:
    """The Pi's pre-flight and the Mac's authoritative check must not diverge."""

    from piscan_pi.verify import verify_session as pi_verify

    session = record_into(tmp_path)
    mac_check = verify_session(session.path)
    pi_check = pi_verify(session.path)
    assert mac_check.ok and pi_check.ok
    assert mac_check.files_checked == pi_check.files_checked
    assert mac_check.bytes_checked == pi_check.bytes_checked

    raw = session.path / RAW_RELATIVE
    raw.write_bytes(raw.read_bytes() + b"\x00")
    mac_check = verify_session(session.path)
    pi_check = pi_verify(session.path)
    assert not mac_check.ok and not pi_check.ok
    assert any("bytes" in e for e in mac_check.errors)
    assert any("bytes" in e for e in pi_check.errors)
