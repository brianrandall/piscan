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
