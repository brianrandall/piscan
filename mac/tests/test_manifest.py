from __future__ import annotations

import pytest

from piscan.manifest import ManifestError, parse_text, render

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64


def test_parses_conventional_two_space_format() -> None:
    text = f"{DIGEST_A}  metadata.json\n{DIGEST_B}  raw/scan.bin\n"
    manifest = parse_text(text)
    assert manifest.paths == ("metadata.json", "raw/scan.bin")
    assert manifest.digest_for("raw/scan.bin") == DIGEST_B


def test_round_trips_through_render() -> None:
    text = render({"metadata.json": DIGEST_A, "raw/scan.bin": DIGEST_B})
    manifest = parse_text(text)
    assert manifest.paths == ("metadata.json", "raw/scan.bin")


def test_rejects_unsorted_entries() -> None:
    text = f"{DIGEST_B}  raw/scan.bin\n{DIGEST_A}  metadata.json\n"
    with pytest.raises(ManifestError, match="sorted"):
        parse_text(text)


def test_rejects_duplicate_entries() -> None:
    text = f"{DIGEST_A}  metadata.json\n{DIGEST_A}  metadata.json\n"
    with pytest.raises(ManifestError, match="duplicate"):
        parse_text(text)


def test_rejects_self_reference() -> None:
    text = f"{DIGEST_A}  manifest.sha256\n"
    with pytest.raises(ManifestError, match="itself"):
        parse_text(text)


@pytest.mark.parametrize(
    "line",
    [
        "not-a-digest  metadata.json",
        f"{DIGEST_A} /absolute/path",
        f"{DIGEST_A} ../escape",
        f"{DIGEST_A}  ",
        f"{DIGEST_A}   metadata.json  ",
    ],
)
def test_rejects_malformed_lines(line: str) -> None:
    with pytest.raises(ManifestError):
        parse_text(line + "\n")


def test_rejects_uppercase_digest() -> None:
    with pytest.raises(ManifestError):
        parse_text(f"{'A' * 64}  metadata.json\n")
