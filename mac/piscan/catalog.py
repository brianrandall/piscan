"""Build the Mac-local site catalog from imported sessions.

``site.json`` is Pi-owned in the field; the Mac catalog is derived state in its
own data root. Existing membership is never dropped: sessions that disappear
from ``scans/`` are retained with ``status: "archived"``.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import contracts
from .paths import check_relative_posix, slugify
from .session import sha256_file  # noqa: F401  (re-exported convenience for callers)

CATALOG_NAME = "site.json"


class CatalogError(RuntimeError):
    pass


@dataclass
class CatalogResult:
    site_id: str
    site_dir: Path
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
    scans_dir = data_root / "scans"
    if not scans_dir.is_dir():
        return []

    rows: list[dict] = []
    for entry in sorted(scans_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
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

        relative = f"scans/{entry.name}"
        check_relative_posix(relative, label="relative_path")
        rows.append(
            {
                "session_id": document["session_id"],
                "relative_path": relative,
                "name": document["name"],
                "created_utc": document["created_utc"],
                "status": document["status"],
                "_site_id": document["site_id"],
            }
        )

    return rows


def _existing_catalogs(data_root: Path) -> dict[str, tuple[Path, dict]]:
    catalogs: dict[str, tuple[Path, dict]] = {}
    sites_dir = data_root / "sites"
    if not sites_dir.is_dir():
        return catalogs

    for entry in sorted(sites_dir.iterdir()):
        document = _read_json(entry / CATALOG_NAME) if entry.is_dir() else None
        if document is None:
            continue
        site_id = document.get("site_id")
        if isinstance(site_id, str):
            catalogs[site_id] = (entry, document)
    return catalogs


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

        if previous_dir is not None:
            site_dir = previous_dir
            revision = int(previous.get("revision", 0))
        else:
            site_dir = root / "sites" / f"{slugify(site_name)}--{site_id[:8]}"
            revision = 0

        document = {
            "schema_version": contracts.schema_version(contracts_root),
            "site_id": site_id,
            "site_name": site_name,
            "anchor_session_id": anchor_session_id,
            "created_utc": created_utc,
            "revision": revision,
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
            errors = contracts.validate("site", document, contracts_root)
            if errors:
                raise CatalogError("generated site.json is invalid: " + "; ".join(errors))
            if write:
                _atomic_write(site_dir / CATALOG_NAME, document)
        else:
            document["revision"] = revision

        results.append(
            CatalogResult(
                site_id=site_id,
                site_dir=site_dir,
                revision=document["revision"],
                changed=changed or previous is None,
                session_count=len(sessions),
            )
        )

    return results
