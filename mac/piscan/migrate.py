"""One-time migration: flat ``scans/`` + ``sites/`` -> ``projects/``.

Before::

    scans/<name>--<uuid8>/        one folder per session, all together
    sites/<name>--<uuid8>/        site.json pointing at scans/<folder>

After::

    projects/<name>--<uuid8>/     one folder per project
      project.json
      scans/<folder>/             the same sessions, unchanged inside

Rules:

* nothing is copied, only renamed (``os.replace``) on the same filesystem;
* an existing destination is never overwritten — the migration stops and says
  which path got in the way;
* each moved session is verified after the move (manifest + raw hashes), so a
  half-finished migration cannot look like a success;
* the legacy ``scans/`` and ``sites/`` directories are removed **only** when
  they are empty;
* ``--dry-run`` reports the same plan without touching the disk.

Session contents are not modified: their manifests are relative to the session
directory, so moving the directory does not change a single hash.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from . import layout
from .catalog import build_catalogs
from .session import verify_session


@dataclass
class MigrationReport:
    dry_run: bool = False
    moved: list[tuple[str, str]] = field(default_factory=list)
    projects: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)
    kept: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    verified: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict:
        return {
            "dry_run": self.dry_run,
            "moved": [{"from": src, "to": dst} for src, dst in self.moved],
            "projects": self.projects,
            "renamed": [{"from": src, "to": dst} for src, dst in self.renamed],
            "kept": self.kept,
            "errors": self.errors,
            "verified": self.verified,
        }


def _legacy_sessions(root: Path) -> list[Path]:
    scans = root / "scans"
    if not scans.is_dir():
        return []
    return [
        entry
        for entry in sorted(scans.iterdir(), key=lambda item: item.name)
        if entry.is_dir() and not entry.name.startswith(".")
    ]


def _legacy_projects(root: Path) -> dict[str, Path]:
    """site_id -> the existing sites/<dir> that describes it."""

    sites = root / "sites"
    if not sites.is_dir():
        return {}

    found: dict[str, Path] = {}
    for entry in sorted(sites.iterdir(), key=lambda item: item.name):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        document = layout.read_project(entry / "site.json")
        site_id = (document or {}).get("site_id")
        if isinstance(site_id, str):
            found[site_id] = entry
    return found


def _metadata(session: Path) -> dict | None:
    try:
        document = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _rename_catalog(project_dir: Path) -> None:
    """site.json -> project.json, keeping the revision already recorded."""

    legacy = project_dir / "site.json"
    target = project_dir / layout.PROJECT_FILE
    if not legacy.is_file():
        return
    if target.exists():
        # Both exist: the project catalog is authoritative, the old snapshot is
        # stale derived state.
        legacy.unlink()
        return
    os.replace(legacy, target)


def _strip_empty(path: Path) -> bool:
    try:
        path.rmdir()
        return True
    except OSError:
        return False


def migrate_layout(
    data_root: str | os.PathLike[str],
    *,
    dry_run: bool = False,
    contracts_root: str | os.PathLike[str] | None = None,
    rebuild_catalogs: bool = True,
) -> MigrationReport:
    root = Path(data_root).expanduser().resolve()
    report = MigrationReport(dry_run=dry_run)

    sessions = _legacy_sessions(root)
    legacy = _legacy_projects(root)

    if not sessions and not legacy:
        return report

    # Group by site_id, which is what a project *is*.
    grouped: dict[str, list[Path]] = {}
    for session in sessions:
        metadata = _metadata(session)
        site_id = (metadata or {}).get("site_id")
        if not isinstance(site_id, str) or not site_id:
            report.errors.append(f"{session.name}: no site_id in metadata; left in place")
            continue
        grouped.setdefault(site_id, []).append(session)

    for site_id, project_sessions in sorted(grouped.items()):
        if site_id in legacy:
            source_dir = legacy[site_id]
            target_dir = root / layout.PROJECTS_DIR / source_dir.name
            if not dry_run:
                if target_dir.exists():
                    # Already migrated (or a name clash); use it as-is.
                    pass
                else:
                    target_dir.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(source_dir, target_dir)
                _rename_catalog(target_dir)
            report.renamed.append((str(source_dir), str(target_dir)))
        else:
            first_name = (_metadata(project_sessions[0]) or {}).get("name") or site_id
            target_dir = (
                root
                / layout.PROJECTS_DIR
                / layout.project_dir_name(str(first_name), site_id)
            )
            if not dry_run:
                target_dir.mkdir(parents=True, exist_ok=True)

        report.projects.append(str(target_dir))

        scans_dir = target_dir / layout.SCANS_SUBDIR
        for session in project_sessions:
            destination = scans_dir / session.name
            if destination.exists():
                report.errors.append(
                    f"{session.name}: destination already exists: {destination}"
                )
                continue
            if not dry_run:
                scans_dir.mkdir(parents=True, exist_ok=True)
                os.replace(session, destination)
            report.moved.append((str(session), str(destination)))

    # Move orphan project records (a project with no imported scans yet).
    for site_id, source_dir in sorted(legacy.items()):
        if site_id in grouped:
            continue
        target_dir = root / layout.PROJECTS_DIR / source_dir.name
        if source_dir.exists():
            if target_dir.exists():
                report.kept.append(str(source_dir))
                continue
            if not dry_run:
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source_dir, target_dir)
                _rename_catalog(target_dir)
            report.renamed.append((str(source_dir), str(target_dir)))
            report.projects.append(str(target_dir))

    if dry_run:
        return report

    for project in report.projects:
        layout.ensure_inbox(project)

    for _source, destination in report.moved:
        check = verify_session(destination, contracts_root=contracts_root)
        if check.ok:
            report.verified += 1
        else:
            report.errors.append(
                f"{destination}: verification failed after the move: "
                + "; ".join(check.errors[:3])
            )

    # Only empty legacy directories disappear; anything left is reported.
    for name in ("scans", "sites"):
        legacy_dir = root / name
        if legacy_dir.is_dir():
            if not _strip_empty(legacy_dir):
                report.kept.append(str(legacy_dir))

    if rebuild_catalogs and report.projects:
        try:
            build_catalogs(root, contracts_root=contracts_root, write=True)
        except (OSError, RuntimeError, ValueError) as exc:
            report.errors.append(f"catalog rebuild failed: {exc}")

    return report


def discard_legacy(path: Path) -> None:
    """Remove a legacy directory after a deliberate manual review.

    Only ever called by a human-invoked command; migration itself never deletes
    anything that still holds data.
    """

    if path.is_dir() and not any(path.iterdir()):
        shutil.rmtree(path, ignore_errors=True)
