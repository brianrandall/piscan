from __future__ import annotations

import json

from piscan.session import verify_session

from conftest import make_session, rewrite_manifest


def test_fixture_verifies(session_dir) -> None:
    result = verify_session(session_dir)
    assert result.ok, result.errors
    assert result.session_id == "a1b2c3d4-1111-4111-8111-111111111111"
    assert result.files_checked == 2
    assert result.bytes_checked == (session_dir / "metadata.json").stat().st_size + 28


def test_edited_notes_do_not_affect_verification(session_dir) -> None:
    (session_dir / "notes.md").write_text("edited in the field\n", encoding="utf-8")
    assert verify_session(session_dir).ok


def test_tampered_raw_file_is_reported(session_dir) -> None:
    target = session_dir / "raw" / "scan.bin"
    data = bytearray(target.read_bytes())
    data[0] ^= 0xFF
    target.write_bytes(bytes(data))

    result = verify_session(session_dir)
    assert not result.ok
    assert any("hash mismatch for raw/scan.bin" in error for error in result.errors)


def test_missing_complete_marker_fails(session_dir) -> None:
    (session_dir / "COMPLETE").unlink()
    result = verify_session(session_dir)
    assert not result.ok
    assert any("COMPLETE" in error for error in result.errors)


def test_in_progress_status_rejected(session_dir) -> None:
    metadata_path = session_dir / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["status"] = "in_progress"
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    rewrite_manifest(session_dir)

    result = verify_session(session_dir)
    assert not result.ok
    assert any("only 'complete'" in error for error in result.errors)


def test_undeclared_raw_file_fails(session_dir) -> None:
    (session_dir / "raw" / "extra.bin").write_bytes(b"surprise")
    result = verify_session(session_dir)
    assert not result.ok
    assert any("raw file not declared" in error for error in result.errors)


def test_uncovered_immutable_file_fails(session_dir) -> None:
    (session_dir / "trajectory.csv").write_text("t,x\n", encoding="utf-8")
    result = verify_session(session_dir)
    assert not result.ok
    assert any("not covered by manifest: trajectory.csv" in error for error in result.errors)


def test_mutable_file_in_manifest_fails(session_dir) -> None:
    manifest_path = session_dir / "manifest.sha256"
    lines = manifest_path.read_text(encoding="utf-8").splitlines()
    lines.append("0" * 64 + "  notes.md")
    lines.sort(key=lambda line: line.split("  ", 1)[1])
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = verify_session(session_dir)
    assert not result.ok
    assert any("absent or mutable: notes.md" in error for error in result.errors)


def test_metadata_hash_mismatch_is_cross_checked(session_dir) -> None:
    metadata_path = session_dir / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["raw_files"][0]["sha256"] = "0" * 64
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    rewrite_manifest(session_dir)

    result = verify_session(session_dir)
    assert not result.ok
    assert any("raw_files[0].sha256 does not match" in error for error in result.errors)
    assert any("differs between metadata" in error for error in result.errors)


def test_symlink_rejected(session_dir) -> None:
    (session_dir / "link.bin").symlink_to(session_dir / "raw" / "scan.bin")
    result = verify_session(session_dir)
    assert not result.ok
    assert any("symlink" in error for error in result.errors)


def test_folder_suffix_mismatch_is_only_a_warning(tmp_path) -> None:
    session = make_session(tmp_path, folder="not-the-uuid")
    result = verify_session(session)
    assert result.ok
    assert any("folder suffix" in warning for warning in result.warnings)
