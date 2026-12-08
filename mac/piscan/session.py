"""Verification of a finalized scan session against the v1 contract.

A session is only importable when *all* of these hold:

* ``COMPLETE`` exists and ``metadata.status == "complete"``.
* ``metadata.json`` validates against ``metadata.schema.json``.
* ``manifest.sha256`` is well formed, sorted and covers exactly the immutable
  files on disk (mutable notes/attachments/COMPLETE excluded).
* Every manifest entry exists and hashes to the recorded digest.
* Every ``raw_files[]`` entry exists, matches its declared size and hash, and
  is also covered by the manifest (three-way cross-check).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import contracts
from .manifest import MANIFEST_NAME, ManifestError, read as read_manifest
from .paths import UnsafePath, check_relative_posix, resolve_within

MUTABLE_FILES = {"notes.md", "COMPLETE", MANIFEST_NAME}
IGNORED_BASENAMES = {".DS_Store"}
IGNORED_PREFIXES = ("__MACOSX/",)
CHUNK_SIZE = 1024 * 1024


@dataclass
class Verification:
    session_dir: Path
    metadata: dict | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files_checked: int = 0
    bytes_checked: int = 0
    fingerprint: str | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def session_id(self) -> str | None:
        if self.metadata is None:
            return None
        value = self.metadata.get("session_id")
        return value if isinstance(value, str) else None


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def manifest_fingerprint(manifest) -> str:
    """Stable identity of the immutable capture content of a session."""

    digest = hashlib.sha256()
    for entry in manifest.entries:
        digest.update(f"{entry.digest}  {entry.path}\n".encode("utf-8"))
    return digest.hexdigest()


def _is_ignored(relative: str) -> bool:
    if relative.startswith(IGNORED_PREFIXES):
        return True
    name = relative.rsplit("/", 1)[-1]
    return name in IGNORED_BASENAMES or name.startswith("._")


def _is_mutable(relative: str) -> bool:
    if relative in MUTABLE_FILES:
        return True
    return relative.startswith("attachments/")


def _walk(root: Path) -> tuple[list[str], list[str]]:
    """Return (relative file paths, relative symlink paths) with POSIX separators."""

    files: list[str] = []
    symlinks: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in list(dirnames):
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                symlinks.append(Path(os.path.relpath(full, root)).as_posix())
                dirnames.remove(name)
        for name in filenames:
            full = os.path.join(dirpath, name)
            relative = Path(os.path.relpath(full, root)).as_posix()
            if os.path.islink(full):
                symlinks.append(relative)
            else:
                files.append(relative)

    return sorted(files), sorted(symlinks)


def _load_metadata(session_dir: Path, errors: list[str]) -> dict | None:
    path = session_dir / "metadata.json"
    if not path.is_file():
        errors.append("metadata.json is missing")
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"metadata.json cannot be read: {exc}")
        return None
    if not isinstance(document, dict):
        errors.append("metadata.json must be a JSON object")
        return None
    return document


def verify_session(
    session_dir: str | os.PathLike[str],
    *,
    contracts_root: str | os.PathLike[str] | None = None,
) -> Verification:
    directory = Path(session_dir).expanduser().resolve()
    result = Verification(session_dir=directory)

    if not directory.is_dir():
        result.errors.append(f"session directory not found: {directory}")
        return result

    metadata = _load_metadata(directory, result.errors)
    result.metadata = metadata

    if metadata is not None:
        for error in contracts.validate("metadata", metadata, contracts_root):
            result.errors.append(f"metadata.json schema: {error}")

        status = metadata.get("status")
        if status != "complete":
            result.errors.append(
                f"metadata.status is {status!r}; only 'complete' sessions can be verified"
            )

        version = contracts.schema_version(contracts_root)
        declared = metadata.get("schema_version")
        if declared != version:
            result.errors.append(
                f"metadata.schema_version is {declared!r}; contract expects {version}"
            )

    if not (directory / "COMPLETE").is_file():
        result.errors.append("session is not finalized: COMPLETE marker is missing")

    files, symlinks = _walk(directory)
    for relative in symlinks:
        result.errors.append(f"symlink not allowed in a session: {relative}")

    if metadata is not None:
        session_id = metadata.get("session_id")
        if isinstance(session_id, str):
            suffix = directory.name.rsplit("--", 1)[-1]
            if suffix != session_id[:8]:
                result.warnings.append(
                    f"folder suffix {suffix!r} does not match session_id[:8] "
                    f"({session_id[:8]!r}); identity comes from metadata, not the name"
                )

    manifest_path = directory / MANIFEST_NAME
    manifest = None
    if not manifest_path.is_file():
        result.errors.append(f"{MANIFEST_NAME} is missing")
    else:
        try:
            manifest = read_manifest(manifest_path)
        except ManifestError as exc:
            result.errors.append(f"{MANIFEST_NAME}: {exc}")

    if manifest is not None:
        result.fingerprint = manifest_fingerprint(manifest)

    expected = {
        relative
        for relative in files
        if not _is_ignored(relative) and not _is_mutable(relative)
    }

    if manifest is not None:
        declared_paths = set(manifest.paths)
        for relative in sorted(expected - declared_paths):
            result.errors.append(f"immutable file not covered by manifest: {relative}")
        for relative in sorted(declared_paths - expected):
            result.errors.append(
                f"manifest lists a file that is absent or mutable: {relative}"
            )

        for entry in manifest.entries:
            try:
                target = resolve_within(
                    directory, entry.path, label="manifest path", must_exist=True
                )
            except (UnsafePath, FileNotFoundError) as exc:
                result.errors.append(str(exc))
                continue

            actual = sha256_file(target)
            result.files_checked += 1
            result.bytes_checked += target.stat().st_size
            if actual != entry.digest:
                result.errors.append(
                    f"hash mismatch for {entry.path}: expected {entry.digest}, got {actual}"
                )

    if metadata is not None:
        _check_raw_files(directory, metadata, manifest, result)

    return result


def _check_raw_files(directory, metadata, manifest, result: Verification) -> None:
    raw_files = metadata.get("raw_files")
    if not isinstance(raw_files, list):
        return  # schema validation already reported this

    declared: set[str] = set()

    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            continue  # schema validation already reported this

        relative = item.get("path")
        label = f"raw_files[{index}]"
        if not isinstance(relative, str):
            continue

        try:
            check_relative_posix(relative, label=f"{label}.path")
        except UnsafePath as exc:
            result.errors.append(str(exc))
            continue

        declared.add(relative)
        target = directory / relative
        if not target.is_file():
            result.errors.append(f"{label} file is missing: {relative}")
            continue

        size = target.stat().st_size
        if item.get("bytes") != size:
            result.errors.append(
                f"{label}.bytes is {item.get('bytes')!r} but {relative} is {size} bytes"
            )

        digest = item.get("sha256")
        if isinstance(digest, str):
            actual = sha256_file(target)
            if actual != digest:
                result.errors.append(
                    f"{label}.sha256 does not match {relative}: expected {digest}, got {actual}"
                )
            if manifest is not None:
                manifest_digest = manifest.digest_for(relative)
                if manifest_digest is None:
                    result.errors.append(
                        f"{relative} is declared in metadata but missing from {MANIFEST_NAME}"
                    )
                elif manifest_digest != digest:
                    result.errors.append(
                        f"{relative} hash differs between metadata and {MANIFEST_NAME}"
                    )

    for relative in _raw_directory_files(directory):
        if relative not in declared:
            result.errors.append(
                f"raw file not declared in metadata.raw_files: {relative}"
            )


def _raw_directory_files(directory: Path) -> list[str]:
    raw_root = directory / "raw"
    if not raw_root.is_dir():
        return []
    files, _ = _walk(raw_root)
    return [f"raw/{relative}" for relative in files if not _is_ignored(relative)]
