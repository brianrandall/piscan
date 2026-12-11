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
