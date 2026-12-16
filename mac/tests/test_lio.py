from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pytest

from piscan import contracts, layout, lio
from piscan.cli import main
from piscan.skp_export import load_points


def write_binary_pcd(points: list[tuple[float, float, float]]) -> bytes:
    header = (
        "# .PCD v0.7\n"
        "VERSION 0.7\n"
        "FIELDS x y z intensity\n"
        "SIZE 4 4 4 4\n"
        "TYPE F F F F\n"
        "COUNT 1 1 1 1\n"
        f"WIDTH {len(points)}\n"
        "HEIGHT 1\n"
        "VIEWPOINT 0 0 0 1 0 0 0\n"
        f"POINTS {len(points)}\n"
        "DATA binary\n"
    ).encode("ascii")
    body = b"".join(struct.pack("<4f", x, y, z, 1.0) for x, y, z in points)
    return header + body


def make_project(tmp_path: Path, *, scan_type: str = "exterior") -> tuple[Path, Path]:
    root = tmp_path / "data"
    project = root / "projects" / "site-demo--11223344"
    session = project / "scans" / "site-demo--a1b2c3d4"
    (session / "raw").mkdir(parents=True)
    project_doc = {
        "schema_version": 1,
        "site_id": "11223344-2222-4222-8222-222222222222",
        "site_name": "Site Demo",
        "anchor_session_id": "a1b2c3d4-1111-4111-8111-111111111111",
        "created_utc": "2026-12-16T00:00:00Z",
        "revision": 1,
        "scan_type": scan_type,
        "sessions": [],
    }
    (project / "project.json").write_text(json.dumps(project_doc), encoding="utf-8")
    metadata = {
        "session_id": "a1b2c3d4-1111-4111-8111-111111111111",
        "site_id": "11223344-2222-4222-8222-222222222222",
        "name": "Site Demo raw",
        "scan_type": scan_type,
        "device": {"model": "unitree-l2"},
        "firmware": "test",
        "source": "live",
    }
    (session / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (session / "raw" / "packets.bin").write_bytes(b"PISCANPK" + struct.pack("<I", 1) + b"raw-bytes")
    return root, session


def fake_container(points, poses, *, code=0, ok=True):
    def run(session, work_dir, **kwargs):
        work_dir.mkdir(parents=True, exist_ok=True)
        input_report = {
            "schema_version": 1,
            "source_packet_log": "packets.bin",
            "source_bytes": 24,
            "source_sha256": "a" * 64,
            "packets": {
                "total": 6, "point": 4, "imu": 2, "other": 0,
                "malformed": 0, "crc_errors": 0, "sequence_gaps": 0,
                "first_seq": 1, "last_seq": 6, "truncated_log": False,
            },
            "scans": {
                "requested_packets_per_scan": 18, "count": max(1, len(poses)),
                "points": len(points), "partial_scans": 0, "empty_scans": 0,
                "first_stamp_ns": 1700000000000000000,
                "last_stamp_ns": 1700000002000000000,
                "scan_period_s": 0.1, "per_point_timing": True,
                "time_increment_zero_packets": 0,
            },
            "imu": {
                "count": 2, "first_stamp_ns": 1700000000000000000,
                "last_stamp_ns": 1700000001000000000, "rate_hz": 2.0,
            },
            "timestamps": {
                "first_ns": 1700000000000000000,
                "last_ns": 1700000002000000000,
                "duration_s": 2.0, "zero_timestamp_packets": 0,
                "non_monotonic_events": 0, "policy": "native",
            },
            "calibration": {"consistent": True, "values": {"range_scale": 0.001}, "variants": []},
            "missing": [] if ok else ["no valid L2 IMU packets decoded"],
            "warnings": [],
            "ok": ok,
            "error": None if ok else "test failure",
        }
        (work_dir / "input-report.json").write_text(json.dumps(input_report), encoding="utf-8")
        if points:
            (work_dir / "map.pcd").write_bytes(write_binary_pcd(points))
        if poses:
            (work_dir / "trajectory.json").write_text(
                json.dumps({"schema_version": 1, "poses": poses}), encoding="utf-8"
            )
            (work_dir / "trajectory.csv").write_text("timestamp_ns\n", encoding="utf-8")
        (work_dir / "lio.log").write_text("Point-LIO test log\n", encoding="utf-8")
        return code, "container test log\n"
    return run


def tests_read_pcd_binary_and_ascii(tmp_path: Path) -> None:
    points = [(1.0, 2.0, 3.0), (-1.5, 0.0, 4.0)]
    binary = tmp_path / "map.pcd"
    binary.write_bytes(write_binary_pcd(points))
    parsed, info = lio.read_pcd_points(binary)
    assert parsed.shape == (2, 3)
    assert np.allclose(parsed[0], [1.0, 2.0, 3.0], atol=1e-5)
    assert info["bounds_m"][0] == pytest.approx(-1.5)
    assert info["points"] == 2

    ascii_pcd = tmp_path / "ascii.pcd"
    ascii_pcd.write_text(
        "FIELDS x y z\nPOINTS 2\nDATA ascii\n1 2 3\n4 5 6\n", encoding="utf-8"
    )
    parsed, info = lio.read_pcd_points(ascii_pcd)
    assert parsed.shape == (2, 3)
    assert info["data"] == "ascii"
    assert parsed[1, 2] == pytest.approx(6.0)


def test_reconstruction_writes_report_derived_session_and_keeps_raw(tmp_path, monkeypatch) -> None:
    root, session = make_project(tmp_path)
    raw_before = (session / "raw" / "packets.bin").read_bytes()
    points = [(x, y, 0.0) for x in range(-5, 6) for y in range(-5, 6)]
    poses = [
        {
            "timestamp_ns": 1_700_000_000_000_000_000,
            "position_m": [0.0, 0.0, 0.0],
            "orientation_quat_wxyz": [1.0, 0.0, 0.0, 0.0],
        },
        {
            "timestamp_ns": 1_700_000_001_000_000_000,
            "position_m": [1.0, 0.0, 0.0],
            "orientation_quat_wxyz": [0.999, 0.0, 0.0, 0.0447],
        },
    ]
    monkeypatch.setattr(lio, "_run_container", fake_container(points, poses))

    report = lio.run_reconstruction(
        root, session, build_site=True, ground_method="lowest",
        include_canopy=False, include_planes=False, grid=1.0,
    )

    assert report["status"] in ("ok", "warn")
    assert report["original"]["immutable"] is True
    assert report["quality"]["odom_poses"] == 2
    assert report["quality"]["input_scans"] == 2
    assert report["quality"]["tracked_scan_ratio"] == 1.0
    assert report["quality"]["map_points"] == len(points)
    assert report["quality"]["quaternion_norm_min"] == pytest.approx(1.0, abs=1e-3)
    assert (root / "projects" / "site-demo--11223344" / "site.json").is_file()
    assert report["site"]["trees"] == 0
    report_file = Path(report["outputs"]["work_dir"]) / "report.json"
    assert report_file.is_file()
    assert json.loads(report_file.read_text(encoding="utf-8"))["original"]["immutable"] is True

    derived = Path(report["derived_session"]["path"])
    assert derived.is_dir()
    loaded = load_points(derived)
    assert loaded.shape == (len(points), 3)
    meta = json.loads((derived / "metadata.json").read_text(encoding="utf-8"))
    assert contracts.validate("metadata", meta) == []
    assert meta["frames"]["registered_by"].startswith("Point-LIO")
    assert meta["linked_session_ids"] == ["a1b2c3d4-1111-4111-8111-111111111111"]
    assert meta["scan_type"] == "exterior"
    assert (session / "raw" / "packets.bin").read_bytes() == raw_before

    # Re-running replaces only the derived session, never the original capture.
    again = lio.run_reconstruction(root, session, build_site=False)
    assert again["derived_session"]["folder"] == report["derived_session"]["folder"]
    assert (session / "raw" / "packets.bin").read_bytes() == raw_before
    from piscan import layout
    expected_prefix = layout.session_folder_name("Site Demo raw (Point-LIO registered)", "a1b2c3d4")
    assert len(list((derived.parent).glob(expected_prefix.split("--")[0] + "*"))) == 1


def test_failed_conversion_preserves_raw_and_writes_failed_report(tmp_path, monkeypatch) -> None:
    root, session = make_project(tmp_path)
    raw_before = (session / "raw" / "packets.bin").read_bytes()
    monkeypatch.setattr(lio, "_run_container", fake_container([], [], ok=False))

    with pytest.raises(lio.LioError, match="conversion failed"):
        lio.run_reconstruction(root, session, build_site=False)

    assert (session / "raw" / "packets.bin").read_bytes() == raw_before
    report_path = root / "projects" / "site-demo--11223344" / "processed" / "lio" / session.name / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["status"] == "failed"
    assert report["original"]["immutable"] is True


def test_missing_packet_log_is_a_clear_error(tmp_path) -> None:
    root, session = make_project(tmp_path)
    (session / "raw" / "packets.bin").unlink()
    with pytest.raises(lio.LioError, match="no native packet log"):
        lio.run_reconstruction(root, session)


def test_lio_cli_requires_session(tmp_path, capsys) -> None:
    assert main(["lio", "reconstruct"]) == 2
    assert "needs --data-root and --session" in capsys.readouterr().err


def _docker_image_available(image: str) -> bool:
    import shutil
    import subprocess

    if shutil.which("docker") is None:
        return False
    result = subprocess.run(
        ["docker", "image", "inspect", image],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    return result.returncode == 0


@pytest.mark.skipif(
    not _docker_image_available(lio.PACKET_LIO_IMAGE),
    reason="pins Point-LIO Docker image not built locally",
)
def test_container_synthetic_packet_log_end_to_end(tmp_path) -> None:
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "lio" / "make_synthetic_session.py"
    spec = importlib.util.spec_from_file_location("make_synthetic_session", script)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    root = tmp_path / "data"
    session = module.build_session(root, "synth_room--a1b2c3d4")
    raw_before = (session / "raw" / "packets.bin").read_bytes()

    report = lio.run_reconstruction(
        root, session,
        play_rate=1.0, drain_seconds=3.0, timeout=240.0,
        build_site=False,
    )

    quality = report["quality"]
    assert report["status"] == "ok"
    assert quality["input_scans"] == 45
    assert quality["imu_samples"] >= 450
    assert quality["odom_poses"] >= 35
    # Synthetic sensor moved 2.0 m along +x; the registered trajectory should
    # follow it (sanity check of timestamps, per-point timing and extrinsics).
    assert quality["start_end_displacement_m"] == pytest.approx(2.0, abs=0.25)
    assert quality["map_points"] > 500
    assert report["original"]["immutable"] is True
    assert (session / "raw" / "packets.bin").read_bytes() == raw_before
    derived = Path(report["derived_session"]["path"])
    assert derived.is_dir()
    assert (derived / "COMPLETE").is_file()
