from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np

from piscan import contracts, manifest
from piscan.site_document import select_site_session
from piscan.merge import (
    MERGED_MAP_SOURCE,
    MERGED_NAME,
    _inverse_transform,
    _transform_points,
    auto_merge_project,
    register_maps,
)
from piscan.site_document import auto_build_site

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "pi"))

from piscan_pi.recorder import record_session  # noqa: E402
from piscan_pi.simulator import Frame  # noqa: E402

SITE_ID = "11223344-2222-4222-8222-222222222222"


def _scene(rng: np.random.Generator) -> np.ndarray:
    """A distinctive little site: sloped ground, 3 trunks, one wall."""

    ground = np.column_stack(
        [rng.uniform(-8, 8, 3200), rng.uniform(-6, 6, 3200), np.zeros(3200)]
    )
    ground[:, 2] = 0.05 * ground[:, 0] + 0.03 * ground[:, 1] + rng.normal(0, 0.015, 3200)
    parts = [ground]
    for cx, cy, radius, height, count in (
        (-4.0, -2.0, 0.25, 4.0, 500),
        (3.0, 3.0, 0.35, 6.0, 650),
        (5.0, -4.0, 0.20, 2.5, 350),
    ):
        angle = rng.uniform(0, 2 * math.pi, count)
        z = rng.uniform(0, height, count)
        parts.append(
            np.column_stack(
                [cx + radius * np.cos(angle), cy + radius * np.sin(angle), z]
            )
        )
    wall_y = rng.uniform(-5, 5, 500)
    wall_z = rng.uniform(0, 3.2, 500)
    parts.append(
        np.column_stack([6.5 + np.zeros(500), wall_y, wall_z])
    )
    return np.vstack(parts)


def _registered_session(project: Path, points: np.ndarray, name: str) -> Path:
    session = record_session(
        project,
        [
            Frame(
                timestamp_ns=0,
                points=tuple(map(tuple, points.tolist())),
                pose=None,
                imu=None,
            )
        ],
        name=name,
        source="replay",
        scan_type="exterior",
        site_id=SITE_ID,
    )
    meta_path = session.path / "metadata.json"
    metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    metadata["frames"]["map_source"] = "point-lio-registered"
    metadata["frames"]["registered_by"] = "Point-LIO (test)"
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


def _project(tmp_path: Path) -> tuple[Path, Path, Path]:
    project = tmp_path / "projects" / "merge_demo--11223344"
    (project / "scans").mkdir(parents=True)
    (project / "project.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "site_id": SITE_ID,
                "site_name": "Merge demo",
                "scan_type": "exterior",
                "created_utc": "2026-12-18T00:00:00Z",
                "revision": 1,
            }
        ),
        encoding="utf-8",
    )
    rng = np.random.default_rng(7)
    target = _scene(rng)
    true_transform = {"yaw_deg": 32.0, "tx": 1.5, "ty": -2.0, "dz": 0.7}
    source = _inverse_transform(target, true_transform) + rng.normal(0, 0.01, target.shape)
    first = _registered_session(project, target, "First walk")
    second = _registered_session(project, source, "Second walk")
    project_doc = json.loads((project / "project.json").read_text(encoding="utf-8"))
    project_doc["anchor_session_id"] = json.loads(
        (first / "metadata.json").read_text(encoding="utf-8")
    )["session_id"]
    (project / "project.json").write_text(json.dumps(project_doc, indent=2), encoding="utf-8")
    return project, first, second


def test_register_maps_recovers_yaw_translation_and_z() -> None:
    rng = np.random.default_rng(11)
    target = _scene(rng)
    true_transform = {"yaw_deg": 32.0, "tx": 1.5, "ty": -2.0, "dz": 0.7}
    source = _inverse_transform(target, true_transform) + rng.normal(0, 0.01, target.shape)
    result = register_maps(source, target)
    assert result["ok"], result
    transform = result["transform"]
    yaw_error = abs((transform["yaw_deg"] - 32.0 + 180.0) % 360.0 - 180.0)
    assert yaw_error < 1.0
    assert abs(transform["tx"] - 1.5) < 0.15
    assert abs(transform["ty"] + 2.0) < 0.15
    assert abs(transform["dz"] - 0.7) < 0.15
    assert result["quality"]["forward"]["frac_025"] > 0.8
    assert result["quality"]["backward"]["frac_025"] > 0.8


