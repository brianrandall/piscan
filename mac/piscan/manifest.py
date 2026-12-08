"""Manifest (``manifest.sha256``) parsing and validation.

The format is the conventional ``sha256sum`` / ``shasum -a 256`` output:
``<64 lowercase hex><space><space><relative path>``, sorted by path, with no
self-reference and no mutable files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .paths import UnsafePath, check_relative_posix

MANIFEST_NAME = "manifest.sha256"

_LINE = re.compile(r"^(?P<digest>[0-9a-f]{64}) {1,2}(?P<path>\S.*)$")


class ManifestError(ValueError):
    """Raised when a manifest is malformed or violates the contract."""


@dataclass(frozen=True)
class ManifestEntry:
    digest: str
    path: str


@dataclass(frozen=True)
class Manifest:
    entries: tuple[ManifestEntry, ...]

    @property
    def paths(self) -> tuple[str, ...]:
        return tuple(entry.path for entry in self.entries)

    def digest_for(self, path: str) -> str | None:
        for entry in self.entries:
            if entry.path == path:
                return entry.digest
        return None


def parse_text(text: str) -> Manifest:
    entries: list[ManifestEntry] = []
    seen: set[str] = set()

    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue

        match = _LINE.match(line)
        if match is None:
            raise ManifestError(
                f"line {line_number}: expected '<sha256>  <relative path>'"
            )

        path = match.group("path")
        if path != path.rstrip():
            raise ManifestError(f"line {line_number}: path has trailing whitespace")

        try:
            check_relative_posix(path, label=f"line {line_number} path")
        except UnsafePath as exc:
            raise ManifestError(str(exc)) from exc

        if path in seen:
            raise ManifestError(f"line {line_number}: duplicate entry for {path!r}")
        seen.add(path)

        entries.append(ManifestEntry(digest=match.group("digest"), path=path))

    paths = [entry.path for entry in entries]
    if paths != sorted(paths):
        raise ManifestError("entries must be sorted by path (byte order, LC_ALL=C)")
    if MANIFEST_NAME in seen:
        raise ManifestError(f"{MANIFEST_NAME} must not reference itself")

    return Manifest(entries=tuple(entries))


def read(path: str | Path) -> Manifest:
    manifest_path = Path(path)
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ManifestError(f"{manifest_path.name} is not valid UTF-8") from exc
    return parse_text(text)


def render(entries: dict[str, str]) -> str:
    """Render a manifest deterministically (used by tests and future tooling)."""

    lines = [f"{digest}  {path}" for path, digest in sorted(entries.items())]
    return "\n".join(lines) + ("\n" if lines else "")
