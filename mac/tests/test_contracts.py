from __future__ import annotations

import copy
import json

from piscan import contracts

from conftest import FIXTURE, SITE_FIXTURE


def load(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_fixture_metadata_validates() -> None:
    assert contracts.validate("metadata", load(FIXTURE / "metadata.json")) == []


def test_sample_site_validates() -> None:
    assert contracts.validate("site", load(SITE_FIXTURE)) == []


def test_schema_version_is_one() -> None:
    assert contracts.schema_version() == 1


def test_rejects_non_uuid_session_id() -> None:
    metadata = load(FIXTURE / "metadata.json")
    metadata["session_id"] = "not-a-uuid"
    errors = contracts.validate("metadata", metadata)
    assert any("session_id" in error for error in errors)


def test_rejects_naive_timestamp() -> None:
    metadata = load(FIXTURE / "metadata.json")
    metadata["created_utc"] = "2026-12-01T20:00:00"
    errors = contracts.validate("metadata", metadata)
    assert any("created_utc" in error for error in errors)


def test_rejects_unknown_properties() -> None:
    metadata = load(FIXTURE / "metadata.json")
    metadata["made_up"] = True
    errors = contracts.validate("metadata", metadata)
    assert any("Additional properties" in error for error in errors)


def test_rejects_bad_units() -> None:
    metadata = copy.deepcopy(load(FIXTURE / "metadata.json"))
    metadata["units"] = "ft"
    errors = contracts.validate("metadata", metadata)
    assert any("units" in error for error in errors)
