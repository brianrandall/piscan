from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from piscan import contracts
from piscan.site_document import build_site_document, write_site

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "pi"))

from piscan_pi.recorder import record_session  # noqa: E402
from piscan_pi.simulator import Frame  # noqa: E402


def make_scene(tmp_path: Path, *, trunk_top: float = 4.0, platform: float = 2.0):
    """A flat site: ground, one cylindrical trunk, one wall."""

    rng = np.random.default_rng(3)
    rows = []
    ground = np.column_stack(
        [rng.uniform(-6, 6, 4000), rng.uniform(-6, 6, 4000), rng.normal(0, 0.01, 4000)]
    )
    trunk = np.column_stack(
        [
            0.25 * np.cos(np.linspace(0, 2 * math.pi, 48, endpoint=False)) + 1.0,
            0.25 * np.sin(np.linspace(0, 2 * math.pi, 48, endpoint=False)) + 2.0,
            np.zeros(48),
        ]
    )
    trunk_rows = []
    for z in np.arange(0.2, trunk_top, 0.1):
        for angle in np.linspace(0, 2 * math.pi, 48, endpoint=False):
            trunk_rows.append(
                (
                    1.0 + 0.25 * math.cos(angle) + rng.normal(0, 0.004),
                    2.0 + 0.25 * math.sin(angle) + rng.normal(0, 0.004),
                    z,
                )
            )
    wall = np.column_stack(
        [
            np.full(1200, 4.0) + rng.normal(0, 0.01, 1200),
            rng.uniform(-4, 4, 1200),
            rng.uniform(0.4, 3.0, 1200),
        ]
    )
    points = np.vstack([ground, np.asarray(trunk_rows), wall])
    session = record_session(
        tmp_path,
        [Frame(timestamp_ns=0, points=tuple(map(tuple, points)), pose=None, imu=None)],
        name="Synthetic site",
        source="replay",
        scan_type="exterior",
    )
    return session, platform


def test_site_document_validates_and_carries_the_profile(tmp_path: Path) -> None:
    session, platform = make_scene(tmp_path, trunk_top=4.0, platform=2.0)

    build = build_site_document(
        tmp_path,
        session.path,
        grid=0.5,
        platform_height=platform,
        trunk_regions=[(1.0, 2.0)],
        include_planes=False,
    )

    document = build.document
    assert contracts.validate("site_geometry", document) == []
    assert document["units"] == "m"
    assert document["scan_type"] == "exterior"
    assert len(document["trees"]) == 1

    tree = document["trees"][0]
    assert tree["slices_measured"] >= 8
    assert tree["profile"]["bins"] == 16
    radii = tree["profile"]["slices"][0]["radii"]
    assert len(radii) == 16
    assert np.mean(radii) == pytest.approx(0.25, abs=0.02)
    # Platform is inside the measured zone, so it is a measurement.
    assert tree["platform"]["measured"] is True
    assert tree["platform"]["radius_m"] == pytest.approx(0.25, abs=0.02)


def test_platform_above_the_measured_zone_is_marked_inferred(tmp_path: Path) -> None:
    session, _ = make_scene(tmp_path, trunk_top=1.0, platform=3.0)

    build = build_site_document(
        tmp_path,
        session.path,
        grid=0.5,
        platform_height=3.0,
        trunk_regions=[(1.0, 2.0)],
        include_planes=False,
    )

    tree = build.document["trees"][0]
    assert tree["measured_top_z"] < 2.0
    assert tree["platform"]["measured"] is False
    assert any("inferred" in note for note in tree["notes"])


def test_site_files_are_written_and_the_mesh_loads(tmp_path: Path) -> None:
    pytest.importorskip("trimesh")
    import trimesh

    session, platform = make_scene(tmp_path, trunk_top=4.0, platform=2.0)
    build = build_site_document(
        tmp_path,
        session.path,
        grid=0.5,
        platform_height=platform,
        trunk_regions=[(1.0, 2.0)],
    )

    out = tmp_path / "site-out"
    paths = write_site(build, out)

    assert paths["site"].is_file() and paths["site"].name == "site.json"
    document = json.loads(paths["site"].read_text(encoding="utf-8"))
    assert contracts.validate("site_geometry", document) == []
    assert document["exports"]["glb"] == "site.glb"

    scene = trimesh.load(paths["glb"])
    names = set(scene.geometry)
    assert {"Ground", "Trunks"} <= names


