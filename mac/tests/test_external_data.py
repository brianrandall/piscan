from __future__ import annotations

import copy
import io
import json
import zipfile
from pathlib import Path

import pytest

from piscan import contracts, layout
from piscan import external_data
from piscan.inbox import list_inbox, scan_inbox


FIXTURE = Path(__file__).resolve().parents[1].parent / "contracts" / "fixtures" / "external-dataset.sample.json"


def make_project(tmp_path: Path) -> Path:
    project = tmp_path / "projects" / "demo--11223344"
    layout.ensure_inbox(project)
    return project


def _load_descriptor() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_external_dataset_descriptor_fixture_validates() -> None:
    document = _load_descriptor()
    assert contracts.validate("external_dataset", document) == []
    assert external_data.validate_manifest(document) == []


def test_external_dataset_descriptor_rejects_bad_kind_path_and_registration() -> None:
    bad_kind = _load_descriptor()
    bad_kind["kind"] = "live-video"
    assert any("kind" in error for error in contracts.validate("external_dataset", bad_kind))

    absolute = _load_descriptor()
    absolute["assets"][0]["path"] = "/Users/someone/photo.zip"
    assert any("assets" in error or "path" in error for error in contracts.validate("external_dataset", absolute))

    traversal = _load_descriptor()
    traversal["assets"][0]["path"] = "raw/../../escape.zip"
    assert contracts.validate("external_dataset", traversal)

    registered = _load_descriptor()
    registered["registration"] = {
        "status": "registered",
        "method": "manual-anchors",
        "transform_path": None,
        "residual_m": 0.01,
    }
    assert contracts.validate("external_dataset", registered)


def test_external_dataset_helpers_reserve_capture_paths() -> None:
    project = Path("/tmp/project")
    assert external_data.external_dir(project, "cap_0123456789ab") == (
        project / "processed" / "cap_0123456789ab" / "external"
    )
    assert external_data.manifest_path(project, "cap_0123456789ab").name == "dataset.json"
    assert external_data.registration_path(project, "cap_0123456789ab").name == "registration.json"
    assert external_data.kind_for_detected_format("opendronemap") == "photogrammetry"
    assert external_data.kind_for_detected_format("gaussian-splat") == "gaussian-splat"
    assert external_data.kind_for_detected_format("house-capture") is None
    with pytest.raises(ValueError):
        external_data.external_dir(project, "../escape")


def test_inbox_detects_splat_ply_vs_plain_point_cloud_ply(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    inbox = project / layout.INBOX_SUBDIR
    splat = inbox / "other" / "scene.ply"
    splat.write_bytes(
        b"ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
        b"property float x\nproperty float f_dc_0\nend_header\n"
    )
    plain = inbox / "other" / "cloud.ply"
    plain.write_bytes(
        b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nend_header\n"
    )
    (inbox / "other" / "scene.ksplat").write_bytes(b"ksplat")

    result = scan_inbox(project)
    entries = {entry["name"]: entry for entry in result["inbox"]}
    assert entries["other/scene.ply"]["detected_format"] == "gaussian-splat"
    assert entries["other/cloud.ply"]["detected_format"] == "point-cloud"
    assert entries["other/scene.ksplat"]["detected_format"] == "gaussian-splat"


def test_inbox_detects_splat_ply_inside_zip_and_photo_sets(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    inbox = project / layout.INBOX_SUBDIR
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "scene.ply",
            "ply\nformat binary_little_endian 1.0\nelement vertex 1\n"
            "property float x\nproperty float f_rest_0\nend_header\n",
        )
    (inbox / "other" / "splat.zip").write_bytes(buffer.getvalue())

    photos = inbox / "photos" / "drone"
    photos.mkdir()
    (photos / "DJI_0001.JPG").write_bytes(b"jpg1")
    (photos / "DJI_0002.JPG").write_bytes(b"jpg2")
    photo_zip = io.BytesIO()
    with zipfile.ZipFile(photo_zip, "w") as archive:
        archive.writestr("DJI_0001.JPG", b"jpg1")
        archive.writestr("DJI_0002.JPG", b"jpg2")
    (inbox / "photos" / "drone.zip").write_bytes(photo_zip.getvalue())

    result = scan_inbox(project)
    entries = {entry["name"]: entry for entry in result["inbox"]}
    assert entries["other/splat.zip"]["detected_format"] == "gaussian-splat"
    assert entries["photos/drone"]["detected_format"] == "photo-set"
    assert entries["photos/drone.zip"]["detected_format"] == "photo-set"


def test_inbox_detects_opendronemap_colmap_mesh_and_point_cloud(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    inbox = project / layout.INBOX_SUBDIR

    odm = inbox / "other" / "odm"
    (odm / "odm_texturing").mkdir(parents=True)
    (odm / "odm_orthophoto").mkdir()
    (odm / "odm_texturing" / "odm_textured_model_geo.obj").write_text("o model\n", encoding="utf-8")
    (odm / "odm_orthophoto" / "odm_orthophoto.tif").write_bytes(b"tif")

    colmap = inbox / "other" / "colmap"
    sparse = colmap / "sparse" / "0"
    sparse.mkdir(parents=True)
    for name in ("cameras.bin", "images.bin", "points3D.bin"):
        (sparse / name).write_bytes(b"bin")

    (inbox / "other" / "garden.glb").write_bytes(b"glb")
    (inbox / "other" / "yard.usdz").write_bytes(b"usdz")
    (inbox / "other" / "lidar.las").write_bytes(b"las")

    result = scan_inbox(project)
    entries = {entry["name"]: entry for entry in result["inbox"]}
    assert entries["other/odm"]["detected_format"] == "opendronemap"
    assert entries["other/colmap"]["detected_format"] == "colmap"
    assert entries["other/garden.glb"]["detected_format"] == "mesh"
    assert entries["other/yard.usdz"]["detected_format"] == "mesh"
    assert entries["other/lidar.las"]["detected_format"] == "point-cloud"
    assert all(entry["status"] == "queued" for entry in entries.values())
