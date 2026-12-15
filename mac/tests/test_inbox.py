from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from piscan import layout
from piscan.inbox import (
    InboxConflict,
    InboxError,
    InboxNameError,
    list_inbox,
    scan_inbox,
    store_upload,
)


def make_project(tmp_path: Path) -> Path:
    project = tmp_path / "projects" / "demo--11223344"
    for source in layout.INBOX_SOURCES:
        (project / layout.INBOX_SUBDIR / source).mkdir(parents=True)
    return project


def house_zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", '{"format": "house-capture/5"}')
        archive.writestr("rooms/room-0.json", '{"walls": []}')
        archive.writestr("mesh/room-0.ply", "ply\n")
    return buffer.getvalue()


def test_list_shows_unregistered_then_scan_hashes_and_detects(tmp_path) -> None:
    project = make_project(tmp_path)
    inbox = project / layout.INBOX_SUBDIR
    (inbox / "3d-model-anything" / "room.zip").write_bytes(house_zip_bytes())
    (inbox / "photos" / "site.jpg").write_bytes(b"jpeg")

    before = {entry["name"]: entry for entry in list_inbox(project)}
    assert before["3d-model-anything/room.zip"]["status"] == "unregistered"
    assert before["3d-model-anything/room.zip"]["capture_id"] is None

    result = scan_inbox(project)

    assert result["registered"] == 2
    after = {entry["name"]: entry for entry in result["inbox"]}
    room = after["3d-model-anything/room.zip"]
    assert room["status"] == "queued"
    assert room["source"] == "3d-model-anything"
    assert room["detected_format"] == "house-capture"
    assert room["detected_version"] == "5"
    assert room["capture_id"] == f"cap_{room['sha256'][:12]}"
    assert room["bytes"] == len(house_zip_bytes())
    photo = after["photos/site.jpg"]
    assert photo["status"] == "queued"
    assert photo["detected_format"] == "photo"

    again = scan_inbox(project)
    assert again["registered"] == 0


def test_duplicate_content_shares_capture_id_and_is_flagged(tmp_path) -> None:
    project = make_project(tmp_path)
    data = house_zip_bytes()
    inbox = project / layout.INBOX_SUBDIR
    (inbox / "3d-model-anything" / "room.zip").write_bytes(data)
    (inbox / "other" / "room-copy.zip").write_bytes(data)

    scan_inbox(project)

    entries = {entry["name"]: entry for entry in list_inbox(project)}
    first = entries["3d-model-anything/room.zip"]
    second = entries["other/room-copy.zip"]
    assert first["capture_id"] == second["capture_id"]
    assert second["duplicate_of"] == "3d-model-anything/room.zip"


def test_bad_zip_is_failed_with_error_and_bad_paths_are_rejected(tmp_path) -> None:
    project = make_project(tmp_path)
    inbox = project / layout.INBOX_SUBDIR
    (inbox / "other" / "bad.zip").write_bytes(b"not a zip")
    unsafe = io.BytesIO()
    with zipfile.ZipFile(unsafe, "w") as archive:
        archive.writestr("../escape.txt", "no")
    (inbox / "other" / "unsafe.zip").write_bytes(unsafe.getvalue())

    scan_inbox(project)

    entries = {entry["name"]: entry for entry in list_inbox(project)}
    assert entries["other/bad.zip"]["status"] == "failed"
    assert "invalid zip" in entries["other/bad.zip"]["error"]
    assert entries["other/unsafe.zip"]["status"] == "failed"
    assert "unsafe archive path" in entries["other/unsafe.zip"]["error"]


def test_dropped_directory_bundle_is_registered(tmp_path) -> None:
    project = make_project(tmp_path)
    bundle = project / layout.INBOX_SUBDIR / "3d-model-anything" / "room-folder"
    (bundle / "rooms").mkdir(parents=True)
    (bundle / "mesh").mkdir()
    (bundle / "manifest.json").write_text(
        '{"format": "house-capture/5"}', encoding="utf-8"
    )
    (bundle / "rooms" / "room-0.json").write_text("{}", encoding="utf-8")
    (bundle / "mesh" / "room-0.ply").write_text("ply\n", encoding="utf-8")

    result = scan_inbox(project)

    entry = result["inbox"][0]
    assert entry["kind"] == "folder"
    assert entry["status"] == "queued"
    assert entry["files"] == 3
    assert entry["detected_format"] == "house-capture"
    assert entry["detected_version"] == "5"
    assert entry["capture_id"].startswith("cap_")


def test_store_upload_streams_and_never_overwrites(tmp_path) -> None:
    project = make_project(tmp_path)
    data = house_zip_bytes()

    entry = store_upload(
        project,
        "3d-model-anything",
        "room.zip",
        io.BytesIO(data),
        len(data),
    )

    target = project / layout.INBOX_SUBDIR / "3d-model-anything" / "room.zip"
    assert target.read_bytes() == data
    assert entry["status"] == "queued"
    assert entry["detected_format"] == "house-capture"
    assert entry["capture_id"].startswith("cap_")

    with pytest.raises(InboxConflict):
        store_upload(project, "3d-model-anything", "room.zip", io.BytesIO(data), len(data))
    assert target.read_bytes() == data


def test_store_upload_rejects_bad_names_sources_and_short_streams(tmp_path) -> None:
    project = make_project(tmp_path)
    data = house_zip_bytes()
    with pytest.raises(InboxNameError):
        store_upload(project, "../photos", "a.jpg", io.BytesIO(data), len(data))
    with pytest.raises(InboxNameError):
        store_upload(project, "photos", "../escape.jpg", io.BytesIO(data), len(data))
    with pytest.raises(InboxNameError):
        store_upload(project, "photos", ".hidden", io.BytesIO(data), len(data))
    with pytest.raises(InboxError):
        store_upload(project, "photos", "short.jpg", io.BytesIO(b"abc"), 100)

    folder = project / layout.INBOX_SUBDIR / "photos"
    assert not list(folder.iterdir())


def test_promote_keeps_duplicate_files_in_raw_store(tmp_path) -> None:
    from piscan.inbox import list_captures, promote_capture

    project = make_project(tmp_path)
    data = house_zip_bytes()
    inbox = project / layout.INBOX_SUBDIR
    (inbox / "3d-model-anything" / "room.zip").write_bytes(data)
    (inbox / "other" / "room-copy.zip").write_bytes(data)
    scan_inbox(project)
    capture_id = next(
        entry["capture_id"]
        for entry in list_inbox(project)
        if entry["name"] == "3d-model-anything/room.zip"
    )

    primary = promote_capture(project, capture_id)

    raw_root = project / layout.RAW_SUBDIR / capture_id
    assert (raw_root / "room.zip").read_bytes() == data
    assert (raw_root / "duplicates" / "other" / "room-copy.zip").read_bytes() == data
    assert primary["status"] == "processing"
    assert not (inbox / "3d-model-anything" / "room.zip").exists()
    captures = {item["raw_path"]: item for item in list_captures(project)}
    assert captures[f"raw/{capture_id}/room.zip"]["status"] == "processing"
    assert captures[f"raw/{capture_id}/duplicates/other/room-copy.zip"]["status"] == "duplicate"
