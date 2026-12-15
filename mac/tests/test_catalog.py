from __future__ import annotations

import json

from piscan import contracts
from piscan.catalog import build_catalogs
from piscan.session import verify_session

from conftest import FIXTURE_SITE_ID, make_session, project_scan_dir


def scans(data_root):
    return project_scan_dir(data_root)


def site_documents(data_root):
    documents = []
    for path in sorted((data_root / "projects").glob("*/project.json")):
        documents.append(json.loads(path.read_text(encoding="utf-8")))
    return documents


def test_no_sessions_produces_no_catalogs(data_root) -> None:
    assert build_catalogs(data_root) == []


def test_builds_valid_catalog_for_one_site(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")
    make_session(
        scans(data_root),
        name="Avi Redwood - north",
        session_id="e5f6a7b8-1111-4111-8111-111111111111",
    )

    results = build_catalogs(data_root)

    assert len(results) == 1
    assert results[0].site_id == FIXTURE_SITE_ID
    assert results[0].revision == 1
    assert results[0].session_count == 2
    assert results[0].changed

    documents = site_documents(data_root)
    assert len(documents) == 1
    document = documents[0]
    assert contracts.validate("project", document) == []
    assert document["site_name"] == "Avi Redwood"
    assert [session["status"] for session in document["sessions"]] == [
        "complete",
        "complete",
    ]
    paths = [session["relative_path"] for session in document["sessions"]]
    assert all(path.startswith("projects/") and "/scans/" in path for path in paths)


def test_rebuild_is_stable(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")
    first = build_catalogs(data_root)[0]

    second = build_catalogs(data_root)[0]

    assert first.revision == second.revision == 1
    assert second.changed is False


def test_new_session_increments_revision(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")
    build_catalogs(data_root)

    make_session(
        scans(data_root),
        name="Avi Redwood - second",
        session_id="e5f6a7b8-1111-4111-8111-111111111111",
    )
    result = build_catalogs(data_root)[0]

    assert result.revision == 2
    assert result.session_count == 2


def test_removed_session_is_archived_not_dropped(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")
    second = make_session(
        scans(data_root),
        name="Avi Redwood - second",
        session_id="e5f6a7b8-1111-4111-8111-111111111111",
    )
    build_catalogs(data_root)

    import shutil

    shutil.rmtree(second)
    result = build_catalogs(data_root)[0]

    assert result.revision == 2
    assert result.session_count == 2
    document = site_documents(data_root)[0]
    statuses = {
        session["session_id"]: session["status"] for session in document["sessions"]
    }
    assert statuses["e5f6a7b8-1111-4111-8111-111111111111"] == "archived"


def test_check_mode_does_not_write(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")

    results = build_catalogs(data_root, write=False)

    assert results[0].revision == 1
    assert site_documents(data_root) == []


def test_catalog_works_with_imported_sessions(data_root, session_dir) -> None:
    from piscan.importer import import_session

    imported = import_session(data_root=data_root, session=session_dir)
    assert verify_session(imported.destination).ok

    result = build_catalogs(data_root)[0]

    assert result.session_count == 1
    document = site_documents(data_root)[0]
    assert document["sessions"][0]["relative_path"] == (
        f"projects/{imported.destination.parent.parent.name}/scans/"
        f"{imported.destination.name}"
    )


def test_catalog_carries_the_site_type(data_root) -> None:
    import json as _json

    from piscan.catalog import build_catalogs

    directory = scans(data_root)
    session = make_session(directory, name="Avi Redwood")
    metadata_path = session / "metadata.json"
    metadata = _json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["scan_type"] = "exterior"
    metadata_path.write_text(_json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    from conftest import rewrite_manifest

    rewrite_manifest(session)

    build_catalogs(data_root)

    documents = site_documents(data_root)
    assert documents[0]["scan_type"] == "exterior"
    assert contracts.validate("project", documents[0]) == []


def test_project_gets_an_inbox_folder(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")

    result = build_catalogs(data_root)[0]

    assert (result.project_dir / "inbox").is_dir()
    assert (result.project_dir / "inbox" / "3d-model-anything").is_dir()
    assert (result.project_dir / "inbox" / "piscan").is_dir()
    assert (result.project_dir / "inbox" / "photos").is_dir()


def test_check_mode_does_not_create_the_inbox(data_root) -> None:
    make_session(scans(data_root), name="Avi Redwood")

    build_catalogs(data_root, write=False)

    inboxes = list((data_root / "projects").glob("*/inbox"))
    assert inboxes == []


def test_set_project_type_backfills_catalog_and_is_preserved(data_root) -> None:
    from piscan.catalog import set_project_type

    make_session(scans(data_root), name="Indoor demo")
    built = build_catalogs(data_root)[0]
    assert "scan_type" not in site_documents(data_root)[0]

    updated = set_project_type(data_root, "Indoor demo", "interior")

    assert updated.changed
    document = site_documents(data_root)[0]
    assert document["scan_type"] == "interior"
    assert document["revision"] == built.revision + 1
    assert contracts.validate("project", document) == []
    # The next catalog rebuild keeps the project-level type.
    again = build_catalogs(data_root)[0]
    assert again.changed is False
    assert site_documents(data_root)[0]["scan_type"] == "interior"


def test_set_project_type_refuses_to_override_session_type(data_root) -> None:
    import pytest

    from piscan.catalog import ProjectTypeError, set_project_type
    from conftest import rewrite_manifest

    session = make_session(scans(data_root), name="Avi Redwood")
    metadata_path = session / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["scan_type"] = "exterior"
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    rewrite_manifest(session)
    build_catalogs(data_root)

    with pytest.raises(ProjectTypeError, match="already records"):
        set_project_type(data_root, "Avi Redwood", "interior")
