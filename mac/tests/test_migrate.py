from __future__ import annotations

import json
from pathlib import Path

import pytest

from piscan.catalog import build_catalogs
from piscan.importer import import_session
from piscan.migrate import migrate_layout
from piscan.session import verify_session

from conftest import FIXTURE_SESSION_ID, FIXTURE_SITE_ID, make_session


def legacy_root(tmp_path: Path) -> Path:
    """A data root in the old shape: scans/ flat, sites/<slug>/site.json."""

    root = tmp_path / "piScan-data"
    (root / "scans").mkdir(parents=True)
    (root / "sites").mkdir()
    return root


def test_nothing_to_do_on_a_fresh_root(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    report = migrate_layout(root)
    assert report.moved == []
    assert report.errors == []


def test_moves_scans_into_the_project_folder(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    session = make_session(root / "scans", name="Avi Redwood")
    (root / "sites" / "avi_redwood--11223344").mkdir()
    (root / "sites" / "avi_redwood--11223344" / "site.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": FIXTURE_SITE_ID,
                "site_name": "Avi Redwood",
                "anchor_session_id": FIXTURE_SESSION_ID,
                "created_utc": "2026-12-09T00:00:00Z",
                "revision": 1,
                "sessions": [],
            }
        ),
        encoding="utf-8",
    )

    report = migrate_layout(root)

    assert report.ok
    assert report.verified == 1
    moved = root / "projects" / "avi_redwood--11223344" / "scans" / session.name
    assert moved.is_dir()
    assert verify_session(moved).ok
    assert not (root / "scans").exists()
    assert not (root / "sites").exists()

    catalog = build_catalogs(root)[0]
    document = json.loads(
        (root / "projects" / "avi_redwood--11223344" / "project.json").read_text(
            encoding="utf-8"
        )
    )
    assert document["site_id"] == FIXTURE_SITE_ID
    assert document["sessions"][0]["relative_path"] == (
        f"projects/avi_redwood--11223344/scans/{session.name}"
    )
    assert catalog.session_count == 1


def test_creates_a_project_when_there_was_no_site_yet(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    session = make_session(root / "scans", name="Fresh Scan")

    report = migrate_layout(root)

    assert report.ok
    project_dir = root / "projects" / f"fresh_scan--{FIXTURE_SITE_ID[:8]}"
    assert (project_dir / "scans" / session.name).is_dir()
    assert (project_dir / "inbox").is_dir()
    assert report.projects == [str(project_dir)]


def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    session = make_session(root / "scans", name="Avi Redwood")

    report = migrate_layout(root, dry_run=True)

    assert report.moved
    assert (root / "scans" / session.name).is_dir()
    assert not (root / "projects").exists()


def test_never_overwrites_an_existing_destination(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    session = make_session(root / "scans", name="Avi Redwood")

    target = root / "projects" / f"avi_redwood--{FIXTURE_SITE_ID[:8]}" / "scans" / session.name
    target.mkdir(parents=True)
    (target / "keep-me.txt").write_text("do not overwrite\n", encoding="utf-8")

    report = migrate_layout(root)

    assert not report.ok
    assert any("already exists" in error for error in report.errors)
    assert (target / "keep-me.txt").read_text(encoding="utf-8") == "do not overwrite\n"
    # The original is still where it was: nothing was destroyed.
    assert (root / "scans" / session.name).is_dir()


def test_migration_is_idempotent(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    make_session(root / "scans", name="Avi Redwood")

    first = migrate_layout(root)
    second = migrate_layout(root)

    assert first.ok and second.ok
    assert second.moved == []
    assert len(list((root / "projects").glob("*/scans/*"))) == 1


def test_import_after_migration_uses_the_new_layout(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    make_session(root / "scans", name="Avi Redwood")
    migrate_layout(root)

    source = make_session(
        tmp_path / "source",
        name="Avi Redwood - second",
        session_id="bbbbbbbb-2222-4222-8222-222222222222",
    )
    imported = import_session(data_root=root, session=source)

    assert imported.status == "imported"
    assert imported.destination.parent.name == "scans"
    assert imported.destination.parent.parent.parent.name == "projects"
    # Same site, so it joins the existing project folder.
    assert imported.destination.parent.parent.name.startswith("avi_redwood--")
    assert len(list((root / "projects").glob("*/scans/*"))) == 2


def test_reimport_finds_a_session_after_a_project_rename(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    make_session(root / "scans", name="Avi Redwood")
    report = migrate_layout(root)
    moved = Path(report.moved[0][1])

    project = next((root / "projects").iterdir())
    renamed = project.with_name("something_else--11223344")
    project.rename(renamed)
    session = renamed / "scans" / moved.name

    again = import_session(data_root=root, session=session)
    assert again.status == "already-imported"
    assert again.destination == session


def test_migration_renames_the_catalog_and_keeps_its_revision(tmp_path: Path) -> None:
    root = legacy_root(tmp_path)
    make_session(root / "scans", name="Avi Redwood")
    sites = root / "sites" / "avi_redwood--11223344"
    sites.mkdir()
    (sites / "site.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": FIXTURE_SITE_ID,
                "site_name": "Avi Redwood",
                "anchor_session_id": FIXTURE_SESSION_ID,
                "created_utc": "2026-12-09T00:00:00Z",
                "revision": 7,
                "sessions": [],
            }
        ),
        encoding="utf-8",
    )

    migrate_layout(root, rebuild_catalogs=False)

    project = root / "projects" / "avi_redwood--11223344"
    assert (project / "project.json").is_file()
    assert not (project / "site.json").exists()
    document = json.loads((project / "project.json").read_text(encoding="utf-8"))
    assert document["revision"] == 7
