"""Path safety for contract paths and filesystem slugs.

Every path that crosses the Pi/Mac boundary is a relative POSIX path that must
stay inside the configured data root. These helpers are deliberately strict:
a rejected path is a bug in the producer (or an attack), not something to
silently normalise away.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

RESERVED_STEMS = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:")
_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")


class UnsafePath(ValueError):
    """Raised when a path could escape the data root or is not portable."""


def check_relative_posix(value: str, *, label: str = "path") -> str:
    """Validate a contract path: relative, forward slashes, no traversal."""

    if not isinstance(value, str):
        raise UnsafePath(f"{label} must be a string, got {type(value).__name__}")
    if not value:
        raise UnsafePath(f"{label} must not be empty")
    if "\x00" in value:
        raise UnsafePath(f"{label} must not contain NUL")
    if value.startswith(("/", "\\")) or _WINDOWS_DRIVE.match(value):
        raise UnsafePath(f"{label} must be relative: {value!r}")
    if "\\" in value:
        raise UnsafePath(f"{label} must use forward slashes: {value!r}")

    for part in value.split("/"):
        if part in ("", ".", ".."):
            raise UnsafePath(f"{label} contains an unsafe segment: {value!r}")

    return value


def resolve_within(
    root: str | Path,
    relative: str,
    *,
    label: str = "path",
    must_exist: bool = False,
) -> Path:
    """Resolve ``relative`` under ``root``, refusing to leave the root."""

    check_relative_posix(relative, label=label)
    root_path = Path(root).resolve()
    target = (root_path / relative).resolve()

    try:
        target.relative_to(root_path)
    except ValueError as exc:
        raise UnsafePath(f"{label} escapes the data root: {relative!r}") from exc

    if must_exist and not target.exists():
        raise FileNotFoundError(f"{label} does not exist: {relative!r}")

    return target


def slugify(name: str, *, max_length: int = 80) -> str:
    """Turn a human-readable scan/site name into a safe folder slug.

    The contract stores the exact name in metadata; this slug is only a
    filesystem convenience and is always paired with a UUID suffix.
    """

    ascii_name = (
        unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    )
    slug = _SLUG_SEPARATORS.sub("_", ascii_name.lower()).strip("_")
    slug = slug[:max_length].strip("_")

    if not slug:
        slug = "scan"
    if slug in RESERVED_STEMS:
        slug = f"{slug}_scan"

    return slug
