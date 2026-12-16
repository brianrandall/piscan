from __future__ import annotations

import math
from pathlib import Path

import pytest

from piscan import contracts, layout
from piscan.housecapture import HouseCaptureError, import_capture
from piscan.inbox import list_captures, list_inbox, scan_inbox
from piscan import housecapture

from house_fixture import make_house_project_zip, make_house_zip, room_payload


def make_project(tmp_path: Path) -> Path:
    project = tmp_path / "projects" / "interior-demo--11223344"
    for source in layout.INBOX_SOURCES:
        (project / layout.INBOX_SUBDIR / source).mkdir(parents=True)
    return project


def register_zip(project: Path, data: bytes, name: str = "room.zip") -> dict:
    (project / layout.INBOX_SUBDIR / "3d-model-anything" / name).write_bytes(data)
    scan_inbox(project)
    return next(
        entry
        for entry in list_inbox(project)
        if entry["name"] == f"3d-model-anything/{name}"
    )


def test_housecapture_import_promotes_and_writes_canonical_model(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    data = make_house_zip()
    entry = register_zip(project, data)
    assert entry["status"] == "queued"
    assert entry["detected_format"] == "house-capture"

    result = import_capture(project, entry["capture_id"])

    assert result["status"] == "ready"
    assert result["model_revision"] == 1
    assert len(result["rooms"]) == 1
    room = result["rooms"][0]
    assert room["name"] == "Test Room"
    assert room["wall_count"] == 4
    assert room["opening_count"] == 2
    assert room["object_count"] == 1
    assert room["floor_area_m2"] == pytest.approx(12.0, abs=1e-3)
    assert result["assets"]["meshes"] == ["mesh/room-0.ply"]
    assert result["assets"]["roomplan_json"] == ["rooms/room-0.json"]

    capture_id = entry["capture_id"]
    raw = project / layout.RAW_SUBDIR / capture_id / "room.zip"
    assert raw.read_bytes() == data
    assert not (project / layout.INBOX_SUBDIR / "3d-model-anything" / "room.zip").exists()
    bundle = project / layout.PROCESSED_SUBDIR / capture_id / "bundle"
    assert (bundle / "manifest.json").is_file()
    assert (bundle / "rooms" / "room-0.json").is_file()

    scene = __import__("json").loads(
        (project / layout.MODEL_SUBDIR / "scene.json").read_text(encoding="utf-8")
    )
    transforms = __import__("json").loads(
        (project / layout.MODEL_SUBDIR / "transforms.json").read_text(encoding="utf-8")
    )
    measurements = __import__("json").loads(
        (project / layout.MODEL_SUBDIR / "measurements.json").read_text(encoding="utf-8")
    )
    assert contracts.validate("scene", scene) == []
    assert contracts.validate("transforms", transforms) == []
    assert contracts.validate("measurements", measurements) == []

    assert scene["model_revision"] == 1
    assert scene["scan_type"] == "interior"
    assert scene["coordinate_frame"]["up"] == "Z"
    assert len(scene["rooms"]) == 1
    assert scene["rooms"][0]["name"] == "Test Room"
    types = [obj["type"] for obj in scene["objects"]]
    assert types.count("floor") == 1
    assert types.count("wall") == 4
    assert types.count("opening") == 2
    assert types.count("object") == 1
    for obj in scene["objects"]:
        assert obj["source_capture_ids"] == [capture_id]
        assert obj["edit_history"] == []
    walls = [obj for obj in scene["objects"] if obj["type"] == "wall"]
    lengths = sorted(
        round(
            math.hypot(
                wall["geometry"]["end"][0] - wall["geometry"]["start"][0],
                wall["geometry"]["end"][1] - wall["geometry"]["start"][1],
            ),
            2,
        )
        for wall in walls
    )
    assert lengths == [3.0, 3.0, 4.0, 4.0]
    openings = {obj["geometry"]["kind"]: obj["geometry"] for obj in scene["objects"] if obj["type"] == "opening"}
    assert openings["door"]["width_m"] == pytest.approx(0.9)
    assert openings["door"]["sill_m"] == 0.0
    assert openings["window"]["sill_m"] == pytest.approx(0.9)
    assert openings["window"]["height_m"] == pytest.approx(1.2)
    floors = [obj for obj in scene["objects"] if obj["type"] == "floor"]
    assert all(point[2] == pytest.approx(0.0, abs=1e-4) for point in floors[0]["geometry"]["points"])
    assert floors[0]["geometry_method"] == "fitted"

    transform = transforms["transforms"][0]
    assert transform["capture_id"] == capture_id
    assert transform["native_frame"] == {"up": "Y", "handedness": "right", "units": "m"}
    # Project frame is recorded on the document; transform matrix is 16 values.
    assert len(transform["to_project"]) == 16
    assert transform["status"] == "accepted"
    assert transform["method"] == "first_capture_room_aligned"

    kinds = {m["kind"]: m["value"] for m in measurements["measurements"]}
    assert kinds["floor_area"] == pytest.approx(12.0, abs=1e-3)
    assert sorted(m["value"] for m in measurements["measurements"] if m["kind"] == "wall_length") == [3.0, 3.0, 4.0, 4.0]
    assert any(m["kind"] == "opening_width" and m["value"] == pytest.approx(0.9) for m in measurements["measurements"])
    assert all(m["verification_state"] == "unverified" for m in measurements["measurements"])

    captures = list_captures(project)
    assert len(captures) == 1
    assert captures[0]["capture_id"] == capture_id
    assert captures[0]["status"] == "ready"
    assert captures[0]["raw_path"].startswith(f"raw/{capture_id}/")
    assert captures[0]["processed_path"] == f"processed/{capture_id}/bundle"
    assert list_inbox(project) == []

    again = import_capture(project, capture_id)
    assert again["status"] == "unchanged"
    assert again["model_revision"] == 1


def test_inferred_floor_is_labelled_when_floor_polygon_absent(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    room = room_payload()
    room["floors"] = []
    entry = register_zip(project, make_house_zip(room=room))

    result = import_capture(project, entry["capture_id"])

    scene = __import__("json").loads(
        (project / layout.MODEL_SUBDIR / "scene.json").read_text(encoding="utf-8")
    )
    floor = next(obj for obj in scene["objects"] if obj["type"] == "floor")
    assert floor["geometry_method"] == "inferred"
    assert floor["confidence"] == "low"
    assert result["rooms"][0]["floor_area_m2"] == pytest.approx(12.0, abs=1e-3)


def test_unsupported_and_invalid_captures_report_errors_and_keep_raw(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    (project / layout.INBOX_SUBDIR / "photos" / "site.jpg").write_bytes(b"jpeg")
    scan_inbox(project)
    photo = next(e for e in list_inbox(project) if e["name"] == "photos/site.jpg")
    with pytest.raises(HouseCaptureError, match="not a house-capture bundle"):
        import_capture(project, photo["capture_id"])
    assert (project / layout.INBOX_SUBDIR / "photos" / "site.jpg").is_file()

    bad_room = room_payload()
    bad_room["walls"] = []
    bad_zip = make_house_zip(room=bad_room)
    entry = register_zip(project, bad_zip, name="bad-room.zip")
    with pytest.raises(HouseCaptureError, match="has no walls"):
        import_capture(project, entry["capture_id"])

    raw = project / layout.RAW_SUBDIR / entry["capture_id"] / "bad-room.zip"
    assert raw.read_bytes() == bad_zip
    capture = next(c for c in list_captures(project) if c["capture_id"] == entry["capture_id"])
    assert capture["status"] == "failed"
    assert "has no walls" in capture["error"]
    assert not (project / layout.MODEL_SUBDIR / "scene.json").exists()


def test_refuses_second_capture_without_registration(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    first = register_zip(project, make_house_zip(), name="first.zip")
    import_capture(project, first["capture_id"])

    second_room = room_payload()
    second_room["walls"] = second_room["walls"][:2]
    second = register_zip(project, make_house_zip(room=second_room), name="second.zip")
    with pytest.raises(HouseCaptureError, match="another capture"):
        import_capture(project, second["capture_id"])
    # The first capture's model is untouched and the second raw bytes are kept.
    scene = __import__("json").loads(
        (project / layout.MODEL_SUBDIR / "scene.json").read_text(encoding="utf-8")
    )
    assert scene["model_revision"] == 1
    assert (project / layout.RAW_SUBDIR / second["capture_id"] / "second.zip").is_file()


def test_real_style_nested_house_project_bundle(tmp_path: Path) -> None:
    import json

    project = make_project(tmp_path)
    data = make_house_project_zip()
    entry = register_zip(project, data)
    assert entry["detected_format"] == "house-capture"
    assert entry["detected_version"] == "5"

    result = import_capture(project, entry["capture_id"])
    assert result["status"] == "ready"
    room = result["rooms"][0]
    assert room["name"] == "Kitchen"
    assert room["wall_count"] == 4
    assert room["opening_count"] == 2
    assert room["object_count"] == 1
    assert room["source_file"].endswith("rooms/room-0.json")
    assert result["assets"]["photos"] == 2
    assert result["assets"]["depth_frames"] == 1
    assert result["assets"]["roomplan_json"] == [
        "sessions/2026-12-16 14.07.31/rooms/room-0.json"
    ]
    assert result["assets"]["manifest"] is True
    bundle = project / layout.PROCESSED_SUBDIR / entry["capture_id"] / "bundle"
    assert (bundle / "house.json").is_file()
    assert not (bundle / "2026-12-16 14.07.31").exists()  # wrapper unwrapped
    scene = json.loads((project / layout.MODEL_SUBDIR / "scene.json").read_text(encoding="utf-8"))
    assert contracts.validate("scene", scene) == []
    assert scene["rooms"][0]["name"] == "Kitchen"
    assert len(scene["objects"]) == 1 + 4 + 2 + 1
