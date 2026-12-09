"""Load the shared v1 JSON Schemas in ``contracts/`` (Pi side).

We do not import the Mac package: the Pi must be able to validate what it
writes with only ``jsonschema`` installed.
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import uuid as _uuid
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

SCHEMA_FILES = {"metadata": "metadata.schema.json", "site": "site.schema.json"}

_schema_cache: dict[str, dict] = {}


class ContractError(ValueError):
    """Raised when the contract is missing or invalid."""


def repository_root() -> Path:
    # pi/piscan_pi/contract.py -> pi/piscan_pi -> pi -> repo
    return Path(__file__).resolve().parents[2]


def contracts_dir(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit is not None:
        candidates = [Path(explicit)]
    elif os.environ.get("PISCAN_CONTRACTS"):
        candidates = [Path(os.environ["PISCAN_CONTRACTS"])]
    else:
        candidates = [repository_root() / "contracts", Path.cwd() / "contracts"]

    for candidate in candidates:
        candidate = candidate.expanduser().resolve()
        if (candidate / "schema_version.txt").is_file():
            return candidate
    raise ContractError("contracts/ not found; set PISCAN_CONTRACTS")


def schema_version(explicit: str | os.PathLike[str] | None = None) -> int:
    try:
        return int((contracts_dir(explicit) / "schema_version.txt").read_text().strip())
    except (OSError, ValueError) as exc:
        raise ContractError(f"invalid schema_version.txt: {exc}") from exc


def _check_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return True
    if str(_uuid.UUID(value)) != value.lower():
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


def _validator(name: str, explicit: str | os.PathLike[str] | None) -> Draft202012Validator:
    directory = contracts_dir(explicit)
    key = f"{directory}:{name}"
    schema = _schema_cache.get(key)
    if schema is None:
        if name not in SCHEMA_FILES:
            raise ContractError(f"unknown schema {name!r}")
        path = directory / SCHEMA_FILES[name]
        try:
            schema = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ContractError(f"cannot load {path}: {exc}") from exc
        _schema_cache[key] = schema
    return Draft202012Validator(schema, format_checker=format_checker())


def validate(
    name: str,
    document: object,
    explicit: str | os.PathLike[str] | None = None,
) -> list[str]:
    errors = sorted(
        _validator(name, explicit).iter_errors(document),
        key=lambda error: [str(part) for part in error.absolute_path],
    )
    messages = []
    for error in errors:
        location = "/".join(str(part) for part in error.absolute_path) or "<root>"
        messages.append(f"{location}: {error.message}")
    return messages
