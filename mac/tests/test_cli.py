from __future__ import annotations

import json

import pytest

from piscan.cli import main

from conftest import FIXTURE


def test_verify_fixture_exits_zero(capsys) -> None:
    assert main(["verify", str(FIXTURE)]) == 0
    output = capsys.readouterr().out
    assert "OK" in output


def test_verify_json_is_machine_readable(capsys) -> None:
    assert main(["verify", str(FIXTURE), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["session_id"] == "a1b2c3d4-1111-4111-8111-111111111111"


def test_verify_failure_exits_one(tmp_path, capsys) -> None:
    broken = tmp_path / "broken"
    broken.mkdir()
    assert main(["verify", str(broken)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_import_and_catalog_via_cli(tmp_path, session_dir, capsys) -> None:
    data_root = tmp_path / "data"

    assert main(["import", "--data-root", str(data_root), "--session", str(session_dir)]) == 0
    assert "IMPORTED" in capsys.readouterr().out

    assert main(["catalog", "--data-root", str(data_root)]) == 0
    assert "revision=1" in capsys.readouterr().out


def test_import_reports_usage_error(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as excinfo:
        main(["import", "--data-root", str(tmp_path / "data")])
    assert excinfo.value.code == 2
    assert "required" in capsys.readouterr().err


def test_catalog_set_type_via_cli(tmp_path, session_dir, capsys) -> None:
    data_root = tmp_path / "data"
    assert main(["import", "--data-root", str(data_root), "--session", str(session_dir)]) == 0
    assert main(["catalog", "--data-root", str(data_root)]) == 0
    capsys.readouterr()

    assert (
        main(
            [
                "catalog",
                "--data-root",
                str(data_root),
                "--set-type",
                "synthetic=interior",
            ]
        )
        == 0
    )
    assert "scan_type=interior" in capsys.readouterr().out
    project_files = list((data_root / "projects").glob("*/project.json"))
    assert json.loads(project_files[0].read_text(encoding="utf-8"))["scan_type"] == "interior"
