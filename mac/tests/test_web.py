from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from piscan.catalog import build_catalogs
from piscan.cli import main
from piscan.web import create_server, list_projects, project_summary

from conftest import make_session, project_scan_dir

OPENER = build_opener(ProxyHandler({}))


def site_document() -> dict:
    return {
        "schema_version": 1,
        "site_id": "11223344-2222-4222-8222-222222222222",
        "site_name": "Avi Redwood",
        "scan_type": "exterior",
        "units": "m",
        "created_utc": "2026-12-15T00:00:00Z",
        "ground": {
            "method": "csf",
            "grid_m": 1.0,
            "faces": 5350,
            "interpolated": 0.1805,
            "z_range": [-2.6, 3.9],
        },
        "canopy": {"included": True, "faces": 4957, "max_z": 14.0},
        "trees": [
            {
                "id": "T01",
                "centre": [-11.422, -1.007],
                "ground_z": -0.462,
                "measured_top_z": 3.338,
                "slices_measured": 9,
                "diameter_at_base_m": 0.945,
                "eccentricity": 1.393,
                "platform": {"height_m": 3.0, "measured": True, "radius_m": 0.51},
                "profile": {"bins": 16, "slices": []},
                "notes": [],
            }
        ],
        "structures": [],
        "exports": {"glb": "site.glb", "skp": None},
    }


