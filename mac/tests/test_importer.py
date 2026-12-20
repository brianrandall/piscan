from __future__ import annotations

import json

import pytest

from piscan import importer
from piscan.importer import import_session
from piscan.session import sha256_file, verify_session

from conftest import FIXTURE, make_session, rewrite_manifest


def scan_dirs(data_root):
    return sorted((data_root / "projects").glob("*/scans/*"))


def test_imports_fixture(data_root, session_dir) -> None:
    result = import_session(data_root=data_root, session=session_dir)

    assert result.status == "imported"
    assert result.destination is not None
    assert result.destination.parent.parent.parent == data_root / "projects"
    assert result.destination.parent.name == "scans"
    assert result.destination.name.endswith("--a1b2c3d4")
    assert (result.destination / "manifest.sha256").is_file()
    assert verify_session(result.destination).ok
    assert scan_dirs(data_root) == [result.destination]


def test_reimport_is_a_noop(data_root, session_dir) -> None:
    first = import_session(data_root=data_root, session=session_dir)
    second = import_session(data_root=data_root, session=session_dir)

    assert first.status == "imported"
    assert second.status == "already-imported"
    assert second.destination == first.destination
    assert len(scan_dirs(data_root)) == 1


def test_reimport_preserves_local_notes_edits(data_root, session_dir) -> None:
    first = import_session(data_root=data_root, session=session_dir)
    notes = first.destination / "notes.md"
    notes.write_text("local notes: check the north fence\n", encoding="utf-8")

    second = import_session(data_root=data_root, session=session_dir)

    assert second.status == "already-imported"
    assert notes.read_text(encoding="utf-8") == "local notes: check the north fence\n"


def test_corrupt_session_is_quarantined(data_root, session_dir) -> None:
    target = session_dir / "raw" / "scan.bin"
    data = bytearray(target.read_bytes())
    data[-1] ^= 0xFF
    target.write_bytes(bytes(data))
    original = target.read_bytes()

    result = import_session(data_root=data_root, session=session_dir)

    assert result.status == "quarantined"
    assert result.quarantine is not None
    assert result.quarantine.parent == data_root / ".quarantine"
    assert scan_dirs(data_root) == []
    report = (result.quarantine / "REPORT.txt").read_text(encoding="utf-8")
    assert "raw/scan.bin" in report
    # the source is never modified
    assert target.read_bytes() == original


def test_conflicting_destination_is_quarantined(data_root, session_dir) -> None:
    first = import_session(data_root=data_root, session=session_dir)
    assert first.destination is not None

    # Same identity, different immutable content.
    metadata_path = session_dir / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["point_count"] = 999
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    (session_dir / "raw" / "scan.bin").write_bytes(b"different payload")
    metadata["raw_files"][0]["bytes"] = len(b"different payload")
    metadata["raw_files"][0]["sha256"] = sha256_file(session_dir / "raw" / "scan.bin")
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    rewrite_manifest(session_dir)

    result = import_session(data_root=data_root, session=session_dir)

    assert result.status == "quarantined"
    # Same identity, different bytes: found by session_id wherever it lives.
    assert "already exists and is not identical" in (
        result.quarantine / "REPORT.txt"
    ).read_text(encoding="utf-8")
    assert len(scan_dirs(data_root)) == 1


def test_remote_import_uses_rsync(monkeypatch, data_root, session_dir) -> None:
    calls = {}

    def fake_complete(host, remote_root, scan, ssh_bin):
        calls["complete"] = (host, remote_root, scan)
        return True

    def fake_rsync(host, remote_root, scan, staging, rsync_bin, ssh_bin):
        calls["rsync"] = (host, remote_root, scan, rsync_bin, ssh_bin)
        for item in session_dir.iterdir():
            if item.is_dir():
                import shutil

                shutil.copytree(item, staging / item.name)
            else:
                (staging / item.name).write_bytes(item.read_bytes())

    monkeypatch.setattr(importer, "_remote_has_complete", fake_complete)
    monkeypatch.setattr(importer, "_run_rsync", fake_rsync)

    result = importer.import_session(
        data_root=data_root,
        host="scanner@piscan",
        remote_root="/mnt/piscan-data",
        scan="avi_redwood_initial--a1b2c3d4",
    )

    assert result.status == "imported"
    assert calls["complete"] == (
        "scanner@piscan",
        "/mnt/piscan-data",
        "avi_redwood_initial--a1b2c3d4",
    )
    assert calls["rsync"][0] == "scanner@piscan"


def test_remote_import_refuses_incomplete_session(monkeypatch, data_root) -> None:
    monkeypatch.setattr(importer, "_remote_has_complete", lambda *args: False)

    with pytest.raises(ValueError, match="COMPLETE"):
        importer.import_session(
            data_root=data_root,
            host="scanner@piscan",
            remote_root="/mnt/piscan-data",
            scan="avi_redwood_initial--a1b2c3d4",
        )


def test_rsync_failure_is_quarantined(monkeypatch, data_root) -> None:
    import subprocess

    monkeypatch.setattr(importer, "_remote_has_complete", lambda *args: True)

    def failing_rsync(*args, **kwargs):
        raise subprocess.CalledProcessError(23, ["rsync"])

    monkeypatch.setattr(importer, "_run_rsync", failing_rsync)

    result = importer.import_session(
        data_root=data_root,
        host="scanner@piscan",
        remote_root="/mnt/piscan-data",
        scan="avi_redwood_initial--a1b2c3d4",
    )

    assert result.status == "quarantined"
    assert result.quarantine is not None
    report = (result.quarantine / "REPORT.txt").read_text(encoding="utf-8")
    assert "rsync failed with exit code 23" in report
    assert scan_dirs(data_root) == []


def test_ssh_connection_failure_is_reported(monkeypatch, data_root) -> None:
    class FakeCompleted:
        returncode = 255
        stderr = "ssh: connect to host piscan port 22: Connection refused\n"

    monkeypatch.setattr(
        importer.subprocess, "run", lambda *args, **kwargs: FakeCompleted()
    )

    with pytest.raises(ConnectionError, match="ssh to scanner@piscan failed"):
        importer.import_session(
            data_root=data_root,
            host="scanner@piscan",
            remote_root="/mnt/piscan-data",
            scan="avi_redwood_initial--a1b2c3d4",
        )


def test_remote_scan_name_must_be_a_basename(data_root) -> None:
    with pytest.raises(ValueError):
        import_session(
            data_root=data_root,
            host="scanner@piscan",
            remote_root="/mnt/piscan-data",
            scan="../escape",
        )


def test_source_argument_is_required(data_root) -> None:
    with pytest.raises(ValueError):
        import_session(data_root=data_root, host="scanner@piscan")


def test_fixture_manifest_is_still_valid() -> None:
    # Guard against accidental edits to the committed fixture.
    assert verify_session(FIXTURE).ok


def test_same_site_batch_imports_share_one_project(data_root, tmp_path) -> None:
    site_id = "11223344-2222-4222-8222-222222222222"
    first = make_session(
        tmp_path / "src1",
        name="Site walk 1",
        session_id="11111111-1111-4111-8111-111111111111",
        site_id=site_id,
    )
    second = make_session(
        tmp_path / "src2",
        name="Site walk 2",
        session_id="22222222-2222-4222-8222-222222222222",
        site_id=site_id,
    )
    one = import_session(data_root=data_root, session=first)
    two = import_session(data_root=data_root, session=second)
    assert one.status == "imported" and two.status == "imported"
    assert one.destination is not None and two.destination is not None
    assert one.destination.parent == two.destination.parent
    assert len(list((data_root / "projects").iterdir())) == 1
