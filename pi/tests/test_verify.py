from __future__ import annotations

import json

from piscan_pi.recorder import RAW_RELATIVE, record_session
from piscan_pi.simulator import synthetic_frames
from piscan_pi.verify import verify_session

SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


def make(tmp_path, **kwargs):
    data_root = tmp_path / "data"
    data_root.mkdir(exist_ok=True)
    return record_session(
        data_root,
        synthetic_frames(frames=kwargs.pop("frames", 3), points_per_frame=4),
        name=kwargs.pop("name", "verify me"),
        site_id=SITE_ID,
        **kwargs,
    )


def test_accepts_a_freshly_recorded_session(tmp_path) -> None:
    session = make(tmp_path)
    check = verify_session(session.path)
    assert check.ok, check.errors
    assert check.session_id == session.session_id
    assert check.files_checked == 2
    assert check.bytes_checked > 0


def test_rejects_missing_complete_marker(tmp_path) -> None:
    session = make(tmp_path)
    (session.path / "COMPLETE").unlink()
    check = verify_session(session.path)
    assert not check.ok
    assert any("COMPLETE" in error for error in check.errors)


def test_rejects_tampered_raw_bytes(tmp_path) -> None:
    session = make(tmp_path)
    raw = session.path / RAW_RELATIVE
    raw.write_bytes(raw.read_bytes() + b"\x00")
    check = verify_session(session.path)
    assert not check.ok
    assert any("bytes" in error for error in check.errors)
    assert any("hash mismatch" in error for error in check.errors)


def test_rejects_undeclared_file(tmp_path) -> None:
    session = make(tmp_path)
    (session.path / "sneaky.bin").write_bytes(b"x")
    check = verify_session(session.path)
    assert not check.ok
    assert any("not covered by manifest" in error for error in check.errors)


def test_rejects_mutable_file_in_manifest(tmp_path) -> None:
    session = make(tmp_path)
    manifest = session.path / "manifest.sha256"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    lines.append(f"{'0' * 64}  notes.md")
    manifest.write_text("\n".join(sorted(lines)) + "\n", encoding="utf-8")
    check = verify_session(session.path)
    assert not check.ok
    assert any("absent or mutable" in error for error in check.errors)


def test_rejects_unsafe_manifest_path(tmp_path) -> None:
    session = make(tmp_path)
    manifest = session.path / "manifest.sha256"
    manifest.write_text(f"{'0' * 64}  ../escape\n", encoding="utf-8")
    check = verify_session(session.path)
    assert not check.ok
    assert any("unsafe path" in error for error in check.errors)


def test_rejects_in_progress_status(tmp_path) -> None:
    data_root = tmp_path / "data"
    data_root.mkdir()
    from piscan_pi.recorder import Recorder

    recorder = Recorder(data_root, name="partial", site_id=SITE_ID).begin()
    recorder.add_frame(next(synthetic_frames(frames=1, points_per_frame=2)))
    session = recorder.finalize(status="interrupted")

    check = verify_session(session.path)
    assert not check.ok
    assert any("only 'complete'" in error for error in check.errors)


def test_rejects_symlink(tmp_path) -> None:
    session = make(tmp_path)
    (session.path / "link.bin").symlink_to(session.path / RAW_RELATIVE)
    check = verify_session(session.path)
    assert not check.ok
    assert any("symlink" in error for error in check.errors)


def test_metadata_agrees_with_raw_file(tmp_path) -> None:
    session = make(tmp_path, frames=4)
    metadata = json.loads((session.path / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["point_count"] == 16
    assert metadata["raw_files"][0]["bytes"] == (session.path / RAW_RELATIVE).stat().st_size
    assert verify_session(session.path).ok


def test_folder_suffix_mismatch_is_only_a_warning(tmp_path) -> None:
    session = make(tmp_path)
    renamed = session.path.with_name("verify_me--deadbeef")
    session.path.rename(renamed)
    check = verify_session(renamed)
    assert check.ok, check.errors
    assert any("folder suffix" in warning for warning in check.warnings)
