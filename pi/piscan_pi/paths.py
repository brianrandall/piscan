"""Small path helpers shared by the Pi recorder."""

from __future__ import annotations

import re
import unicodedata

RESERVED_STEMS = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

_SLUG_SEPARATORS = re.compile(r"[^a-z0-9]+")


def slugify(name: str, *, max_length: int = 80) -> str:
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
