from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from piscan.skp_export import INCHES_PER_METRE, ExportError, export_session, load_points

pyproject_skp = pytest.importorskip("openskp")

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "pi"))

from piscan_pi.recorder import record_session  # noqa: E402
from piscan_pi.simulator import Frame  # noqa: E402


def make_map_session(root: Path, points, *, name="map"):
    """A one-frame session in world coordinates, like a Point-LIO map."""

    return record_session(
        root,
        [Frame(timestamp_ns=0, points=tuple(map(tuple, points)), pose=None, imu=None)],
        name=name,
        source="replay",
    )


def test_inches_per_metre_is_right() -> None:
    assert INCHES_PER_METRE == pytest.approx(39.3700787, rel=1e-6)


def test_load_points_reads_a_map(tmp_path: Path) -> None:
    points = [(0.0, 0.0, 0.0), (1.0, 2.0, 3.0)]
    session = make_map_session(tmp_path, points)

    loaded = load_points(session.path)

    assert loaded.shape == (2, 3)
    assert np.allclose(loaded[1], (1.0, 2.0, 3.0))


def test_sensor_frame_session_without_poses_is_refused(tmp_path: Path) -> None:
    session = record_session(
        tmp_path,
        [Frame(timestamp_ns=0, points=((1.0, 2.0, 3.0),), pose=None, imu=None)],
        name="unregistered",
        source="replay",
        point_frame="sensor",
    )

    with pytest.raises(ExportError, match="without poses"):
        load_points(session.path)


def test_export_writes_a_readable_skp_in_the_right_units(tmp_path: Path) -> None:
    # A 2 x 3 x 4 m block of points; the export should span exactly that.
    points = [
        (x, y, z)
        for x in (0.0, 2.0)
        for y in (0.0, 3.0)
        for z in (0.0, 4.0)
    ]
    session = make_map_session(tmp_path, points)

    result = export_session(tmp_path, session.path, voxel=1.0)

    assert result.path.is_file()
    assert result.faces > 0
    assert result.points == 8

    builder, warnings, _definitions = pyproject_skp.open_existing(str(result.path))
    assert warnings == []

    # Voxelising snaps outwards to whole cells, so a 2 x 3 x 4 m corner set at
    # 1 m becomes a 3 x 4 x 5 block. openSkp's scene view is in metres (glTF
    # units, Y-up, so the axes are permuted) — which makes this a real unit
    # check: a span near 118 would mean the inch conversion was skipped, and
    # one near 0.076 would mean it was applied twice.
    scene = pyproject_skp.SkpFile(str(result.path)).build_scene()
    vertices = np.concatenate(
        [
            np.asarray(primitive.positions, dtype=float).reshape(-1, 3)
            for primitive in scene.surface_primitives
        ]
    )
    span = sorted(vertices.max(axis=0) - vertices.min(axis=0))
    assert span == pytest.approx([3.0, 4.0, 5.0], abs=0.05)


def test_export_records_provenance(tmp_path: Path) -> None:
    session = make_map_session(tmp_path, [(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)])
    out = tmp_path / "exports"

    export_session(tmp_path, session.path, voxel=0.5, out_dir=out)

    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    entry = index["exports"][0]
    assert entry["session"] == session.path.name
    assert entry["voxel_m"] == 0.5
    assert entry["units"] == "metres (written as inches)"
    assert entry["faces"] > 0


def test_site_export_splits_layers_and_keeps_trunk_evidence(tmp_path: Path) -> None:
    import math

    # Flat ground, a trunk at the origin, and a canopy blob over it.
    rng = np.random.default_rng(5)
    ground = np.column_stack(
        [
            rng.uniform(-6, 6, 4000),
            rng.uniform(-6, 6, 4000),
            rng.normal(0, 0.01, 4000),
        ]
    )
    trunk = []
    for z in np.arange(0.2, 1.4, 0.05):
        for angle in np.linspace(0, 2 * math.pi, 40, endpoint=False):
            trunk.append((0.2 * math.cos(angle), 0.2 * math.sin(angle), z))
    canopy = np.column_stack(
        [
            rng.normal(0, 1.2, 2000),
            rng.normal(0, 1.2, 2000),
            rng.uniform(2.0, 4.0, 2000),
        ]
    )
    session = make_map_session(tmp_path, np.vstack([ground, trunk, canopy]))

    from piscan.skp_export import export_site

    result = export_site(
        tmp_path,
        session.path,
        grid=0.5,
        trunk_regions=[(0.0, 0.0)],
        platform_height=2.0,
    )

    assert result.path.is_file()
    assert result.stats["trunks"] == 1
    assert result.stats["trunk_faces"] > 0

    scene = pyproject_skp.SkpFile(str(result.path)).build_scene()
    layers = set(scene.layer_hidden.keys())
    assert {"Ground", "Canopy", "Trunks"} <= layers

    index = json.loads((result.path.parent / "index.json").read_text(encoding="utf-8"))
    entry = [e for e in index["exports"] if e["file"] == result.path.name][0]
    assert entry["mode"] == "site"
    assert entry["trunks"][0]["measured_top_z"] > 0.5
    # 2 m is above the measured trunk, so it must be reported as inferred.
    assert entry["trunks"][0]["platform"]["measured"] is False


