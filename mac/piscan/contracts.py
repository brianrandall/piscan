"""Loading and validating the shared JSON Schemas in ``contracts/``.

The schemas use ``format: uuid`` and ``format: date-time``. Stock jsonschema
only enforces formats that have a checker installed, so we register strict
checkers ourselves (canonical UUID; timezone-aware RFC 3339 timestamps).
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import uuid as _uuid
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA_FILES = {
    "metadata": "metadata.schema.json",
    "project": "project.schema.json",
    "site_geometry": "site-geometry.schema.json",
    "scene": "scene.schema.json",
    "transforms": "transforms.schema.json",
    "measurements": "measurements.schema.json",
    # Reserved descriptor for non-LiDAR external datasets (drone photos,
    # photogrammetry, splats, orthophotos/DEMs). Not written by an importer yet.
    "external_dataset": "external-dataset.schema.json",
    # The Pi-side catalog schema, superseded by `project` on the Mac. Kept so
    # older snapshots still validate.
    "site": "site.schema.json",
}


class ContractError(ValueError):
    """Raised when the contract itself is missing or unusable."""


def repository_root() -> Path:
    # mac/piscan/contracts.py -> mac/piscan -> mac -> repo root
    return Path(__file__).resolve().parents[2]


def contracts_dir(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit is not None:
        candidates = [Path(explicit)]
    elif os.environ.get("PISCAN_CONTRACTS"):
        candidates = [Path(os.environ["PISCAN_CONTRACTS"])]
    else:
        candidates = [
            repository_root() / "contracts",
            Path.cwd() / "contracts",
        ]

    for candidate in candidates:
        candidate = candidate.expanduser().resolve()
        if (candidate / "schema_version.txt").is_file():
            return candidate

    raise ContractError(
        "contracts/ not found; pass --contracts or set PISCAN_CONTRACTS"
    )


def schema_version(explicit: str | os.PathLike[str] | None = None) -> int:
    path = contracts_dir(explicit) / "schema_version.txt"
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError) as exc:
        raise ContractError(f"invalid schema_version.txt: {exc}") from exc


def _check_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return True
    parsed = _uuid.UUID(value)  # raises ValueError if malformed
    if str(parsed) != value.lower():
        raise ValueError("must be a canonical lowercase UUID")
    return True


def _check_datetime(value: object) -> bool:
    if not isinstance(value, str):
        return True
    parsed = _datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return True


def format_checker() -> FormatChecker:
    checker = FormatChecker()
    checker.checks("uuid", raises=ValueError)(_check_uuid)
    checker.checks("date-time", raises=ValueError)(_check_datetime)
    return checker


@lru_cache(maxsize=None)
def _load_schema(path_str: str) -> dict:
    path = Path(path_str)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"cannot load schema {path}: {exc}") from exc


def load_schema(name: str, explicit_dir: str | os.PathLike[str] | None = None) -> dict:
    if name not in SCHEMA_FILES:
        raise ContractError(f"unknown schema {name!r}")
    path = contracts_dir(explicit_dir) / SCHEMA_FILES[name]
    return _load_schema(str(path))


def validator(
    name: str, explicit_dir: str | os.PathLike[str] | None = None
) -> Draft202012Validator:
    return Draft202012Validator(load_schema(name, explicit_dir), format_checker=format_checker())


def validate(
    name: str,
    document: object,
    explicit_dir: str | os.PathLike[str] | None = None,
) -> list[str]:
    """Return human-readable schema errors (empty list means valid)."""

    errors = sorted(
        validator(name, explicit_dir).iter_errors(document),
        key=lambda error: [str(part) for part in error.absolute_path],
    )
    messages = []
    for error in errors:
        location = "/".join(str(part) for part in error.absolute_path) or "<root>"
        messages.append(f"{location}: {error.message}")
    return messages