def test_ground_records_how_much_was_interpolated(tmp_path: Path) -> None:
    session, platform = make_scene(tmp_path, trunk_top=1.0, platform=2.0)
    build = build_site_document(
        tmp_path,
        session.path,
        grid=0.5,
        include_planes=False,
        auto_trunks=False,
    )

    ground = build.document["ground"]
    assert ground["method"] in ("csf", "lowest")
    assert 0.0 <= ground["interpolated"] <= 1.0
    assert ground["faces"] > 0


def test_the_mesh_is_welded_not_a_pile_of_quads(tmp_path: Path) -> None:
    """Regression: per-cell quads left every face an island downstream."""

    pytest.importorskip("trimesh")
    import trimesh

    session, platform = make_scene(tmp_path, trunk_top=3.0, platform=2.0)
    build = build_site_document(
        tmp_path,
        session.path,
        grid=0.5,
        platform_height=platform,
        trunk_regions=[(1.0, 2.0)],
    )
    paths = write_site(build, tmp_path / "welded")

    scene = trimesh.load(paths["glb"])
    ground = scene.geometry["Ground"]
    # A welded sheet has far fewer vertices than triangle corners; the bug
    # produced exactly three per triangle.
    assert len(ground.vertices) < len(ground.faces) * 2


def test_select_site_session_is_deterministic_and_anchor_first(tmp_path: Path) -> None:
    from piscan.site_document import SiteError, select_site_session

    project = tmp_path / "projects" / "demo--11223344"
    scans = project / "scans"
    scans.mkdir(parents=True)
    ids = {}
    for name, session_id, size in (
        ("s1_scan--11111111", "11111111-1111-4111-8111-111111111111", 100),
        ("s2_scan--22222222", "22222222-2222-4222-8222-222222222222", 500),
        ("s3_scan--33333333", "33333333-3333-4333-8333-333333333333", 50),
    ):
        folder = scans / name
        (folder / "raw").mkdir(parents=True)
        (folder / "raw" / "frames.bin").write_bytes(b"x" * size)
        (folder / "metadata.json").write_text(
            json.dumps({"session_id": session_id, "name": name}), encoding="utf-8"
        )
        ids[name] = session_id
    (project / "project.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": "11223344-2222-4222-8222-222222222222",
                "site_name": "Demo",
                "anchor_session_id": ids["s2_scan--22222222"],
                "scan_type": "exterior",
            }
        ),
        encoding="utf-8",
    )

    assert select_site_session(project).name == "s2_scan--22222222"  # anchor before size
    assert select_site_session(project, requested="s1_scan--11111111").name == "s1_scan--11111111"
    assert (
        select_site_session(project, requested=ids["s3_scan--33333333"]).name
        == "s3_scan--33333333"
    )

    (project / "site.json").write_text(
        json.dumps({"sessions": [{"folder": "s3_scan--33333333"}]}), encoding="utf-8"
    )
    assert select_site_session(project).name == "s3_scan--33333333"  # refit keeps source

    (project / "project.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": "11223344-2222-4222-8222-222222222222",
                "site_name": "Demo",
                "anchor_session_id": "99999999-9999-4999-8999-999999999999",
            }
        ),
        encoding="utf-8",
    )
    (project / "site.json").write_text(
        json.dumps({"sessions": [{"folder": "missing"}]}), encoding="utf-8"
    )
    assert select_site_session(project).name == "s2_scan--22222222"  # largest raw fallback

    with pytest.raises(SiteError, match="session not found"):
        select_site_session(project, requested="nope")


