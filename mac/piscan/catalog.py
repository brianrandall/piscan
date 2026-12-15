"""Build the Mac-local project catalog from imported sessions.

A project is the set of scans sharing one ``site_id``; ``project.json`` records
that membership inside ``projects/<slug>--<uuid8>/``. Existing membership is
never dropped: a session that disappears from the project is retained with
``status: "archived"``.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import contracts, layout
from .paths import check_relative_posix, slugify
from .session import sha256_file  # noqa: F401  (re-exported convenience for callers)

CATALOG_NAME = layout.PROJECT_FILE
SCHEMA = "project"


class CatalogError(RuntimeError):
    pass


@dataclass
class CatalogResult:
    site_id: str
    project_dir: Path
    revision: int
    changed: bool
    session_count: int


def _read_json(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogError(f"cannot read {path}: {exc}") from exc
    if not isinstance(document, dict):
        raise CatalogError(f"{path} must contain a JSON object")
    return document


def _atomic_write(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _scan_rows(
    data_root: Path, contracts_root: str | os.PathLike[str] | None
) -> list[dict]:
    rows: list[dict] = []
    for entry in layout.iter_sessions(data_root):
        metadata_path = entry / "metadata.json"
        if not metadata_path.is_file():
            continue

        document = _read_json(metadata_path)
        if document is None:
            continue
        errors = contracts.validate("metadata", document, contracts_root)
        if errors:
            raise CatalogError(
                f"{metadata_path}: " + "; ".join(errors)
            )

        relative = layout.relative_path(data_root, entry)
        check_relative_posix(relative, label="relative_path")
        rows.append(
            {
                "session_id": document["session_id"],
                "relative_path": relative,
                "name": document["name"],
                "created_utc": document["created_utc"],
                "status": document["status"],
                "scan_type": document.get("scan_type"),
                "_site_id": document["site_id"],
            }
        )

    return rows


def _existing_catalogs(data_root: Path) -> dict[str, tuple[Path, dict]]:
    catalogs: dict[str, tuple[Path, dict]] = {}
    for entry in layout.iter_project_dirs(data_root):
        document = _read_json(entry / CATALOG_NAME)
        if document is None:
            continue
        site_id = document.get("site_id")
        if isinstance(site_id, str):
            catalogs[site_id] = (entry, document)
    return catalogs


class ProjectTypeError(RuntimeError):
    pass


def set_project_type(
    data_root: str | os.PathLike[str],
    project: str,
    scan_type: str,
    *,
    contracts_root: str | os.PathLike[str] | None = None,
) -> CatalogResult:
    """Set a project's site type on the Mac-owned catalog.

    New scans record their type inside sealed session metadata; projects made
    before that field existed (the indoor demo captures, for example) can be
    classified here without rewriting any sealed capture file. Refuses when a
    session already states a different type.
    """

    if scan_type not in ("exterior", "interior"):
        raise ProjectTypeError("type must be 'exterior' or 'interior'")
    root = Path(data_root).expanduser().resolve()
    needle = project.strip()
    slug = slugify(needle)
    matches = [
        directory
        for directory in layout.iter_project_dirs(root)
        if needle in directory.name or (slug and slug in directory.name)
    ]
    if not matches:
        raise ProjectTypeError(f"no project matching {project!r}")
    if len(matches) > 1:
        raise ProjectTypeError(
            "project name is ambiguous: " + ", ".join(item.name for item in matches)
        )
    project_dir = matches[0]
    document = _read_json(project_dir / CATALOG_NAME)
    if document is None:
        raise ProjectTypeError(f"{project_dir.name}: no readable project.json")

    for row in _scan_rows(root, contracts_root):
        if row["_site_id"] == document.get("site_id") and row.get("scan_type"):
            if row["scan_type"] != scan_type:
                raise ProjectTypeError(
                    f"session {row['session_id']} already records scan_type="
                    f"{row['scan_type']!r}; the project cannot be set to "
                    f"{scan_type!r}"
                )

    if document.get("scan_type") == scan_type:
        layout.ensure_inbox(project_dir)
        return CatalogResult(
            site_id=document["site_id"],
            project_dir=project_dir,
            revision=int(document.get("revision", 0)),
            changed=False,
            session_count=len(document.get("sessions", [])),
        )

    document["scan_type"] = scan_type
    document["revision"] = int(document.get("revision", 0)) + 1
    errors = contracts.validate(SCHEMA, document, contracts_root)
    if errors:
        raise ProjectTypeError("project.json would be invalid: " + "; ".join(errors))
    layout.ensure_inbox(project_dir)
    _atomic_write(project_dir / CATALOG_NAME, document)
    return CatalogResult(
        site_id=document["site_id"],
        project_dir=project_dir,
        revision=document["revision"],
        changed=True,
        session_count=len(document.get("sessions", [])),
    )


def build_catalogs(
    data_root: str | os.PathLike[str],
    *,
    contracts_root: str | os.PathLike[str] | None = None,
    write: bool = True,
) -> list[CatalogResult]:
    root = Path(data_root).expanduser().resolve()
    rows = _scan_rows(root, contracts_root)
    existing = _existing_catalogs(root)

    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(row["_site_id"], []).append(row)

    results: list[CatalogResult] = []

    for site_id, site_rows in sorted(grouped.items()):
        site_rows.sort(key=lambda row: (row["created_utc"], row["session_id"]))
        previous_dir, previous = existing.get(site_id, (None, None))
        previous_sessions = {
            session["session_id"]: session
            for session in (previous or {}).get("sessions", [])
            if isinstance(session, dict) and "session_id" in session
        }

        sessions = []
        for row in site_rows:
            sessions.append(
                {
                    "session_id": row["session_id"],
                    "relative_path": row["relative_path"],
                    "name": row["name"],
                    "created_utc": row["created_utc"],
                    "status": row["status"],
                }
            )

        present = {session["session_id"] for session in sessions}
        for session_id, session in sorted(previous_sessions.items()):
            if session_id not in present:
                archived = dict(session)
                archived["status"] = "archived"
                sessions.append(archived)

        anchor_session_id = (previous or {}).get("anchor_session_id")
        if anchor_session_id not in present:
            anchor_session_id = sessions[0]["session_id"]

        site_name = (previous or {}).get("site_name") or site_rows[0]["name"]
        created_utc = (previous or {}).get("created_utc") or site_rows[0]["created_utc"]
        scan_type = next(
            (row["scan_type"] for row in site_rows if row.get("scan_type")),
            (previous or {}).get("scan_type"),
        )

        if previous_dir is not None:
            project_dir = previous_dir
            revision = int(previous.get("revision", 0))
        else:
            project_dir = (
                root
                / layout.PROJECTS_DIR
                / layout.project_dir_name(site_name, site_id)
            )
            revision = 0

        document = {
            "schema_version": contracts.schema_version(contracts_root),
            "site_id": site_id,
            "site_name": site_name,
            "anchor_session_id": anchor_session_id,
            "created_utc": created_utc,
            "revision": revision,
            **({"scan_type": scan_type} if scan_type else {}),
            "sessions": sessions,
        }

        comparable_new = {key: value for key, value in document.items() if key != "revision"}
        comparable_old = (
            {key: value for key, value in previous.items() if key != "revision"}
            if previous is not None
            else None
        )
        changed = comparable_old != comparable_new

        if changed or previous is None:
            revision += 1
            document["revision"] = revision
            errors = contracts.validate(SCHEMA, document, contracts_root)
            if errors:
                raise CatalogError(
                    "generated project.json is invalid: " + "; ".join(errors)
                )
            if write:
                layout.ensure_inbox(project_dir)
                _atomic_write(project_dir / CATALOG_NAME, document)
        else:
            document["revision"] = revision
            if write:
                layout.ensure_inbox(project_dir)

        results.append(
            CatalogResult(
                site_id=site_id,
                project_dir=project_dir,
                revision=document["revision"],
                changed=changed or previous is None,
                session_count=len(sessions),
            )
        )

    return results
