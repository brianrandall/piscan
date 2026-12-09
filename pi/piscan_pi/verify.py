"""Pi-side session verification.

The Pi must be able to answer "is this session sound?" without the Mac package,
so this mirrors the Mac verifier's rules in compact form:

* ``metadata.json`` is present and validates against ``contracts/``
* ``status == "complete"`` and ``COMPLETE`` exists
* no symlinks anywhere in the session
* ``manifest.sha256`` is sorted, has no self-reference, and covers exactly the
  immutable files on disk (mutable notes/attachments/COMPLETE excluded)
* every manifest entry hashes correctly
* every ``raw_files[]`` entry exists, matches its size, and agrees with the
  manifest (three-way cross-check)

The Mac still does the authoritative check on import; this is a pre-flight so a
bad session is caught before it is handed to the Mac.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import contract

MANIFEST_NAME = "manifest.sha256"
COMPLETE_NAME = "COMPLETE"
MUTABLE_FILES = {MANIFEST_NAME, COMPLETE_NAME, "notes.md"}
IGNORED_BASENAMES = {".DS_Store"}
IGNORED_PREFIXES = ("__MACOSX/",)
CHUNK = 1024 * 1024

_LINE = re.compile(r"^(?P<digest>[0-9a-f]{64}) {1,2}(?P<path>\S.*)$")


@dataclass
class Check:
    path: Path
    metadata: dict | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    files_checked: int = 0
    bytes_checked: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def session_id(self) -> str | None:
        if self.metadata is None:
            return None
        value = self.metadata.get("session_id")
        return value if isinstance(value, str) else None

    def as_dict(self) -> dict:
        return {
            "path": str(self.path),
            "ok": self.ok,
            "session_id": self.session_id,
            "files_checked": self.files_checked,
            "bytes_checked": self.bytes_checked,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _is_ignored(relative: str) -> bool:
    if relative.startswith(IGNORED_PREFIXES):
        return True
    name = relative.rsplit("/", 1)[-1]
    return name in IGNORED_BASENAMES or name.startswith("._")


def _is_mutable(relative: str) -> bool:
    return relative in MUTABLE_FILES or relative.startswith("attachments/")


def _unsafe(relative: str) -> bool:
    if not relative or relative.startswith("/") or "\\" in relative or "\0" in relative:
        return True
    return any(part in ("..", "") for part in relative.split("/"))


def _walk(root: Path) -> tuple[list[str], list[str]]:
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


def _read_manifest(path: Path, result: Check) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        result.errors.append(f"{MANIFEST_NAME}: cannot read: {exc}")
        return {}

    entries: dict[str, str] = {}
    order: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        match = _LINE.match(line)
        if match is None:
            result.errors.append(f"{MANIFEST_NAME} line {number}: malformed entry")
            continue
        relative = match.group("path")
        if _unsafe(relative):
            result.errors.append(f"{MANIFEST_NAME} line {number}: unsafe path {relative!r}")
            continue
        if relative in entries:
            result.errors.append(f"{MANIFEST_NAME} line {number}: duplicate {relative!r}")
            continue
        entries[relative] = match.group("digest")
        order.append(relative)

    if order != sorted(order):
        result.errors.append(f"{MANIFEST_NAME}: entries must be sorted by path")
    if MANIFEST_NAME in entries:
        result.errors.append(f"{MANIFEST_NAME} must not reference itself")
    return entries


def verify_session(
    session: str | os.PathLike[str],
    *,
    contracts_root: str | os.PathLike[str] | None = None,
) -> Check:
    directory = Path(session).expanduser().resolve()
    result = Check(path=directory)

    if not directory.is_dir():
        result.errors.append(f"session directory not found: {directory}")
        return result

    metadata_path = directory / "metadata.json"
    if not metadata_path.is_file():
        result.errors.append("metadata.json is missing")
        metadata = None
    else:
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            result.errors.append(f"metadata.json cannot be read: {exc}")
            metadata = None
    result.metadata = metadata if isinstance(metadata, dict) else None

    if result.metadata is not None:
        for error in contract.validate("metadata", result.metadata, contracts_root):
            result.errors.append(f"metadata.json schema: {error}")
        status = result.metadata.get("status")
        if status != "complete":
            result.errors.append(
                f"metadata.status is {status!r}; only 'complete' sessions can be verified"
            )
        session_id = result.metadata.get("session_id")
        if isinstance(session_id, str):
            suffix = directory.name.rsplit("--", 1)[-1]
            if suffix != session_id[:8]:
                result.warnings.append(
                    f"folder suffix {suffix!r} does not match session_id[:8] {session_id[:8]!r}"
                )

    if not (directory / COMPLETE_NAME).is_file():
        result.errors.append("session is not finalized: COMPLETE marker is missing")

    files, symlinks = _walk(directory)
    for relative in symlinks:
        result.errors.append(f"symlink not allowed in a session: {relative}")

    manifest: dict[str, str] = {}
    manifest_path = directory / MANIFEST_NAME
    if not manifest_path.is_file():
        result.errors.append(f"{MANIFEST_NAME} is missing")
    else:
        manifest = _read_manifest(manifest_path, result)

    expected = {
        relative
        for relative in files
        if not _is_ignored(relative) and not _is_mutable(relative)
    }
    for relative in sorted(expected - set(manifest)):
        result.errors.append(f"immutable file not covered by manifest: {relative}")
    for relative in sorted(set(manifest) - expected):
        result.errors.append(f"manifest lists a file that is absent or mutable: {relative}")

    for relative, digest in sorted(manifest.items()):
        if relative not in expected:
            continue
        target = directory / relative
        try:
            actual = _sha256_file(target)
            result.files_checked += 1
            result.bytes_checked += target.stat().st_size
        except OSError as exc:
            result.errors.append(f"cannot hash {relative}: {exc}")
            continue
        if actual != digest:
            result.errors.append(f"hash mismatch for {relative}")

    if result.metadata is not None:
        _check_raw_files(directory, result.metadata, manifest, result)

    return result


def _check_raw_files(directory: Path, metadata: dict, manifest: dict, result: Check) -> None:
    raw_files = metadata.get("raw_files")
    if not isinstance(raw_files, list):
        return

    declared: set[str] = set()
    for index, item in enumerate(raw_files):
        if not isinstance(item, dict):
            continue
        relative = item.get("path")
        if not isinstance(relative, str):
            continue
        label = f"raw_files[{index}]"
        if _unsafe(relative):
            result.errors.append(f"{label}.path is unsafe: {relative!r}")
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
            if _sha256_file(target) != digest:
                result.errors.append(f"{label}.sha256 does not match {relative}")
            if relative in manifest and manifest[relative] != digest:
                result.errors.append(f"{relative} hash differs between metadata and {MANIFEST_NAME}")
            elif relative not in manifest:
                result.errors.append(f"{relative} is declared in metadata but missing from {MANIFEST_NAME}")

    raw_root = directory / "raw"
    if raw_root.is_dir():
        raw_files_on_disk, _ = _walk(raw_root)
        for relative in (f"raw/{name}" for name in raw_files_on_disk):
            if relative not in declared:
                result.errors.append(f"raw file not declared in metadata.raw_files: {relative}")
