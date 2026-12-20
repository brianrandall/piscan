"""Mac data-root layout.

One project per site::

    <data-root>/
      projects/
        avi_redwood_hillside--456a74d0/
          project.json                  membership, revision, anchor
          scans/
            avi_redwood_hillside--456a74d0/   one session (manifest-sealed)
            avi_redwood_hillside_south--9f2c1a01/
          exports/                      exported .skp / .glb / index.json
          inbox/                        dropped capture bundles awaiting ingest
            piscan/                     incoming Pi captures
            3d-model-anything/          HouseCapture exports / ZIP bundles
            photos/                     independent site reference photos
            other/                      any other capture export / bundle
          raw/<capture_id>/             immutable original capture data
          processed/<capture_id>/       extracted/derived processing output
          model/                        canonical scene/transforms/measurements
      .incoming/    transient rsync staging
      .quarantine/  failed imports, with REPORT.txt

A **project** is the set of scans that share one ``site_id``. The field keeps
its old name because it lives inside ``metadata.json``, which the manifest
seals — renaming it would rewrite every finalized capture. Everything a person
reads (folders, ``project.json``, the UI, the docs) says project.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator

from .paths import slugify

PROJECTS_DIR = "projects"
SCANS_SUBDIR = "scans"
EXPORTS_SUBDIR = "exports"
INBOX_SUBDIR = "inbox"
INBOX_SOURCES = ("piscan", "3d-model-anything", "photos", "other")
RAW_SUBDIR = "raw"
PROCESSED_SUBDIR = "processed"
MODEL_SUBDIR = "model"
PROJECT_FILE = "project.json"


def projects_root(data_root: str | os.PathLike[str]) -> Path:
    return Path(data_root).expanduser().resolve() / PROJECTS_DIR


def project_dir_name(name: str, site_id: str) -> str:
    return f"{slugify(name)}--{site_id[:8]}"


def ensure_inbox(project_dir: str | os.PathLike[str]) -> Path:
    """Create and return the project's inbox folder with source subfolders.

    The inbox is the drop point for capture exports that are not already in
    the piScan session path: Pi captures under ``piscan/``, 3D Model Anything
    bundles under ``3d-model-anything/``, reference photos under ``photos/``.
    Files are left untouched until an importer understands them.
    """

    inbox = Path(project_dir) / INBOX_SUBDIR
    inbox.mkdir(parents=True, exist_ok=True)
    for source in INBOX_SOURCES:
        (inbox / source).mkdir(exist_ok=True)
    return inbox


def session_folder_name(name: str, session_id: str) -> str:
    return f"{slugify(name)}--{session_id[:8]}"


def read_project(document_path: Path) -> dict | None:
    try:
        document = json.loads(document_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def iter_project_dirs(data_root: str | os.PathLike[str]) -> Iterator[Path]:
    root = projects_root(data_root)
    if not root.is_dir():
        return
    for entry in sorted(root.iterdir(), key=lambda item: item.name):
        if entry.is_dir() and not entry.name.startswith("."):
            yield entry


def iter_sessions(data_root: str | os.PathLike[str]) -> Iterator[Path]:
    """Yield every session directory, newest project last, sorted by name."""

    for project in iter_project_dirs(data_root):
        scans = project / SCANS_SUBDIR
        if not scans.is_dir():
            continue
        for entry in sorted(scans.iterdir(), key=lambda item: item.name):
            if entry.is_dir() and not entry.name.startswith("."):
                yield entry


def project_for_site(data_root: str | os.PathLike[str], site_id: str) -> Path | None:
    """Find the existing project directory for *site_id*.

    Prefer ``project.json``. During a batch of several imports with the same
    site_id the catalog has not been written yet, so also recognise a project
    directory that already contains a verified session for the same site.
    """

    fallback: Path | None = None
    for project in iter_project_dirs(data_root):
        document = read_project(project / PROJECT_FILE)
        if document and document.get("site_id") == site_id:
            return project
        if fallback is not None:
            continue
        scans = project / SCANS_SUBDIR
        if not scans.is_dir():
            continue
        for entry in sorted(scans.iterdir(), key=lambda item: item.name):
            metadata = read_project(entry / "metadata.json")
            if metadata and metadata.get("site_id") == site_id:
                fallback = project
                break
    return fallback


def find_session(
    data_root: str | os.PathLike[str], session_id: str
) -> Path | None:
    """Find an already-imported session anywhere under projects/.

    Identity comes from metadata, never from the folder name, so a renamed
    project cannot cause a duplicate import.
    """

    for session in iter_sessions(data_root):
        metadata_path = session / "metadata.json"
        if not metadata_path.is_file():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(metadata, dict) and metadata.get("session_id") == session_id:
            return session
    return None


def find_session_by_folder(
    data_root: str | os.PathLike[str], folder: str
) -> Path | None:
    """Find a session folder by name, wherever its project lives."""

    for session in iter_sessions(data_root):
        if session.name == folder:
            return session
    return None


def relative_path(data_root: str | os.PathLike[str], session: Path) -> str:
    """A session's path relative to the data root, POSIX style."""

    root = Path(data_root).expanduser().resolve()
    return session.resolve().relative_to(root).as_posix()
