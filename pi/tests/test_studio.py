from __future__ import annotations

from pathlib import Path

from piscan_pi import studio


def test_studio_builds_parser_defaults() -> None:
    args = studio.build_parser().parse_args(["--data-root", "/tmp/mirror", "--kiosk", "--read-only"])
    assert args.data_root == Path("/tmp/mirror")
    assert args.port == 5199
    assert args.kiosk is True
    assert args.read_only is True
    assert args.capture_url == "http://127.0.0.1:8787/"


def test_studio_rejects_missing_data_root(tmp_path: Path, capsys) -> None:
    code = studio.main(["--data-root", str(tmp_path / "missing"), "--kiosk"])
    assert code == 2
    assert "data root not found" in capsys.readouterr().err