def test_auto_build_site_builds_missing_and_never_overwrites(tmp_path: Path) -> None:
    from piscan.catalog import build_catalogs
    from piscan.site_document import auto_build_site

    root = tmp_path / "data"
    project = root / "projects" / "auto_site--11223344"
    project.mkdir(parents=True)
    rng = np.random.default_rng(11)
    ground = [
        (float(rng.uniform(-4, 4)), float(rng.uniform(-4, 4)), float(rng.normal(0, 0.01)))
        for _ in range(700)
    ]
    trunk = []
    for z in np.arange(0.2, 2.5, 0.1):
        for angle in np.linspace(0, 2 * math.pi, 24, endpoint=False):
            trunk.append((0.2 * math.cos(angle), 0.2 * math.sin(angle), float(z)))
    session = record_session(
        project,
        [Frame(timestamp_ns=0, points=tuple(ground + trunk), pose=None, imu=None)],
        name="Auto Site",
        source="replay",
        scan_type="exterior",
        site_id="11223344-2222-4222-8222-222222222222",
    )
    catalog = build_catalogs(root)[0]
    assert catalog.project_dir == project
    assert not (project / "site.json").exists()

    outcome = auto_build_site(project)
    assert outcome["status"] == "built", outcome
    assert outcome["session"] == session.path.name
    assert outcome["canopy_faces"] == 0
    assert outcome["skp"] and outcome["skp"].endswith("-site100.skp")
    document = json.loads((project / "site.json").read_text(encoding="utf-8"))
    assert contracts.validate("site_geometry", document) == []
    assert document["sessions"][0]["folder"] == session.path.name
    assert document["canopy"]["faces"] == 0
    assert document["exports"]["skp"] == outcome["skp"]
    skp_file = project / "exports" / outcome["skp"]
    assert skp_file.is_file() and skp_file.stat().st_size > 0
    index = json.loads((project / "exports" / "index.json").read_text(encoding="utf-8"))
    assert any(item["file"] == outcome["skp"] for item in index["exports"])
    site_before = (project / "site.json").read_bytes()

    again = auto_build_site(project)
    assert again == {"status": "skipped", "reason": "site_exists", "project": project.name}
    assert (project / "site.json").read_bytes() == site_before


def test_auto_build_site_skips_interior_projects(tmp_path: Path) -> None:
    from piscan.site_document import auto_build_site

    project = tmp_path / "projects" / "room--11223344"
    project.mkdir(parents=True)
    (project / "project.json").write_text(
        json.dumps({"scan_type": "interior"}), encoding="utf-8"
    )
    outcome = auto_build_site(project)
    assert outcome["status"] == "skipped"
    assert outcome["reason"] == "interior"
    assert not (project / "site.json").exists()


def test_sparse_high_returns_do_not_invent_canopy() -> None:
    from piscan.site import build_site

    rng = np.random.default_rng(31)
    # Flat ground, one bare trunk, and sparse stray elevated returns.
    ground = np.column_stack(
        [rng.uniform(-5, 5, 4000), rng.uniform(-5, 5, 4000), rng.normal(0, 0.01, 4000)]
    )
    trunk = []
    for z in np.arange(0.2, 6.0, 0.1):
        for angle in np.linspace(0, 2 * math.pi, 24, endpoint=False):
            trunk.append((0.35 * math.cos(angle), 0.35 * math.sin(angle), float(z)))
    stray = np.column_stack(
        [rng.uniform(-5, 5, 120), rng.uniform(-5, 5, 120), rng.uniform(1.2, 2.8, 120)]
    )
    model = build_site(
        np.vstack([ground, np.asarray(trunk), stray]),
        grid=1.0,
        detect_trunks=False,
        canopy_exclude=[(0.0, 0.0, 0.8)],
    )
    assert model.canopy_faces == []
    assert model.canopy_max == 0.0


def test_dense_bushy_canopy_is_welded_into_a_blob() -> None:
    from piscan.site import build_site

    rng = np.random.default_rng(32)
    ground = np.column_stack(
        [rng.uniform(-5, 5, 4000), rng.uniform(-5, 5, 4000), rng.normal(0, 0.01, 4000)]
    )
    crown = np.column_stack(
        [rng.normal(0, 1.2, 2000), rng.normal(0, 1.2, 2000), rng.uniform(2, 4, 2000)]
    )
    model = build_site(np.vstack([ground, crown]), grid=0.5, detect_trunks=False)
    assert len(model.canopy_faces) > 0
    assert model.canopy_max == pytest.approx(4.0, abs=0.2)


