"""Import finalized sessions into the Mac data root.

Flow (all Mac-initiated, never destructive on the source):

1. Copy/rsync the session into ``<data-root>/.incoming/<temp>``.
2. Verify it (schema, COMPLETE, manifest, raw-file hashes).
3. On failure move it to ``<data-root>/.quarantine/`` with a REPORT.txt and
   never let it look like a valid scan.
4. On success promote atomically to ``<data-root>/scans/<slug>--<uuid8>``.
   An identical re-import is a no-op; a conflicting destination is quarantined.
"""

from __future__ import annotations

import datetime as _datetime
import os
import shlex
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import layout
from .paths import check_relative_posix, slugify
from .session import Verification, verify_session


class ImportFailure(RuntimeError):
    """Raised when a session cannot be imported; details live in the result."""


@dataclass
class ImportResult:
    status: str  # imported | already-imported | quarantined
    destination: Path | None = None
    quarantine: Path | None = None
    staging: Path | None = None
    session_id: str | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status in ("imported", "already-imported")


def _utc_stamp() -> str:
    return _datetime.datetime.now(_datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def prepare_data_root(data_root: str | os.PathLike[str]) -> Path:
    root = Path(data_root).expanduser().resolve()
    for name in (layout.PROJECTS_DIR, ".incoming", ".quarantine"):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def _quarantine(
    data_root: Path,
    staging: Path,
    label: str,
    errors: list[str],
    *,
    notes: str = "",
) -> Path:
    target = data_root / ".quarantine" / f"{slugify(label)}-{_utc_stamp()}"
    attempt = 1
    while target.exists():
        target = data_root / ".quarantine" / f"{slugify(label)}-{_utc_stamp()}-{attempt}"
        attempt += 1

    os.replace(staging, target)
    report = [
        "piScan quarantine report",
        f"quarantined_utc: {_datetime.datetime.now(_datetime.timezone.utc).isoformat()}",
        f"origin: {staging}",
        f"reason: import verification failed",
    ]
    if notes:
        report.append(f"notes: {notes}")
    report.append("")
    report.extend(f"ERROR: {message}" for message in errors)
    (target / "REPORT.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    return target


def _remote_has_complete(host: str, remote_root: str, scan: str, ssh_bin: str) -> bool:
    remote_scan = f"{remote_root.rstrip('/')}/scans/{scan}"
    command = f"test -f {shlex.quote(remote_scan)}/COMPLETE"
    completed = subprocess.run(
        [ssh_bin, "-o", "BatchMode=yes", host, command],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 255:
        detail = completed.stderr.strip().splitlines()
        reason = detail[-1] if detail else "connection failed"
        raise ConnectionError(f"ssh to {host} failed: {reason}")
    return completed.returncode == 0


def _run_rsync(host: str, remote_root: str, scan: str, staging: Path, rsync_bin: str, ssh_bin: str) -> None:
    source = f"{host}:{remote_root.rstrip('/')}/scans/{scan}/"
    command = [
        rsync_bin,
        "-a",
        "--protect-args",
        "--no-owner",
        "--no-group",
        "-e",
        ssh_bin,
        source,
        f"{staging}{os.sep}",
    ]
    subprocess.run(command, check=True, capture_output=True, text=True)


def import_session(
    *,
    data_root: str | os.PathLike[str],
    session: str | os.PathLike[str] | None = None,
    host: str | None = None,
    remote_root: str | None = None,
    scan: str | None = None,
    rsync_bin: str = "rsync",
    ssh_bin: str = "ssh",
    contracts_root: str | os.PathLike[str] | None = None,
) -> ImportResult:
    root = prepare_data_root(data_root)

    local_mode = session is not None
    remote_mode = host is not None or remote_root is not None or scan is not None
    if local_mode and remote_mode:
        raise ValueError("choose either --session or --host/--remote-root/--scan")
    if not local_mode and not (host and remote_root and scan):
        raise ValueError("provide --session, or all of --host, --remote-root and --scan")

    if local_mode:
        source = Path(session).expanduser().resolve()
        if not source.is_dir():
            raise ValueError(f"session directory not found: {source}")
        label = source.name
        staging = Path(tempfile.mkdtemp(prefix="local-", dir=root / ".incoming"))
        shutil.copytree(source, staging, dirs_exist_ok=True, symlinks=True)
    else:
        assert host is not None and remote_root is not None and scan is not None
        check_relative_posix(scan, label="--scan")
        if "/" in scan:
            raise ValueError("--scan must be a plain folder name")
        label = scan
        if not _remote_has_complete(host, remote_root, scan, ssh_bin):
            raise ValueError(
                f"remote session is missing COMPLETE: {remote_root.rstrip('/')}/scans/{scan}"
            )
        staging = Path(tempfile.mkdtemp(prefix="remote-", dir=root / ".incoming"))
        try:
            _run_rsync(host, remote_root, scan, staging, rsync_bin, ssh_bin)
        except subprocess.CalledProcessError as exc:
            quarantine = _quarantine(
                root,
                staging,
                label,
                [f"rsync failed with exit code {exc.returncode}; partial transfer quarantined"],
            )
            return ImportResult(
                status="quarantined",
                quarantine=quarantine,
                errors=[f"rsync failed with exit code {exc.returncode}"],
            )

    verification: Verification = verify_session(staging, contracts_root=contracts_root)
    if not verification.ok:
        quarantine = _quarantine(root, staging, label, verification.errors)
        return ImportResult(
            status="quarantined",
            quarantine=quarantine,
            session_id=verification.session_id,
            errors=list(verification.errors),
        )

    assert verification.metadata is not None
    session_id = verification.session_id
    if session_id is None:
        # Unreachable after schema validation, but keep the failure loud.
        raise ImportFailure("verified session has no session_id")

    name = str(verification.metadata.get("name") or label)
    site_id = str(verification.metadata.get("site_id") or "")

    # A session is imported once, wherever its project happens to live now.
    existing_path = layout.find_session(root, session_id)
    if existing_path is not None:
        existing = verify_session(existing_path, contracts_root=contracts_root)
        if (
            existing.ok
            and existing.session_id == session_id
            and existing.fingerprint is not None
            and existing.fingerprint == verification.fingerprint
        ):
            shutil.rmtree(staging)  # our own temporary copy
            return ImportResult(
                status="already-imported",
                destination=existing_path,
                session_id=session_id,
            )

        quarantine = _quarantine(
            root,
            staging,
            label,
            [
                f"a session with this id already exists and is not identical: {existing_path}",
                *existing.errors,
            ],
        )
        return ImportResult(
            status="quarantined",
            destination=existing_path,
            quarantine=quarantine,
            session_id=session_id,
        )

    project_dir = (
        layout.project_for_site(root, site_id)
        if site_id
        else None
    )
    if project_dir is None:
        project_dir = (
            root
            / layout.PROJECTS_DIR
            / layout.project_dir_name(name, site_id or session_id)
        )
    destination = project_dir / layout.SCANS_SUBDIR / layout.session_folder_name(
        name, session_id
    )

    if destination.exists():
        quarantine = _quarantine(
            root,
            staging,
            label,
            [f"destination already exists: {destination}"],
        )
        return ImportResult(
            status="quarantined",
            destination=destination,
            quarantine=quarantine,
            session_id=session_id,
        )

    destination.parent.mkdir(parents=True, exist_ok=True)
    layout.ensure_inbox(project_dir)
    os.replace(staging, destination)
    return ImportResult(
        status="imported",
        destination=destination,
        session_id=session_id,
    )
