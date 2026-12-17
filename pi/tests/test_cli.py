from __future__ import annotations

import json
import subprocess
from pathlib import Path

from piscan_pi.cli import main

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_record_json_output(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "record",
            "--data-root",
            str(tmp_path),
            "--name",
            "Avi Redwood - north face",
            "--frames",
            "3",
            "--points",
            "4",
            "--json",
        ]
    )
    assert code == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "complete"
    assert payload["frames"] == 3
    assert payload["points"] == 12
    assert payload["contract_errors"] == []
    assert Path(payload["path"]).is_dir()
    assert payload["relative_path"].startswith("scans/")


def test_record_human_output(tmp_path: Path, capsys) -> None:
    code = main(["record", "--data-root", str(tmp_path), "--name", "bench", "--frames", "1"])
    assert code == 0
    out = capsys.readouterr().out
    assert "RECORDED" in out
    assert "frames=1" in out


def test_record_reuses_site_id(tmp_path: Path) -> None:
    site = "d4e5f6a7-4444-4444-8444-444444444444"
    assert main(
        ["record", "--data-root", str(tmp_path), "--name", "one", "--site-id", site, "--frames", "1"]
    ) == 0
    assert main(
        ["record", "--data-root", str(tmp_path), "--name", "two", "--site-id", site, "--frames", "1"]
    ) == 0

    created = sorted((tmp_path / "scans").iterdir())
    assert len(created) == 2
    for folder in created:
        metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        assert metadata["site_id"] == site


def test_record_rejects_zero_frames(tmp_path: Path, capsys) -> None:
    assert main(
        ["record", "--data-root", str(tmp_path), "--name", "x", "--frames", "0"]
    ) == 2
    assert "frames must be >= 1" in capsys.readouterr().err


def test_list_completed_script_sees_the_recorded_session(tmp_path: Path) -> None:
    assert main(["record", "--data-root", str(tmp_path), "--name", "listed", "--frames", "2"]) == 0

    script = REPO_ROOT / "pi" / "scripts" / "list-completed.py"
    result = subprocess.run(
        ["python3", str(script), "--data-root", str(tmp_path), "--complete", "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    listed = json.loads(result.stdout)
    assert len(listed["sessions"]) == 1
    assert listed["sessions"][0]["status"] == "complete"
    assert listed["sessions"][0]["complete_marker"] is True


def test_capture_cli_stops_after_duration(tmp_path: Path, capsys) -> None:
    code = main(
        [
            "capture",
            "--data-root",
            str(tmp_path),
            "--name",
            "Avi Redwood - cli capture",
            "--frames",
            "200",
            "--points",
            "5",
            "--rate",
            "100",
            "--duration",
            "0.4",
            "--json",
        ]
    )
    assert code == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["state"] == "complete"
    assert 0 < payload["frames"] < 200
    assert payload["promoted"]
    assert payload["source_details"]["kind"] == "synthetic"


def test_capture_cli_rejects_replay_without_a_source(tmp_path: Path, capsys) -> None:
    assert main(
        [
            "capture",
            "--data-root",
            str(tmp_path),
            "--name",
            "x",
            "--source",
            "replay",
        ]
    ) == 2
    assert "replay-from" in capsys.readouterr().err


def test_decode_cli_reports_a_missing_packet_log(tmp_path: Path, capsys) -> None:
    session = tmp_path / "empty--12345678"
    session.mkdir()
    assert main(["decode", "--data-root", str(tmp_path), str(session)]) == 1
    assert "packets.bin" in capsys.readouterr().err


def test_record_refuses_to_mislabel_synthetic_as_live(tmp_path: Path, capsys) -> None:
    assert main(
        ["record", "--data-root", str(tmp_path), "--name", "x", "--source", "live"]
    ) == 2
    assert "capture --source live" in capsys.readouterr().err
    assert not (tmp_path / "scans").exists()


def test_serve_passes_configured_sensor_to_api(tmp_path: Path, monkeypatch, capsys) -> None:
    config = tmp_path / "config.toml"
    data_root = tmp_path / "data"
    (data_root / "scans").mkdir(parents=True)
    config.write_text(
        f'''[paths]\ndata_root = "{data_root}"\n\n[sensor]\n'''
        '''sensor_ip = "192.168.1.62"\nhost_ip = "192.168.1.2"\n'''
        '''sensor_port = 6101\nhost_port = 6201\n\n[recording]\nsource = "live"\n''',
        encoding="utf-8",
    )
    monkeypatch.setenv("PISCAN_CONFIG", str(config))
    captured = {}

    class FakeServer:
        server_address = ("127.0.0.1", 8787)
        capture_manager = None

        def serve_forever(self):
            pass

        def server_close(self):
            pass

    def fake_make_server(*args, **kwargs):
        captured.update(kwargs)
        return FakeServer()

    monkeypatch.setattr("piscan_pi.api.make_server", fake_make_server)

    assert main(["serve"]) == 0
    assert captured["source"] == "live"
    assert captured["sensor"]["sensor_ip"] == "192.168.1.62"
    assert captured["sensor"]["host_ip"] == "192.168.1.2"
    assert captured["sensor"]["host_port"] == 6201
    capsys.readouterr()