@pytest.fixture
def web_project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "data"
    root.mkdir()
    make_session(project_scan_dir(root), name="Avi Redwood")
    result = build_catalogs(root)[0]
    project = result.project_dir
    (project / "site.json").write_text(json.dumps(site_document()), encoding="utf-8")
    (project / "site.glb").write_bytes(b"glTF")
    inbox = project / "inbox" / "3d-model-anything"
    (inbox / "room.zip").write_bytes(b"PK\x03\x04fake")
    (project / "inbox" / "stray.txt").write_text("hello", encoding="utf-8")
    exports = project / "exports"
    exports.mkdir(exist_ok=True)
    (exports / "avi-redwood-voxel50.skp").write_bytes(b"skp-placeholder")
    (exports / "index.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "exports": [
                    {
                        "session": "avi_redwood--a1b2c3d4",
                        "file": "avi-redwood-voxel50.skp",
                        "points": 100,
                        "faces": 42,
                        "voxel_m": 0.5,
                        "bytes": 15,
                        "created_utc": "2026-12-15T01:00:00Z",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return root, project


def test_project_summary_lists_everything(web_project) -> None:
    root, project = web_project
    projects = list_projects(root)
    assert len(projects) == 1
    summary = projects[0]
    assert summary["folder"] == project.name
    assert summary["scan_type"] is None  # fixture has no scan_type
    assert len(summary["sessions"]) == 1
    session = summary["sessions"][0]
    assert session["folder"].endswith("--a1b2c3d4")
    assert session["has_preview"] is False

    inbox = {entry["name"]: entry for entry in summary["inbox"]}
    assert inbox["3d-model-anything/room.zip"]["source"] == "3d-model-anything"
    assert inbox["3d-model-anything/room.zip"]["bytes"] == 8
    assert inbox["stray.txt"]["source"] == "inbox"

    assert len(summary["exports"]) == 1
    export = summary["exports"][0]
    assert export["file"] == "avi-redwood-voxel50.skp"
    assert export["format"] == "skp"
    assert export["indexed"] is True
    assert export["voxel_m"] == 0.5
    assert export["faces"] == 42

    site = summary["site"]
    assert site["tree_count"] == 1
    assert site["trees"][0]["id"] == "T01"
    assert site["trees"][0]["platform_measured"] is True
    assert site["ground"]["method"] == "csf"
    assert site["glb"] is True


def test_project_summary_handles_missing_optional_parts(data_root) -> None:
    make_session(project_scan_dir(data_root), name="Avi Redwood")
    result = build_catalogs(data_root)[0]

    summary = project_summary(result.project_dir)

    assert summary["site"] is None
    assert summary["inbox"] == []
    assert summary["exports"] == []
    assert summary["counts"] == {
        "sessions": 1,
        "inbox": 0,
        "exports": 0,
        "has_site": False,
    }


@pytest.fixture
def live_server(web_project):
    root, _project = web_project
    server = create_server(root, port=0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield url, root
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _get(url: str):
    with OPENER.open(url, timeout=5) as response:
        return response.status, response.headers, response.read()


def test_http_server_serves_ui_and_api(live_server) -> None:
    url, _root = live_server

    status, headers, body = _get(f"{url}/")
    assert status == 200
    assert "text/html" in headers["Content-Type"]
    page = body.decode("utf-8")
    assert "piScan" in page
    assert "/vendor/three.module.min.js" in page
    assert "http://" not in page and "https://" not in page

    status, headers, body = _get(f"{url}/app.js")
    assert status == 200
    assert "javascript" in headers["Content-Type"]
    assert b"THREE" in body

    status, _headers, body = _get(f"{url}/vendor/three.module.min.js")
    assert status == 200
    assert len(body) > 100_000

    status, _headers, body = _get(f"{url}/style.css")
    assert status == 200
    assert b"--bg" in body

    status, _headers, body = _get(f"{url}/api/health")
    health = json.loads(body)
    assert status == 200
    assert health["ok"] is True
    assert health["projects"] == 1

    status, _headers, body = _get(f"{url}/api/projects")
    payload = json.loads(body)
    assert status == 200
    assert payload["data_root"] == str(_root)
    assert len(payload["projects"]) == 1
    folder = payload["projects"][0]["folder"]

    status, _headers, body = _get(f"{url}/api/projects/{folder}")
    detail = json.loads(body)
    assert status == 200
    assert detail["site"]["tree_count"] == 1
    assert detail["inbox"][0]["name"] == "3d-model-anything/room.zip"

    status, headers, body = _get(f"{url}/api/projects/{folder}/site")
    site_document_payload = json.loads(body)
    assert status == 200
    assert site_document_payload["trees"][0]["id"] == "T01"
    assert site_document_payload["ground"]["method"] == "csf"

    status, headers, body = _get(f"{url}/api/projects/{folder}/site.glb")
    assert status == 200
    assert headers["Content-Type"] == "model/gltf-binary"
    assert body == b"glTF"


def test_http_errors_are_json_and_no_traversal(live_server) -> None:
    url, _root = live_server

    with pytest.raises(HTTPError) as error:
        _get(f"{url}/api/projects/does-not-exist")
    assert error.value.code == 404
    assert "project not found" in json.loads(error.value.read())["error"]

    session = "missing-session"
    folder = json.loads(_get(f"{url}/api/projects")[2])["projects"][0]["folder"]
    with pytest.raises(HTTPError) as error:
        _get(
            f"{url}/api/projects/{folder}/sessions/{session}/points?max=10"
        )
    assert error.value.code == 404
    assert "session not found" in json.loads(error.value.read())["error"]

    # Real session, but the fixture stores raw/scan.bin rather than frames.bin.
    real_session = json.loads(_get(f"{url}/api/projects/{folder}")[2])["sessions"][0][
        "folder"
    ]
    with pytest.raises(HTTPError) as error:
        _get(
            f"{url}/api/projects/{folder}/sessions/{real_session}/points?max=10"
        )
    assert error.value.code == 404
    assert "no previewable" in json.loads(error.value.read())["error"]

    with pytest.raises(HTTPError) as error:
        _get(f"{url}/%2e%2e/README.md")
    assert error.value.code == 404


def test_site_route_404_without_site_json(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    make_session(project_scan_dir(root), name="Avi Redwood")
    build_catalogs(root)
    server = create_server(root, port=0, quiet=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        folder = json.loads(_get(f"{url}/api/projects")[2])["projects"][0]["folder"]
        with pytest.raises(HTTPError) as error:
            _get(f"{url}/api/projects/{folder}/site")
        assert error.value.code == 404
        assert "no site.json" in json.loads(error.value.read())["error"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _post_json(url: str, payload: dict):
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with OPENER.open(request, timeout=5) as response:
        return response.status, json.loads(response.read())


def test_section_export_is_saved_listed_and_never_overwritten(live_server) -> None:
    url, root = live_server
    folder = json.loads(_get(f"{url}/api/projects")[2])["projects"][0]["folder"]
    endpoint = f"{url}/api/projects/{folder}/exports/section"
    document = {
        "kind": "site-trunk-section",
        "schema_version": 1,
        "datum": {"kind": "project"},
        "elevation": {"project_z": {"inches": 11.25, "display": '11 1/4"'}},
        "trees": [],
    }
    payload = {"name": "section-project-test.json", "document": document}

    status, saved = _post_json(endpoint, payload)
    assert status == 201
    assert saved["file"] == "sections/section-project-test.json"
    target = root / "projects" / folder / "exports" / "sections" / payload["name"]
    assert target.is_file()
    assert json.loads(target.read_text(encoding="utf-8")) == document

    detail = json.loads(_get(f"{url}/api/projects/{folder}")[2])
    section_exports = [item for item in detail["exports"] if item["file"].startswith("sections/")]
    assert len(section_exports) == 1
    assert section_exports[0]["format"] == "json"
    assert section_exports[0]["indexed"] is False

    status, again = _post_json(endpoint, payload)
    assert status == 200
    assert again["unchanged"] is True

    changed = dict(document)
    changed["datum"] = {"kind": "project", "note": "changed"}
    with pytest.raises(HTTPError) as error:
        _post_json(endpoint, {"name": payload["name"], "document": changed})
    assert error.value.code == 409
    assert "already exists" in json.loads(error.value.read())["error"]

    bad = {"name": "../escape.json", "document": document}
    with pytest.raises(HTTPError) as error:
        _post_json(endpoint, bad)
    assert error.value.code == 400
    assert "plain .json filename" in json.loads(error.value.read())["error"]


def test_inbox_upload_and_scan_endpoints(live_server) -> None:
    import io
    import zipfile

    url, root = live_server
    folder = json.loads(_get(f"{url}/api/projects")[2])["projects"][0]["folder"]
    endpoint = f"{url}/api/projects/{folder}/inbox"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.json", '{"format": "house-capture/5"}')
        archive.writestr("rooms/room-0.json", "{}")
    data = buffer.getvalue()
    request = Request(
        f"{endpoint}/3d-model-anything/upload.zip",
        data=data,
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    with OPENER.open(request, timeout=5) as response:
        assert response.status == 201
        uploaded = json.loads(response.read())
    assert uploaded["file"] == "3d-model-anything/upload.zip"
    assert uploaded["entry"]["status"] == "queued"
    assert uploaded["entry"]["detected_format"] == "house-capture"
    assert uploaded["entry"]["detected_version"] == "5"

    detail = json.loads(_get(f"{url}/api/projects/{folder}")[2])
    assert any(
        entry["name"] == "3d-model-anything/upload.zip" and entry["status"] == "queued"
        for entry in detail["inbox"]
    )

    # same filename must not be overwritten; the raw endpoint returns 409
    duplicate = Request(
        f"{endpoint}/3d-model-anything/upload.zip",
        data=data,
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    with pytest.raises(HTTPError) as error:
        OPENER.open(duplicate, timeout=5)
    assert error.value.code == 409
    assert "already exists" in json.loads(error.value.read())["error"]

    dropped = root / "projects" / folder / "inbox" / "photos" / "site.jpg"
    dropped.write_bytes(b"jpeg-bytes")
    status, scanned = _post_json(f"{endpoint}/scan", {})
    assert status == 200
    # the fixture's two pre-existing dropped files plus the new photo
    assert scanned["registered"] == 3
    after = {entry["name"]: entry for entry in scanned["inbox"]}
    assert after["photos/site.jpg"]["status"] == "queued"
    assert after["photos/site.jpg"]["detected_format"] == "photo"

    bad_name = Request(
        f"{endpoint}/photos/..",
        data=b"x",
        headers={"Content-Type": "application/octet-stream"},
        method="POST",
    )
    with pytest.raises(HTTPError) as error:
        OPENER.open(bad_name, timeout=5)
    assert error.value.code == 400
    assert "invalid filename" in json.loads(error.value.read())["error"]


def test_capture_import_and_model_endpoints(live_server) -> None:
    from house_fixture import make_house_zip

    url, root = live_server
    folder = json.loads(_get(f"{url}/api/projects")[2])["projects"][0]["folder"]
    inbox = root / "projects" / folder / "inbox" / "other" / "interior.zip"
    inbox.write_bytes(make_house_zip())

    status, scanned = _post_json(f"{url}/api/projects/{folder}/inbox/scan", {})
    assert status == 200
    entry = next(e for e in scanned["inbox"] if e["name"] == "other/interior.zip")
    assert entry["status"] == "queued"
    assert entry["detected_format"] == "house-capture"
    capture_id = entry["capture_id"]

    request = Request(
        f"{url}/api/projects/{folder}/captures/{capture_id}/import",
        data=b"",
        method="POST",
    )
    with OPENER.open(request, timeout=5) as response:
        assert response.status == 200
        imported = json.loads(response.read())
    assert imported["status"] == "ready"
    assert imported["rooms"][0]["wall_count"] == 4
    assert imported["rooms"][0]["opening_count"] == 2

    status, headers, body = _get(f"{url}/api/projects/{folder}/model")
    assert status == 200
    scene = json.loads(body)
    assert scene["schema_version"] == 1
    assert scene["scan_type"] == "interior"
    assert len(scene["objects"]) == 8

    status, headers, body = _get(f"{url}/api/projects/{folder}/measurements")
    assert status == 200
    measurements = json.loads(body)
    assert measurements["schema_version"] == 1
    assert any(item["kind"] == "floor_area" for item in measurements["measurements"])

    detail = json.loads(_get(f"{url}/api/projects/{folder}")[2])
    assert detail["model"]["scene"] is True
    assert detail["model"]["counts"] == {"floor": 1, "wall": 4, "opening": 2, "object": 1}
    assert detail["model"]["transforms"] is True
    assert detail["model"]["measurements_count"] >= 8
    assert len(detail["captures"]) == 1
    assert detail["captures"][0]["status"] == "ready"
    assert all(entry["name"] != "other/interior.zip" for entry in detail["inbox"])

    # Import is idempotent / reports unchanged, and unknown capture is 404.
    request = Request(
        f"{url}/api/projects/{folder}/captures/{capture_id}/import",
        data=b"",
        method="POST",
    )
    with OPENER.open(request, timeout=5) as response:
        assert json.loads(response.read())["status"] == "unchanged"
    missing = Request(
        f"{url}/api/projects/{folder}/captures/cap_000000000000/import",
        data=b"",
        method="POST",
    )
    with pytest.raises(HTTPError) as error:
        OPENER.open(missing, timeout=5)
    assert error.value.code == 404
