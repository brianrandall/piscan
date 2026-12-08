from __future__ import annotations

import pytest

from piscan.paths import UnsafePath, check_relative_posix, resolve_within, slugify


@pytest.mark.parametrize(
    "value",
    [
        "",
        "/absolute/path",
        "../escape",
        "a/../b",
        "a//b",
        "./a",
        "a\\b",
        "C:/windows",
        "nul\x00byte",
    ],
)
def test_rejects_unsafe_paths(value: str) -> None:
    with pytest.raises(UnsafePath):
        check_relative_posix(value)


@pytest.mark.parametrize(
    "value",
    ["metadata.json", "raw/scan.bin", "attachments/photo 1.jpg"],
)
def test_accepts_relative_paths(value: str) -> None:
    assert check_relative_posix(value) == value


def test_resolve_within_rejects_escape(tmp_path) -> None:
    with pytest.raises(UnsafePath):
        resolve_within(tmp_path, "../outside")

    target = resolve_within(tmp_path, "raw/scan.bin", must_exist=False)
    assert target == (tmp_path / "raw" / "scan.bin").resolve()


def test_resolve_within_requires_existing_when_requested(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        resolve_within(tmp_path, "missing.bin", must_exist=True)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Avi Redwood - initial", "avi_redwood_initial"),
        ("  Avi   Redwood!! ", "avi_redwood"),
        ("Café / north side", "cafe_north_side"),
        ("///", "scan"),
        ("CON", "con_scan"),
    ],
)
def test_slugify(name: str, expected: str) -> None:
    assert slugify(name) == expected


def test_slugify_truncates_and_never_ends_with_separator() -> None:
    slug = slugify("x" * 200)
    assert len(slug) == 80
    assert not slug.endswith("_")
