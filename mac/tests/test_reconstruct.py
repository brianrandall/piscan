from __future__ import annotations

import math

import numpy as np
import pytest

from piscan.reconstruct import (
    GroundSurface,
    find_trunks,
    fit_ground,
    fit_planes,
    fit_trunk,
    trunk_solid,
)


def cylinder(
    *,
    centre=(1.0, 2.0),
    radius=0.25,
    z0=0.0,
    z1=4.0,
    taper=0.0,
    per_slice=90,
    step=0.1,
    noise=0.004,
    seed=1,
    arc=None,
):
    """Points on a cylinder's surface, optionally a partial arc."""

    rng = np.random.default_rng(seed)
    angles = np.linspace(0, 2 * math.pi, per_slice, endpoint=False)
    if arc is not None:
        angles = angles[: int(per_slice * arc)]
    rows = []
    for z in np.arange(z0, z1, step):
        r = radius + taper * (z - z0)
        for a in angles:
            rows.append(
                (
                    centre[0] + r * math.cos(a) + rng.normal(0, noise),
                    centre[1] + r * math.sin(a) + rng.normal(0, noise),
                    z + rng.normal(0, noise),
                )
            )
    return np.asarray(rows)


def foliage(centre=(1.0, 2.0), radius=0.9, z0=1.0, z1=5.0, n=6000, seed=2):
    """Vegetation: points scattered in a wide annulus above the trunk."""

    rng = np.random.default_rng(seed)
    angles = rng.uniform(0, 2 * math.pi, n)
    radii = rng.uniform(0.25, radius, n)
    z = rng.uniform(z0, z1, n)
    return np.column_stack(
        [centre[0] + radii * np.cos(angles), centre[1] + radii * np.sin(angles), z]
    )


def test_fits_a_clean_cylinder() -> None:
    points = cylinder()

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0, platform_height=2.4)

    assert fit is not None and fit.fitted
    assert fit.radius_at_base == pytest.approx(0.25, abs=0.015)
    assert fit.centre[0] == pytest.approx(1.0, abs=0.02)
    assert fit.centre[1] == pytest.approx(2.0, abs=0.02)
    assert fit.measured_top > 3.5
    assert fit.platform_measured is True
    assert fit.radius_at_platform == pytest.approx(0.25, abs=0.02)


def test_a_tapered_trunk_reports_its_taper() -> None:
    points = cylinder(radius=0.40, taper=-0.04)

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0, platform_height=3.0)

    assert fit is not None and fit.fitted
    assert fit.taper is not None
    assert fit.taper[1] < 0  # narrowing with height
    assert fit.radius_at_platform is not None
    assert fit.radius_at_platform < fit.radius_at_base


def test_foliage_stops_the_measured_zone_and_is_labelled_inferred() -> None:
    points = np.vstack([cylinder(z1=1.2), foliage(z0=1.2)])

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0, platform_height=3.5)

    assert fit is not None and fit.fitted
    # It must not claim to have measured up where the leaves are.
    assert fit.measured_top < 2.0
    assert fit.platform_measured is False
    assert fit.radius_at_platform is not None
    assert any("inferred" in note for note in fit.notes)


def test_a_partly_occluded_trunk_still_fits() -> None:
    points = cylinder(arc=0.45)  # seen from one side only

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0)

    assert fit is not None and fit.fitted
    assert fit.radius_at_base == pytest.approx(0.25, abs=0.02)
    assert min(item.coverage for item in fit.measured) < 0.7


def test_a_bush_is_not_a_trunk() -> None:
    points = foliage(radius=1.4, z0=0.2, z1=1.5, n=4000)

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0)

    # Either it refuses, or it reports a poor fit — it must not look confident.
    if fit is not None and fit.fitted:
        assert fit.measured_top is None or fit.measured_top < 1.0


def test_trunk_solid_splits_measured_from_inferred() -> None:
    points = np.vstack([cylinder(z1=1.2), foliage(z0=1.2)])
    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0, platform_height=4.0)
    assert fit is not None

    measured, inferred = trunk_solid(fit, top=4.0, inferred_tail=True)

    assert measured, "expected a measured solid"
    assert inferred, "expected an inferred upper taper"
    top_measured = max(v[2] for f in measured for v in f)
    assert top_measured <= fit.measured_top + 0.3
    assert max(v[2] for f in inferred for v in f) == pytest.approx(4.0, abs=0.3)


