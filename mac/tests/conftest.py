from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from piscan.manifest import render
from piscan.paths import slugify
from piscan.session import sha256_file

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "contracts" / "fixtures" / "session-synthetic"
SITE_FIXTURE = REPO_ROOT / "contracts" / "fixtures" / "site.sample.json"
FIXTURE_SESSION_ID = "a1b2c3d4-1111-4111-8111-111111111111"
FIXTURE_SITE_ID = "11223344-2222-4222-8222-222222222222"


def rewrite_manifest(session_dir: Path) -> None:
    entries: dict[str, str] = {}
    for path in sorted(session_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(session_dir).as_posix()
        if relative.startswith("attachments/"):
            continue
        if relative in {"notes.md", "COMPLETE", "manifest.sha256"}:
            continue
        entries[relative] = sha256_file(path)
    (session_dir / "manifest.sha256").write_text(render(entries), encoding="utf-8")


def make_session(
    parent: Path,
    *,
    name: str = "Avi Redwood - initial (synthetic fixture)",
    session_id: str = FIXTURE_SESSION_ID,
    site_id: str = FIXTURE_SITE_ID,
    folder: str | None = None,
) -> Path:
    destination = parent / (folder or f"{slugify(name)}--{session_id[:8]}")
    shutil.copytree(FIXTURE, destination)

    metadata_path = destination / "metadata.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    metadata["name"] = name
    metadata["session_id"] = session_id
    metadata["site_id"] = site_id
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")

    rewrite_manifest(destination)
    return destination


def project_scan_dir(
    data_root: Path, *, name: str = "avi_redwood", site_id: str = FIXTURE_SITE_ID
) -> Path:
    """Where a session of *site_id* lives: projects/<slug>--<id>/scans/."""

    directory = data_root / "projects" / f"{name}--{site_id[:8]}" / "scans"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def sessions(data_root: Path) -> list[Path]:
    return sorted(path for path in (data_root / "projects").glob("*/scans/*") if path.is_dir())


@pytest.fixture
def session_dir(tmp_path: Path) -> Path:
    return make_session(tmp_path)


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    root = tmp_path / "piScan-data"
    root.mkdir()
    return root
