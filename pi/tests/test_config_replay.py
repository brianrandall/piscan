from __future__ import annotations

import json
from pathlib import Path

import pytest

from piscan_pi import config as config_module
from piscan_pi.cli import main
from piscan_pi.replay import (
    DEFAULT_STEP_NS,
    ReplayError,
    record_replay,
    replay_frames,
    resolve_raw_path,
)
from piscan_pi.recorder import RAW_RELATIVE, iter_raw_frames, record_session
from piscan_pi.simulator import Frame, synthetic_frames

SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


def write_config(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return path


def source_session(tmp_path: Path, *, frames: int = 5, points: int = 6):
    data_root = tmp_path / "piscan-test-data"
    data_root.mkdir(exist_ok=True)
    return record_session(
        data_root,
        synthetic_frames(frames=frames, points_per_frame=points, rate_hz=10.0, seed=2),
        name="source scan",
        site_id=SITE_ID,
    )


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #


def test_defaults_when_no_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config_module, "repository_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PISCAN_CONFIG", raising=False)

    loaded = config_module.load()
    assert loaded.path is None
    assert loaded.data_root is None
    assert loaded.source == "synthetic"
    assert loaded.warnings() == []


def test_missing_env_config_is_an_error(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PISCAN_CONFIG", str(tmp_path / "missing.toml"))
    with pytest.raises(config_module.ConfigError):
        config_module.load()


def test_reads_data_root_and_source(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        """
[paths]
data_root = "/home/brain/piscan-test-data"

[recording]
source = "replay"

[api]
bind = "127.0.0.1"
port = 8787
""",
    )
    loaded = config_module.load(path)
    assert loaded.path == path.resolve()
    assert loaded.data_root == Path("/home/brain/piscan-test-data")
    assert loaded.source == "replay"
    assert loaded.warnings() == []


def test_env_var_is_used_when_no_explicit_path(tmp_path: Path, monkeypatch) -> None:
    path = write_config(tmp_path, '[paths]\ndata_root = "/tmp/piscan"\n')
    monkeypatch.setenv("PISCAN_CONFIG", str(path))
    loaded = config_module.load()
    assert loaded.data_root == Path("/tmp/piscan")


def test_missing_explicit_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(config_module.ConfigError):
        config_module.load(tmp_path / "nope.toml")


def test_bad_toml_is_reported(tmp_path: Path) -> None:
    path = write_config(tmp_path, "[paths\ndata_root = 3\n")
    with pytest.raises(config_module.ConfigError):
        config_module.load(path)


def test_non_loopback_api_bind_warns(tmp_path: Path) -> None:
    path = write_config(tmp_path, '[api]\nbind = "0.0.0.0"\nport = 8787\n')
    warnings = config_module.load(path).warnings()
    assert any("public listener" in warning for warning in warnings)


def test_bad_port_and_relative_root_warn(tmp_path: Path) -> None:
    path = write_config(
        tmp_path, '[paths]\ndata_root = "relative/path"\n[api]\nport = 99999\n'
    )
    warnings = config_module.load(path).warnings()
    assert any("api.port" in warning for warning in warnings)
    assert any("relative" in warning for warning in warnings)


def test_cli_config_command(tmp_path: Path, capsys) -> None:
    path = write_config(
        tmp_path, '[paths]\ndata_root = "/home/brain/piscan-test-data"\n[recording]\nsource = "synthetic"\n'
    )
    assert main(["--config", str(path), "config", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["data_root"] == "/home/brain/piscan-test-data"
    assert payload["source"] == "synthetic"
    assert payload["warnings"] == []


def test_record_falls_back_to_config_data_root(tmp_path: Path, capsys) -> None:
    data_root = tmp_path / "from-config"
    data_root.mkdir()
    path = write_config(tmp_path, f'[paths]\ndata_root = "{data_root}"\n')

    assert main(["--config", str(path), "record", "--name", "cfg", "--frames", "2"]) == 0
    assert len(list((data_root / "scans").iterdir())) == 1


def test_cli_flag_beats_config(tmp_path: Path) -> None:
    configured = tmp_path / "configured"
    configured.mkdir()
    override = tmp_path / "override"
    override.mkdir()
    path = write_config(tmp_path, f'[paths]\ndata_root = "{configured}"\n')

    code = main(
        [
            "--config",
            str(path),
            "record",
            "--data-root",
            str(override),
            "--name",
            "override wins",
            "--frames",
            "1",
        ]
    )
    assert code == 0
    assert list((override / "scans").iterdir())
    assert not (configured / "scans").exists()


def test_record_without_any_data_root_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PISCAN_CONFIG", str(write_config(tmp_path, "[recording]\nsource = 'synthetic'\n")))
    # config exists but has no data_root
    assert main(["record", "--name", "nowhere", "--frames", "1"]) == 2
    assert "no data root" in capsys.readouterr().err


# --------------------------------------------------------------------------- #
# replay
# --------------------------------------------------------------------------- #


def test_replay_reads_a_session_directory(tmp_path: Path) -> None:
    source = source_session(tmp_path)
    frames = list(replay_frames(source.path))
    assert len(frames) == 5
    assert [f.timestamp_ns for f in frames] == sorted(f.timestamp_ns for f in frames)


def test_replay_accepts_the_raw_file_directly(tmp_path: Path) -> None:
    source = source_session(tmp_path)
    assert resolve_raw_path(source.path / RAW_RELATIVE) == source.path / RAW_RELATIVE
    assert len(list(replay_frames(source.path / RAW_RELATIVE))) == 5


def test_replay_missing_source_raises(tmp_path: Path) -> None:
    with pytest.raises(ReplayError):
        resolve_raw_path(tmp_path / "nope")


def test_replay_is_bit_stable(tmp_path: Path) -> None:
    from piscan_pi.recorder import iter_raw_frames

    source = source_session(tmp_path)
    replayed = record_session(
        tmp_path / "replay-data",
        replay_frames(source.path),
        name="replayed",
        site_id=SITE_ID,
        source="replay",
    )
    original = list(iter_raw_frames(source.path / RAW_RELATIVE))
    again = list(iter_raw_frames(replayed.path / RAW_RELATIVE))
    assert [f["points"] for f in original] == [f["points"] for f in again]


def test_replay_repeat_shifts_timestamps(tmp_path: Path) -> None:
    source = source_session(tmp_path, frames=3)
    frames = list(replay_frames(source.path, repeat=2))
    assert len(frames) == 6
    timestamps = [f.timestamp_ns for f in frames]
    assert timestamps == sorted(timestamps)
    assert len(set(timestamps)) == 6


def test_replay_max_frames_truncates(tmp_path: Path) -> None:
    source = source_session(tmp_path, frames=8)
    assert len(list(replay_frames(source.path, max_frames=3))) == 3


def test_replay_rejects_bad_repeat_and_empty_file(tmp_path: Path) -> None:
    source = source_session(tmp_path)
    with pytest.raises(ReplayError):
        list(replay_frames(source.path, repeat=0))
    with pytest.raises(ReplayError):
        list(replay_frames(source.path, max_frames=0))

    # an empty raw payload yields nothing rather than looping forever
    empty_session = tmp_path / "empty"
    (empty_session / "raw").mkdir(parents=True)
    (empty_session / "raw" / "frames.bin").write_bytes(
        b"PISCANFR" + (1).to_bytes(4, "little")
    )
    assert list(replay_frames(empty_session)) == []


def test_step_defaults_when_single_frame(tmp_path: Path) -> None:
    from piscan_pi.replay import _step_ns

    source = source_session(tmp_path, frames=1)
    assert _step_ns(source.path / RAW_RELATIVE) == DEFAULT_STEP_NS


def test_cli_records_a_replay_session(tmp_path: Path, capsys) -> None:
    source = source_session(tmp_path, frames=4)
    out = tmp_path / "out"
    out.mkdir()

    code = main(
        [
            "record",
            "--data-root",
            str(out),
            "--name",
            "replay run",
            "--replay-from",
            str(source.path),
            "--max-frames",
            "2",
            "--json",
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "replay"
    assert payload["frames"] == 2
    assert payload["contract_errors"] == []

    metadata = json.loads(
        (Path(payload["path"]) / "metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["source"] == "replay"
    assert metadata["frames"]["replay_from"] == "frames.bin"
    assert metadata["frames"]["layout"] == "piscan-frames-v1"


def test_cli_rejects_contradictory_flags(tmp_path: Path, capsys) -> None:
    source = source_session(tmp_path)
    out = tmp_path / "out"
    out.mkdir()

    base = ["record", "--data-root", str(out), "--name", "x", "--replay-from", str(source.path)]
    assert main(base + ["--frames", "3"]) == 2
    assert "synthetic capture only" in capsys.readouterr().err

    assert main(base + ["--source", "synthetic"]) == 2
    assert "requires --source replay" in capsys.readouterr().err

    assert main(["record", "--data-root", str(out), "--name", "y", "--source", "replay"]) == 2
    assert "--replay-from" in capsys.readouterr().err

    assert main(
        ["record", "--data-root", str(out), "--name", "z", "--frames", "1", "--repeat", "2"]
    ) == 2
    assert "replay only" in capsys.readouterr().err


def test_replay_repeat_three_timestamps_are_strictly_increasing(tmp_path) -> None:
    source = source_session(tmp_path, frames=5)
    replayed = record_replay(tmp_path, source.path, repeat=3, name="repeat three")

    timestamps = [frame["timestamp_ns"] for frame in iter_raw_frames(replayed.path / "raw" / "frames.bin")]
    assert len(timestamps) == 15
    assert all(b > a for a, b in zip(timestamps, timestamps[1:]))


def test_replay_preserves_sensor_point_frame(tmp_path) -> None:
    source = record_session(
        tmp_path,
        [
            Frame(timestamp_ns=0, points=((1.0, 2.0, 3.0),), pose=(0.0, 0.0, 0.0, 0.0)),
        ],
        name="sensor source",
        source="live",
        point_frame="sensor",
    )
    replayed = record_replay(tmp_path, source.path, name="sensor replay")

    metadata = json.loads((replayed.path / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["source"] == "replay"
    assert metadata["frames"]["point_frame"] == "sensor"