def test_ground_heightfield_recovers_a_slope() -> None:
    rng = np.random.default_rng(3)
    x = rng.uniform(0, 20, 20000)
    y = rng.uniform(0, 20, 20000)
    z = 0.05 * x - 0.02 * y + rng.normal(0, 0.01, len(x))
    points = np.column_stack([x, y, z])

    ground = fit_ground(points, grid=1.0)

    assert ground.z_at(2.0, 2.0) == pytest.approx(0.06, abs=0.08)
    assert ground.z_at(18.0, 18.0) == pytest.approx(0.54, abs=0.08)
    assert len(ground.faces()) > 100


def test_planes_find_a_wall() -> None:
    rng = np.random.default_rng(4)
    y = rng.uniform(0, 6, 3000)
    z = rng.uniform(0, 3, 3000)
    x = np.full(len(y), 5.0) + rng.normal(0, 0.01, len(y))
    wall = np.column_stack([x, y, z])
    floor = np.column_stack(
        [
            rng.uniform(0, 6, 3000),
            rng.uniform(0, 6, 3000),
            rng.normal(0, 0.01, 3000),
        ]
    )

    planes = fit_planes(np.vstack([wall, floor]), min_inliers=500)

    assert len(planes) >= 2
    normals = [np.abs(np.array(plane.normal)) for plane in planes]
    assert any(abs(n[0]) > 0.95 for n in normals)  # the wall faces x
    assert any(abs(n[2]) > 0.95 for n in normals)  # the floor faces z


def test_an_elliptical_trunk_is_not_forced_to_a_circle() -> None:
    """A redwood buttress is not round; the profile must show it."""

    rng = np.random.default_rng(7)
    rows = []
    for z in np.arange(0.2, 3.0, 0.1):
        for angle in np.linspace(0, 2 * math.pi, 120, endpoint=False):
            # 0.34 m across x, 0.20 m across y, mildly tapering with height.
            shrink = 1.0 - 0.05 * (z - 0.2)
            rows.append(
                (
                    0.34 * shrink * math.cos(angle) + rng.normal(0, 0.004),
                    0.20 * shrink * math.sin(angle) + rng.normal(0, 0.004),
                    z + rng.normal(0, 0.004),
                )
            )

    fit = fit_trunk(np.asarray(rows), (0.0, 0.0), ground_z=0.0)

    assert fit is not None and fit.fitted
    eccentricities = [item.eccentricity for item in fit.measured]
    assert max(eccentricities) > 1.3
    widest = max(fit.measured, key=lambda item: item.eccentricity)
    assert widest.profile is not None
    assert max(widest.profile) / min(widest.profile) > 1.3


def test_ground_can_use_csf() -> None:
    pytest.importorskip("CSF")

    rng = np.random.default_rng(8)
    plane = np.column_stack(
        [rng.uniform(-8, 8, 6000), rng.uniform(-8, 8, 6000), rng.normal(0, 0.01, 6000)]
    )
    bushes = np.column_stack(
        [
            rng.uniform(-8, 8, 3000),
            rng.uniform(-8, 8, 3000),
            rng.uniform(0.4, 1.6, 3000),
        ]
    )

    ground = fit_ground(np.vstack([plane, bushes]), grid=1.0, method="csf")

    assert ground.method == "csf"
    # A bush must not become terrain.
    assert ground.z_max < 0.4
    assert 0.0 <= ground.interpolated <= 1.0


def test_ground_falls_back_to_lowest_without_csf() -> None:
    rng = np.random.default_rng(9)
    points = np.column_stack(
        [rng.uniform(0, 10, 2000), rng.uniform(0, 10, 2000), rng.normal(0, 0.01, 2000)]
    )
    ground = fit_ground(points, grid=1.0, method="lowest")
    assert ground.method == "lowest"


def test_filter_structure_planes_drops_terrain_like_sheets() -> None:
    from piscan.reconstruct import GroundSurface, PlaneFit, filter_structure_planes

    ground = GroundSurface(
        grid=1.0,
        heights=np.zeros((20, 20)),
        origin=(0, 0),
        covered=np.ones((20, 20), dtype=bool),
        z_min=0.0,
        z_max=0.0,
    )

    def plane(normal, corners, offset=0.0):
        return PlaneFit(
            normal=tuple(normal),
            offset=offset,
            inliers=1000,
            points=10000,
            residual=0.01,
            corners=corners,
        )

    huge_terrain = plane(
        [0.0, 0.0, 1.0],
        [[0, 0, 0], [40, 0, 0], [40, 30, 0], [0, 30, 0]],
    )
    ground_level_local = plane(
        [0.0, 0.0, 1.0],
        [[2, 2, 0.2], [8, 2, 0.2], [8, 8, 0.2], [2, 8, 0.2]],
        offset=-0.2,
    )
    raised_deck = plane(
        [0.0, 0.0, 1.0],
        [[2, 2, 2.5], [8, 2, 2.5], [8, 8, 2.5], [2, 8, 2.5]],
        offset=-2.5,
    )
    wall = plane(
        [1.0, 0.0, 0.0],
        [[3, 0, 0], [3, 6, 0], [3, 6, 3], [3, 0, 3]],
    )

    kept = filter_structure_planes(
        [huge_terrain, ground_level_local, raised_deck, wall], ground
    )

    assert kept == [raised_deck, wall]