def test_auto_merge_creates_merged_session_and_is_idempotent(tmp_path: Path) -> None:
    project, first, second = _project(tmp_path)
    outcome = auto_merge_project(project)
    assert outcome["status"] == "merged", outcome
    assert outcome["placed_count"] == 2
    assert outcome["source_count"] == 2
    assert outcome["unplaced"] == []
    merged_dir = project / "scans" / outcome["session"]
    assert (merged_dir / "COMPLETE").is_file()
    metadata = json.loads((merged_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["name"] == MERGED_NAME
    assert metadata["frames"]["map_source"] == MERGED_MAP_SOURCE
    assert metadata["frames"]["merged_source_count"] == 2
    assert contracts.validate("metadata", metadata) == []
    first_meta = json.loads((first / "metadata.json").read_text(encoding="utf-8"))
    second_meta = json.loads((second / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["point_count"] == first_meta["point_count"] + second_meta["point_count"]
    merge_info = metadata["calibration"]["merge"]
    assert merge_info["placed_count"] == 2
    by_folder = {item["folder"]: item for item in merge_info["sources"]}
    anchor = by_folder[first.name]
    assert anchor["is_anchor"] is True
    assert anchor["transform"] == {"yaw_deg": 0.0, "tx": 0.0, "ty": 0.0, "dz": 0.0}
    placed = by_folder[second.name]["transform"]
    yaw_error = abs((placed["yaw_deg"] - 32.0 + 180.0) % 360.0 - 180.0)
    assert yaw_error < 1.0
    assert abs(placed["tx"] - 1.5) < 0.15
    assert abs(placed["ty"] + 2.0) < 0.15
    assert abs(placed["dz"] - 0.7) < 0.15
    report = json.loads((project / "processed" / "merge" / "report.json").read_text(encoding="utf-8"))
    assert report["status"] == "merged"
    assert report["placed_count"] == 2

    again = auto_merge_project(project)
    assert again["status"] == "skipped"
    assert again["reason"] == "up_to_date"


def test_auto_build_site_with_existing_site_refits_from_merge(tmp_path: Path) -> None:
    project, first, _second = _project(tmp_path)
    (project / "site.json").write_text(json.dumps({"sessions": []}), encoding="utf-8")
    outcome = auto_build_site(project)
    assert outcome["status"] == "built", outcome
    assert outcome["refit_from_merged"] is True
    assert outcome["map_only"] is False
    assert outcome["merged"]["status"] == "merged"
    assert outcome["merged"]["placed_count"] == 2
    merged_folder = outcome["session"]
    assert merged_folder.startswith("merged_scans--")
    assert (project / "scans" / merged_folder / "metadata.json").is_file()
    document = json.loads((project / "site.json").read_text(encoding="utf-8"))
    assert contracts.validate("site_geometry", document) == []
    assert document["sessions"][0]["folder"] == merged_folder
    assert (project / "site.glb").is_file()
    assert (project / "exports" / document["exports"]["skp"]).is_file()
    # The merged map is also the default explicit site-fit source.
    assert select_site_session(project).name == merged_folder
    assert select_site_session(project, requested=first.name).name == first.name
    again = auto_build_site(project)
    assert again == {"status": "skipped", "reason": "site_exists", "project": project.name}


def test_merged_refit_preserves_existing_fitting_params(tmp_path: Path) -> None:
    project, _first, _second = _project(tmp_path)
    assert auto_merge_project(project)["status"] == "merged"
    fitting = {
        "max_trunks": 2,
        "max_eccentricity": 1.5,
        "max_height_m": 12.0,
        "max_base_radius_m": 0.75,
        "trim": 0.995,
        "platform_height_m": None,
        "include_canopy": False,
        "include_planes": False,
        "ground_method": "lowest",
        "canopy_min_m": 2.0,
    }
    (project / "site.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "scan_type": "exterior",
                "sessions": [{"folder": "old-session--00000000", "session_id": "00000000-0000-4000-8000-000000000000"}],
                "ground": {"grid_m": 0.75},
                "fitting": fitting,
            }
        ),
        encoding="utf-8",
    )
    outcome = auto_build_site(project)
    assert outcome["status"] == "built", outcome
    assert outcome["refit_from_merged"] is True
    document = json.loads((project / "site.json").read_text(encoding="utf-8"))
    assert contracts.validate("site_geometry", document) == []
    assert document["fitting"] == fitting
    assert document["ground"]["grid_m"] == 0.75
    assert document["ground"]["method"] == "lowest"
    assert document["canopy"]["included"] is False
    assert document["canopy"]["faces"] == 0
    assert document["structures"] == []
    assert len(document["trees"]) <= 2
