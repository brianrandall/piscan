"""Detect and import newly completed sessions from the Pi.

``piscan pull`` runs one pass; ``piscan watch`` repeats it. Both are
Mac-initiated, non-destructive and idempotent:

* the remote listing is read-only (``pi/scripts/list-completed.py``);
* only sessions the Pi marks complete *and* the Mac verifies are promoted into
  ``scans/``; an identical re-import is a no-op, never an overwrite;
* a session that fails verification is remembered in ``.pull-state.json`` so a
  watch loop does not rsync and re-quarantine it every 15 seconds.

Nothing here deletes from the Pi, and rsync is never given ``--delete``.
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import shlex
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .catalog import CatalogResult, build_catalogs
from .importer import ImportResult, import_session, prepare_data_root
from .paths import check_relative_posix

# The Pi keeps its checkout at ~/Documents/piScan (the run-only mirror).
DEFAULT_REMOTE_SCRIPT = "~/Documents/piScan/pi/scripts/list-completed.py"
STATE_NAME = ".pull-state.json"
STATE_SCHEMA_VERSION = 1


class PullError(RuntimeError):
    """The Pi could not be asked what it has; safe to retry later."""


@dataclass
class PullResult:
    imported: list[str] = field(default_factory=list)
    present: list[str] = field(default_factory=list)
    would_import: list[str] = field(default_factory=list)
    skipped_quarantined: list[tuple[str, str]] = field(default_factory=list)
    quarantined: list[tuple[str, list[str]]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    catalog: list[CatalogResult] = field(default_factory=list)
    catalog_error: str | None = None
    site_builds: list[dict] = field(default_factory=list)
    skp_exports: list[dict] = field(default_factory=list)
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return not self.quarantined and not self.errors and self.catalog_error is None

    @property
    def changed(self) -> bool:
        return bool(self.imported)


def _utc_iso() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).isoformat(timespec="seconds")


def _remote_word(value: str) -> str:
    """Quote a remote path, expanding a leading ``~`` in the remote shell."""

    if value == "~":
        return '"$HOME"'
    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value[2:])
    return shlex.quote(value)


def list_remote_completed(
    *,
    host: str,
    remote_root: str,
    ssh_bin: str = "ssh",
    remote_script: str = DEFAULT_REMOTE_SCRIPT,
    timeout: float | None = 60.0,
) -> list[dict]:
    """Ask the Pi for its completed sessions (read-only, JSON)."""

    command = " ".join(
        [
            "python3",
            _remote_word(remote_script),
            "--data-root",
            _remote_word(remote_root),
            "--complete",
            "--json",
        ]
    )

    try:
        completed = subprocess.run(
            [ssh_bin, "-o", "BatchMode=yes", host, command],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise PullError(f"ssh to {host} timed out while listing sessions") from exc
    except OSError as exc:
        raise PullError(f"cannot run {ssh_bin}: {exc}") from exc

    if completed.returncode == 255:
        detail = (completed.stderr or "").strip().splitlines()
        reason = detail[-1] if detail else "connection failed"
        raise PullError(f"ssh to {host} failed: {reason}")
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().replace("\n", " ")
        raise PullError(
            f"remote listing failed with exit code {completed.returncode}: {detail}"
        )

    try:
        document = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise PullError(f"remote listing was not JSON: {exc}") from exc

    sessions = document.get("sessions") if isinstance(document, dict) else None
    if not isinstance(sessions, list):
        raise PullError("remote listing has no sessions list")

    rows: list[dict] = []
    for row in sessions:
        if not isinstance(row, dict):
            raise PullError(f"remote listing row is not an object: {row!r}")
        folder = row.get("folder")
        if not isinstance(folder, str) or not folder:
            raise PullError(f"remote listing row has no folder: {row!r}")
        check_relative_posix(folder, label="remote session folder")
        if "/" in folder:
            raise PullError(f"remote session folder is not a basename: {folder!r}")
        rows.append(row)

    rows.sort(key=lambda row: str(row["folder"]))
    return rows


def _state_path(data_root: Path) -> Path:
    return data_root / STATE_NAME


def read_state(data_root: Path) -> dict:
    """Read the pull state; a missing or unreadable file means empty state."""

    path = _state_path(data_root)
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema_version": STATE_SCHEMA_VERSION, "quarantined": {}}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {"schema_version": STATE_SCHEMA_VERSION, "quarantined": {}}

    if not isinstance(document, dict):
        return {"schema_version": STATE_SCHEMA_VERSION, "quarantined": {}}
    quarantined = document.get("quarantined")
    if not isinstance(quarantined, dict):
        quarantined = {}
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "updated_utc": document.get("updated_utc"),
        "quarantined": quarantined,
    }


def _write_state(data_root: Path, state: dict) -> None:
    document = {
        "schema_version": STATE_SCHEMA_VERSION,
        "updated_utc": _utc_iso(),
        "quarantined": state.get("quarantined", {}),
    }
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{STATE_NAME}.", dir=data_root
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, _state_path(data_root))
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _local_index(data_root: Path) -> tuple[dict[str, str], set[str]]:
    """Map already-imported session_id -> folder, plus the folder names.

    Sessions live under ``projects/<project>/scans/<folder>``; identity is the
    metadata session_id, never the folder name.
    """

    from . import layout

    by_session: dict[str, str] = {}
    folders: set[str] = set()

    for entry in layout.iter_sessions(data_root):
        folders.add(entry.name)
        try:
            metadata = json.loads(
                (entry / "metadata.json").read_text(encoding="utf-8")
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        session_id = metadata.get("session_id") if isinstance(metadata, dict) else None
        if isinstance(session_id, str):
            by_session.setdefault(session_id, entry.name)

    return by_session, folders


def pull_completed(
    *,
    data_root: str | os.PathLike[str],
    host: str,
    remote_root: str,
    rsync_bin: str = "rsync",
    ssh_bin: str = "ssh",
    remote_script: str = DEFAULT_REMOTE_SCRIPT,
    contracts_root: str | os.PathLike[str] | None = None,
    dry_run: bool = False,
    retry_quarantined: bool = False,
    catalog: bool = True,
    lister: Callable[[], list[dict]] | None = None,
    importer: Callable[..., ImportResult] | None = None,
) -> PullResult:
    """Import every completed Pi session the Mac does not have yet."""

    root = prepare_data_root(data_root)
    result = PullResult(dry_run=dry_run)
    state = read_state(root)
    quarantined_state: dict = state["quarantined"]

    rows = (
        lister()
        if lister is not None
        else list_remote_completed(
            host=host,
            remote_root=remote_root,
            ssh_bin=ssh_bin,
            remote_script=remote_script,
        )
    )
    by_session, folders = _local_index(root)
    import_fn = importer or import_session

    state_changed = False

    for row in rows:
        folder = str(row["folder"])
        session_id = row.get("session_id")
        key = session_id if isinstance(session_id, str) and session_id else folder

        if (isinstance(session_id, str) and session_id in by_session) or (
            folder in folders
        ):
            result.present.append(folder)
            continue

        previous = quarantined_state.get(key)
        if isinstance(previous, dict) and not retry_quarantined:
            result.skipped_quarantined.append(
                (folder, str(previous.get("reason") or "previously quarantined"))
            )
            continue

        if dry_run:
            result.would_import.append(folder)
            continue

        try:
            imported = import_fn(
                data_root=root,
                host=host,
                remote_root=remote_root,
                scan=folder,
                rsync_bin=rsync_bin,
                ssh_bin=ssh_bin,
                contracts_root=contracts_root,
            )
        except ConnectionError as exc:
            raise PullError(str(exc)) from exc
        except (ValueError, OSError) as exc:
            result.errors.append(f"{folder}: {exc}")
            continue

        if imported.status == "imported":
            result.imported.append(folder)
            folders.add(folder)
            if isinstance(session_id, str):
                by_session[session_id] = folder
            if key in quarantined_state:
                del quarantined_state[key]
                state_changed = True
        elif imported.status == "already-imported":
            result.present.append(folder)
            if key in quarantined_state:
                del quarantined_state[key]
                state_changed = True
        else:
            result.quarantined.append((folder, list(imported.errors)))
            quarantined_state[key] = {
                "folder": folder,
                "at": _utc_iso(),
                "reason": "; ".join(imported.errors) or "verification failed",
            }
            state_changed = True

    if state_changed and not dry_run:
        _write_state(root, {"quarantined": quarantined_state})

    if catalog and result.imported:
        try:
            result.catalog = build_catalogs(
                root, contracts_root=contracts_root, write=True
            )
        except (ValueError, OSError, RuntimeError) as exc:
            result.catalog_error = str(exc)

    if not dry_run and catalog and result.catalog_error is None:
        from . import layout
        from .site_document import auto_build_site
        from .skp_export import auto_export_registered

        for project_dir in sorted(
            layout.iter_project_dirs(root), key=lambda item: item.name
        ):
            outcome = auto_build_site(
                project_dir, contracts_root=contracts_root
            )
            if outcome.get("status") in ("built", "failed"):
                result.site_builds.append(outcome)
            export_batch = auto_export_registered(
                root, project_dir, contracts_root=contracts_root
            )
            if export_batch.get("exported") or export_batch.get("failed"):
                result.skp_exports.append(export_batch)

    return result


def watch_completed(
    *,
    interval: float = 15.0,
    max_interval: float = 120.0,
    max_cycles: int | None = None,
    on_event: Callable[[dict], None] | None = None,
    sleeper: Callable[[float], None] = time.sleep,
    **pull_kwargs,
) -> int:
    """Poll the Pi forever (or ``max_cycles`` times), backing off when it is away.

    Returns the number of completed cycles. Connection failures do not stop the
    loop: sessions stay safe on the Pi and are imported when it answers again.
    """

    delay = interval
    cycles = 0

    while True:
        event: dict = {"at": _utc_iso()}
        try:
            result = pull_completed(**pull_kwargs)
        except PullError as exc:
            event.update({"status": "unreachable", "error": str(exc)})
            delay = min(max_interval, max(delay * 2, interval))
        else:
            event.update(
                {
                    "status": "ok",
                    "imported": result.imported,
                    "present": len(result.present),
                    "would_import": result.would_import,
                    "skipped_quarantined": [
                        folder for folder, _ in result.skipped_quarantined
                    ],
                    "quarantined": [folder for folder, _ in result.quarantined],
                    "errors": result.errors,
                    "catalog_error": result.catalog_error,
                    "site_builds": result.site_builds,
                    "skp_exports": result.skp_exports,
                }
            )
            delay = interval

        event["next_delay"] = delay
        cycles += 1
        if on_event is not None:
            on_event(event)
        if max_cycles is not None and cycles >= max_cycles:
            return cycles

        sleeper(delay)