def test_fits_a_large_redwood_diameter_over_two_metres() -> None:
    points = cylinder(radius=1.35, z1=25.0, per_slice=90)

    fit = fit_trunk(points, (1.0, 2.0), region_radius=4.0, ground_z=0.0, platform_height=10.0)

    assert fit is not None and fit.fitted
    assert fit.radius_at_base == pytest.approx(1.35, abs=0.03)
    assert fit.measured_top > 9.0
    assert fit.platform_measured is True


def test_platform_above_the_last_measured_slice_is_inferred() -> None:
    points = cylinder(z1=3.05)

    fit = fit_trunk(points, (1.0, 2.0), ground_z=0.0, platform_height=3.1)

    assert fit is not None and fit.fitted
    assert fit.measured_top == pytest.approx(3.0, abs=0.05)
    assert fit.platform_measured is False
    assert fit.radius_at_platform is not None


def test_closely_spaced_trunks_in_a_row_are_each_fitted() -> None:
    """Adjacent redwoods must not be swallowed by the neighbour's 3 m box."""

    rng = np.random.default_rng(11)
    centres = [(-3.6, 0.0), (-1.2, 0.0), (1.2, 0.0), (3.6, 0.0)]
    angles = np.linspace(0, 2 * math.pi, 40, endpoint=False)
    rows = []
    for cx, cy in centres:
        for z in np.arange(0.25, 6.0, 0.15):
            radius = 0.36 - 0.008 * z
            for angle in angles:
                rows.append(
                    (
                        cx + radius * math.cos(angle) + rng.normal(0, 0.004),
                        cy + radius * math.sin(angle) + rng.normal(0, 0.004),
                        z + rng.normal(0, 0.004),
                    )
                )
    # Foliage/branch clutter between the stems.
    rows.extend(
        zip(
            rng.uniform(-5, 5, 2500),
            rng.uniform(-0.9, 0.9, 2500),
            rng.uniform(0.6, 2.4, 2500),
        )
    )
    points = np.asarray(rows)
    ground = GroundSurface(
        grid=1.0,
        heights=np.zeros((20, 20)),
        origin=(-10, -10),
        covered=np.ones((20, 20), dtype=bool),
        z_min=0.0,
        z_max=0.0,
    )

    fits = find_trunks(
        points,
        ground,
        max_base_radius=2.0,
        max_height=10.0,
        max_eccentricity=2.0,
    )

    assert len(fits) == len(centres)
    for cx, cy in centres:
        nearest = min(fits, key=lambda fit: math.hypot(fit.centre[0] - cx, fit.centre[1] - cy))
        assert math.hypot(nearest.centre[0] - cx, nearest.centre[1] - cy) < 0.15
        assert nearest.radius_at_base == pytest.approx(0.35, abs=0.06)


def test_a_wide_low_blob_is_not_a_trunk() -> None:
    """A planters/rocks/bush: circular in plan but shorter than it is wide."""

    rng = np.random.default_rng(3)
    angles = np.linspace(0, 2 * math.pi, 80, endpoint=False)
    rows = []
    for z in np.arange(0.2, 1.5, 0.1):
        radius = 1.1 - 0.05 * (z - 0.2)
        for angle in angles:
            rows.append(
                (
                    radius * math.cos(angle) + rng.normal(0, 0.004),
                    radius * math.sin(angle) + rng.normal(0, 0.004),
                    z + rng.normal(0, 0.004),
                )
            )
    points = np.asarray(rows)
    ground = GroundSurface(
        grid=1.0,
        heights=np.zeros((20, 20)),
        origin=(-10, -10),
        covered=np.ones((20, 20), dtype=bool),
        z_min=0.0,
        z_max=0.0,
    )

    assert find_trunks(points, ground, max_base_radius=2.0, max_height=10.0) == []