def test_auto_build_site_registers_live_sensor_session_with_point_lio(tmp_path: Path, monkeypatch) -> None:
    from piscan.catalog import build_catalogs
    from piscan.site_document import auto_build_site

    root = tmp_path / "data"
    project = root / "projects" / "live_bench--11223344"
    project.mkdir(parents=True)
    session = record_session(
        project,
        [Frame(timestamp_ns=1_000, points=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), pose=None, imu=None)],
        name="Live Bench",
        source="live",
        point_frame="sensor",
        scan_type="exterior",
        site_id="11223344-2222-4222-8222-222222222222",
    )
    # A live capture carries raw/packets.bin; Point-LIO consumes that log.
    (session.path / "raw" / "packets.bin").write_bytes(b"PISCANPK" + b"\x01\x00\x00\x00")
    catalog = build_catalogs(root)[0]
    assert catalog.project_dir == project

    calls = []

    def fake_run(data_root, session_dir, **kwargs):
        calls.append((Path(session_dir).name, kwargs))
        return {
            "status": "ok",
            "derived_session": {"folder": "live_bench_live_point_lio_registered--abc"},
            "site": {
                "trees": 1,
                "structures": 0,
                "ground_faces": 12,
                "canopy_faces": 0,
                "glb": "/tmp/site.glb",
                "skp": "/tmp/live_bench-site100.skp",
            },
        }

    monkeypatch.setattr("piscan.lio.run_reconstruction", fake_run)
    outcome = auto_build_site(project)
    assert outcome["status"] == "built"
    assert outcome["map"] is True
    assert outcome["map_only"] is False
    assert outcome["session"] == "live_bench_live_point_lio_registered--abc"
    assert outcome["source_session"] == session.path.name
    assert outcome["skp"] == "live_bench-site100.skp"
    assert calls and calls[0][0] == session.path.name
    assert calls[0][1]["build_site"] is True
    assert 0.05 <= calls[0][1]["play_rate"] <= 0.5
    assert calls[0][1]["drain_seconds"] >= 10.0

    # A previous failed Point-LIO run is not retried on every watcher poll.
    work = project / "processed" / "lio" / session.path.name
    work.mkdir(parents=True)
    (work / "report.json").write_text(json.dumps({"status": "failed"}), encoding="utf-8")
    calls.clear()
    again = auto_build_site(project)
    assert again["status"] == "skipped"
    assert again["reason"] == "previous_point_lio_failure"
    assert calls == []


def test_auto_build_site_registers_new_live_scan_when_site_exists(tmp_path: Path, monkeypatch) -> None:
    from piscan.site_document import auto_build_site

    root = tmp_path / "data"
    project = root / "projects" / "live_multi--11223344"
    project.mkdir(parents=True)
    (project / "site.json").write_text(json.dumps({"sessions": []}), encoding="utf-8")
    session = record_session(
        project,
        [Frame(timestamp_ns=1_000, points=((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), pose=None, imu=None)],
        name="Second live",
        source="live",
        point_frame="sensor",
        scan_type="exterior",
        site_id="11223344-2222-4222-8222-222222222222",
    )
    (session.path / "raw" / "packets.bin").write_bytes(b"PISCANPK" + b"\x01\x00\x00\x00")

    calls = []

    def fake_run(data_root, session_dir, **kwargs):
        calls.append((Path(session_dir).name, kwargs))
        return {
            "status": "ok",
            "derived_session": {"folder": "second_live_point_lio_registered--abc"},
        }

    monkeypatch.setattr("piscan.lio.run_reconstruction", fake_run)
    outcome = auto_build_site(project)
    assert outcome["status"] == "built", outcome
    assert outcome["map"] is True
    assert outcome["map_only"] is True
    assert outcome["source_session"] == session.path.name
    assert calls and calls[0][0] == session.path.name
    assert calls[0][1]["build_site"] is False