def test_site_export_can_skip_the_canopy(tmp_path: Path) -> None:
    import math

    rng = np.random.default_rng(11)
    ground = np.column_stack(
        [rng.uniform(-5, 5, 3000), rng.uniform(-5, 5, 3000), rng.normal(0, 0.01, 3000)]
    )
    canopy = np.column_stack(
        [rng.normal(0, 1.0, 1500), rng.normal(0, 1.0, 1500), rng.uniform(2, 3.5, 1500)]
    )
    session = make_map_session(tmp_path, np.vstack([ground, canopy]))

    from piscan.skp_export import export_site

    result = export_site(tmp_path, session.path, grid=0.5, include_canopy=False)

    assert result.stats["canopy_faces"] == 0
    scene = pyproject_skp.SkpFile(str(result.path)).build_scene()
    assert "Canopy" not in scene.layer_hidden


def test_site_export_writes_structures(tmp_path: Path) -> None:
    rng = np.random.default_rng(12)
    floor = np.column_stack(
        [rng.uniform(-5, 5, 3000), rng.uniform(-5, 5, 3000), rng.normal(0, 0.01, 3000)]
    )
    wall = np.column_stack(
        [
            np.full(2000, 3.0) + rng.normal(0, 0.01, 2000),
            rng.uniform(-3, 3, 2000),
            rng.uniform(0.5, 3.0, 2000),
        ]
    )
    session = make_map_session(tmp_path, np.vstack([floor, wall]))

    from piscan.skp_export import export_site

    result = export_site(tmp_path, session.path, grid=0.5)

    assert result.stats["structures"] >= 1
    scene = pyproject_skp.SkpFile(str(result.path)).build_scene()
    assert "Structures" in scene.layer_hidden


def test_auto_export_registered_exports_lio_and_merged_sessions(tmp_path: Path) -> None:
    import hashlib
    import math

    from piscan import manifest
    from piscan.skp_export import auto_export_registered

    rng = np.random.default_rng(12)
    ground = np.column_stack(
        [
            rng.uniform(-5, 5, 2400),
            rng.uniform(-5, 5, 2400),
            rng.normal(0, 0.01, 2400),
        ]
    )
    trunk_rows = []
    for z in np.arange(0.2, 2.5, 0.1):
        for angle in np.linspace(0, 2 * math.pi, 16, endpoint=False):
            trunk_rows.append((0.2 * math.cos(angle), 0.2 * math.sin(angle), float(z)))
    points = np.vstack([ground, np.asarray(trunk_rows)])

    root = tmp_path / "data"
    project = root / "projects" / "walk_demo--11223344"
    (project / "scans").mkdir(parents=True)
    (project / "project.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": "11223344-2222-4222-8222-222222222222",
                "site_name": "Walk demo",
                "scan_type": "exterior",
            }
        ),
        encoding="utf-8",
    )

    def add_registered(name: str, map_source: str):
        session = make_map_session(project, points, name=name)
        meta_path = session.path / "metadata.json"
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        metadata["frames"]["map_source"] = map_source
        text = json.dumps(metadata, indent=2) + "\n"
        meta_path.write_text(text, encoding="utf-8")
        raw_sha = next(
            item["sha256"]
            for item in metadata["raw_files"]
            if item["path"] == "raw/frames.bin"
        )
        (session.path / "manifest.sha256").write_text(
            manifest.render(
                {
                    "metadata.json": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "raw/frames.bin": raw_sha,
                }
            ),
            encoding="utf-8",
        )
        return session.path

    lio = add_registered("Walk one", "point-lio-registered")
    merged = add_registered("Merged scans", "merged-registered")

    first = auto_export_registered(root, project)
    assert first["failed"] == []
    assert {item["file"] for item in first["exported"]} == {
        f"{lio.name}-ground.skp",
        f"{merged.name}-ground.skp",
    }
    exports_dir = project / "exports"
    index = json.loads((exports_dir / "index.json").read_text(encoding="utf-8"))
    assert {item["session"] for item in index["exports"]} == {lio.name, merged.name}

    assert all(e["stats"]["tree_count"] == 1 for e in index["exports"])
    again = auto_export_registered(root, project)
    assert again["exported"] == []
    assert {item["session"] for item in again["skipped"]} == {lio.name, merged.name}
