"""Reconstruct CAD geometry from scan measurements.

The scan is measurement data; the model is a small number of fitted solids.
This module does the fitting, and reports the evidence behind every solid:

* **trunk** — horizontal slices, RANSAC circle per slice, robust taper. The
  measured zone is where slices actually fit; anything above it is *inferred*
  and labelled as such, never presented as measured.
* **ground** — a heightfield from the lowest return per cell.
* **planes** — RANSAC for decks, walls and roofs.

A leafy park scan only exposes the trunk up to about a metre; the fit says so
and stops claiming beyond it. That distinction is the whole point: a model you
can trust is one that tells you which parts were measured.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

#: A slice is accepted when the circle explains at least this share of it.
MIN_INLIER_RATIO = 0.30
MIN_INLIERS = 8
DEFAULT_TOLERANCE = 0.03
DEFAULT_STEP = 0.20
DEFAULT_REGION_RADIUS = 1.5
DEFAULT_MAX_HEIGHT = 30.0
DEFAULT_MAX_RADIUS = 3.0
#: How many consecutive rejected slices end the measured zone.
MAX_MISSES = 2


def circle_from_three(p0, p1, p2):
    ax, ay = p0
    bx, by = p1
    cx, cy = p2
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


def algebraic_circle(xy: np.ndarray):
    x, y = xy[:, 0], xy[:, 1]
    A = np.column_stack([2 * x, 2 * y, np.ones(len(x))])
    b = x * x + y * y
    (cx, cy, c), *_ = np.linalg.lstsq(A, b, rcond=None)
    r2 = c + cx * cx + cy * cy
    if r2 <= 0 or not np.isfinite(r2):
        return None
    return float(cx), float(cy), float(math.sqrt(r2))


def ransac_circle(
    xy: np.ndarray,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    iterations: int = 96,
    seed: int = 0,
    max_radius: float = DEFAULT_MAX_RADIUS,
):
    """Best circle through *xy*, or None. Returns (cx, cy, r, inlier_mask)."""

    n = len(xy)
    if n < 6:
        return None
    rng = np.random.default_rng(seed)
    best = None
    best_count = 0

    for _ in range(iterations):
        picks = rng.choice(n, 3, replace=False)
        fit = circle_from_three(xy[picks[0]], xy[picks[1]], xy[picks[2]])
        if fit is None:
            continue
        cx, cy, r = fit
        if not (0.02 <= r <= max_radius):
            continue
        distance = np.abs(np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) - r)
        count = int((distance <= tolerance).sum())
        if count > best_count:
            best_count, best = count, (cx, cy, r, distance <= tolerance)

    if best is None or best_count < MIN_INLIERS:
        return None

    cx, cy, r, mask = best
    refined = algebraic_circle(xy[mask])
    if refined is not None and 0.02 <= refined[2] <= max_radius:
        cx, cy, r = refined
        distance = np.abs(np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) - r)
        mask = distance <= tolerance
    return float(cx), float(cy), float(r), mask


@dataclass
class Slice:
    z: float
    centre: tuple[float, float] | None
    radius: float | None
    points: int
    inliers: int
    tolerance: float
    coverage: float  # share of the circle seen, 0..1
    residual: float | None
    #: Radius per angular bin around the centre — the fitted cross-section.
    #: A redwood buttress is not a circle, so this is what gets lofted.
    profile: list[float] | None = None
    eccentricity: float = 1.0

    @property
    def ratio(self) -> float:
        return self.inliers / self.points if self.points else 0.0


@dataclass
class TrunkFit:
    centre: tuple[float, float]
    ground_z: float
    slices: list[Slice] = field(default_factory=list)
    measured: list[Slice] = field(default_factory=list)
    radius_at_base: float | None = None
    measured_top: float | None = None
    taper: tuple[float, float] | None = None  # radius = a + b*z
    platform_height: float | None = None
    radius_at_platform: float | None = None
    platform_measured: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def fitted(self) -> bool:
        return (
            len(self.measured) >= 3
            and self.measured_span >= 0.4
            and self.radius_at_base is not None
            and 0.02 <= self.radius_at_base <= DEFAULT_MAX_RADIUS
        )

    @property
    def measured_span(self) -> float:
        if not self.measured:
            return 0.0
        return self.measured[-1].z - self.measured[0].z + DEFAULT_STEP

    def as_dict(self) -> dict:
        return {
            "centre": [round(v, 3) for v in self.centre],
            "ground_z": round(self.ground_z, 3),
            "fitted": self.fitted,
            "radius_at_base_m": None if self.radius_at_base is None else round(self.radius_at_base, 3),
            "measured_top_z": None if self.measured_top is None else round(self.measured_top, 2),
            "slices_total": len(self.slices),
            "slices_measured": len(self.measured),
            "taper_per_m": None if self.taper is None else round(self.taper[1], 4),
            "platform": {
                "height_m": self.platform_height,
                "radius_m": None
                if self.radius_at_platform is None
                else round(self.radius_at_platform, 3),
                "measured": self.platform_measured,
            },
            "notes": self.notes,
        }

    def radius_at(self, z: float) -> tuple[float | None, bool]:
        """Radius at height *z*, and whether it was measured there."""

        if self.radius_at_base is None:
            return None, False
        for item in self.measured:
            if abs(item.z - z) <= DEFAULT_TOLERANCE:
                return item.radius, True
        if self.taper is not None:
            raw = self.taper[0] + self.taper[1] * z
            floor = (self.radius_at_base or 0.05) * 0.6
            ceiling = (self.radius_at_base or 0.05) * 1.2
            return float(np.clip(raw, floor, ceiling)), False
        return self.radius_at_base, False


PROFILE_BINS = 16


def radial_profile(
    centre: tuple[float, float],
    xy: np.ndarray,
    mask: np.ndarray,
    *,
    bins: int = PROFILE_BINS,
) -> tuple[list[float], float]:
    """Radius per angular bin — the fitted cross-section of one slice.

    Bins need real support: a single stray point near the axis must not become
    a notch in the trunk, so a bin is only trusted with several points and the
    rest is interpolated around the circle. Returns the profile and its
    eccentricity (max/min): 1.0 is a circle, larger is a buttress or a flute.
    """

    if not mask.any():
        return [], 1.0

    dx = xy[mask][:, 0] - centre[0]
    dy = xy[mask][:, 1] - centre[1]
    angles = np.arctan2(dy, dx)
    radii = np.hypot(dx, dy)
    # ring_points and the 2D section viewer use +X as bin zero.
    # Assign to the closest ray, including across the 0/2*pi seam.
    index = np.floor(angles * bins / (2 * np.pi) + 0.5).astype(int) % bins

    values = np.full(bins, np.nan)
    for b in range(bins):
        selected = radii[index == b]
        if len(selected) >= 2:
            values[b] = float(np.percentile(selected, 75))

    known = ~np.isnan(values)
    if known.sum() < 4:
        if known.any():
            values[:] = np.nanmean(values)
            return [round(float(v), 4) for v in values], 1.0
        return [], 1.0

    x = np.arange(bins, dtype=float)
    xk = np.concatenate([x[known] - bins, x[known], x[known] + bins])
    vk = np.tile(values[known], 3)
    filled = np.interp(x, xk, vk)
    values = (filled + np.roll(filled, 1) + np.roll(filled, -1)) / 3.0

    eccentricity = float(values.max() / max(values.min(), 1e-6))
    return [round(float(v), 4) for v in values], eccentricity


def _angular_coverage(centre, xy, mask, bins: int = 18) -> float:
    if not mask.any():
        return 0.0
    angles = np.arctan2(xy[mask][:, 1] - centre[1], xy[mask][:, 0] - centre[0])
    occupied = np.unique(((angles + np.pi) / (2 * np.pi) * bins).astype(int) % bins)
    return len(occupied) / bins


def fit_trunk(
    points: np.ndarray,
    centre: tuple[float, float],
    *,
    region_radius: float = DEFAULT_REGION_RADIUS,
    ground_z: float | None = None,
    step: float = DEFAULT_STEP,
    max_height: float = DEFAULT_MAX_HEIGHT,
    max_radius: float = DEFAULT_MAX_RADIUS,
    platform_height: float | None = None,
    tolerance: float = DEFAULT_TOLERANCE,
    seed: int = 0,
) -> TrunkFit | None:
    """Fit a tapered trunk around a region, and say where it stops being measured."""

    xyz = np.asarray(points, dtype=np.float64)
    cx, cy = float(centre[0]), float(centre[1])
    near = xyz[
        (np.abs(xyz[:, 0] - cx) <= region_radius)
        & (np.abs(xyz[:, 1] - cy) <= region_radius)
    ]
    if len(near) < 40:
        return None
    if ground_z is None:
        ground_z = float(np.percentile(near[:, 2], 2))
    base = float(ground_z)

    fit = TrunkFit(
        centre=(cx, cy),
        ground_z=base,
        platform_height=platform_height,
    )

    misses = 0
    stop = False
    for z in np.arange(base + step, base + max_height + step, step):
        band = near[(near[:, 2] >= z) & (near[:, 2] < z + step)]
        if len(band) < 8:
            fit.slices.append(Slice(z, None, None, len(band), 0, tolerance, 0.0, None))
            misses = 0 if not fit.measured else misses + 1
            if fit.measured and misses >= MAX_MISSES:
                stop = True
            if stop:
                break
            continue

        result = ransac_circle(
            band[:, :2],
            tolerance=tolerance,
            seed=seed + abs(int(round(z * 100))),
            max_radius=max_radius,
        )
        if result is None:
            fit.slices.append(Slice(z, None, None, len(band), 0, tolerance, 0.0, None))
            misses += 1
        else:
            fx, fy, radius, mask = result
            # How much of the stem we actually see: measured on every
            # plausible point, not on the circle inliers (an ellipse keeps only
            # part of its ring inside a circle test).
            limit = max(radius * 1.8, radius + tolerance * 2)
            distances = np.hypot(band[:, 0] - fx, band[:, 1] - fy)
            plausible = distances <= limit
            coverage = _angular_coverage((fx, fy), band[:, :2], plausible)
            distance = np.abs(np.hypot(band[mask, 0] - fx, band[mask, 1] - fy) - radius)
            # Profile from every plausible trunk point, not just the circle
            # inliers: an ellipse's extremes are precisely what a circle
            # inlier test throws away.
            centre_for_profile = (fx, fy)
            if coverage >= 0.7 and plausible.sum() >= 12:
                # A full ring: its centroid is the true centre, which a circle
                # fit to an ellipse does not give. On a partial arc that would
                # be biased, so it is only used when most of the ring is seen.
                cx2 = float(band[plausible, 0].mean())
                cy2 = float(band[plausible, 1].mean())
                distances2 = np.hypot(band[:, 0] - cx2, band[:, 1] - cy2)
                plausible = distances2 <= limit
                centre_for_profile = (cx2, cy2)
            profile, eccentricity = radial_profile(
                centre_for_profile, band[:, :2], plausible
            )
            item = Slice(
                z=float(z),
                centre=(fx, fy),
                radius=radius,
                points=len(band),
                inliers=int(mask.sum()),
                tolerance=tolerance,
                coverage=coverage,
                residual=float(np.median(distance)),
                profile=profile or None,
                eccentricity=eccentricity,
            )
            fit.slices.append(item)
            good = item.ratio >= MIN_INLIER_RATIO and coverage >= 0.15
            if good:
                fit.measured.append(item)
                misses = 0
            else:
                misses += 1

        if fit.measured and misses >= MAX_MISSES:
            break

    if not fit.measured:
        return None

    # Smooth the measured sequence: slice-to-slice jitter must not become
    # facets in the loft. Centres and profiles are averaged over neighbours.
    if len(fit.measured) >= 3:
        centres = np.array([item.centre for item in fit.measured], dtype=float)
        smoothed = centres.copy()
        for index in range(1, len(centres) - 1):
            smoothed[index] = (centres[index - 1] + 2 * centres[index] + centres[index + 1]) / 4
        for item, centre in zip(fit.measured, smoothed):
            item.centre = (float(centre[0]), float(centre[1]))

        profiles = [item.profile for item in fit.measured]
        if all(profiles):
            matrix = np.array(profiles, dtype=float)
            for index in range(1, len(matrix) - 1):
                matrix[index] = (
                    matrix[index - 1] + 2 * matrix[index] + matrix[index + 1]
                ) / 4
            for item, row in zip(fit.measured, matrix):
                item.profile = [round(float(v), 4) for v in row]
                item.radius = float(row.mean())
                item.eccentricity = float(row.max() / max(row.min(), 1e-6))

    # Base radius from the lowest few accepted slices, not from a taper
    # intercept: foliage creeping into the top slices would skew an intercept.
    lowest = fit.measured[: min(3, len(fit.measured))]
    fit.radius_at_base = float(np.median([item.radius for item in lowest]))
    fit.measured_top = fit.measured[-1].z
    fit.centre = (
        float(np.median([item.centre[0] for item in fit.measured])),
        float(np.median([item.centre[1] for item in fit.measured])),
    )

    if len(fit.measured) >= 3:
        zs = np.array([item.z for item in fit.measured])
        rs = np.array([item.radius for item in fit.measured])
        raw_slope = float(np.polyfit(zs, rs, 1)[0])
        if raw_slope > 0.02:
            fit.notes.append(
                "radius grows with height inside the measured zone — foliage or "
                "branches are probably included; trust the base, not the taper"
            )
        # A trunk never widens upward. Anchor the taper at the top measured
        # slice so the inferred extension continues from what was measured.
        slope = float(np.clip(raw_slope, -0.03, 0.0))
        top_z = fit.measured[-1].z
        top_r = fit.measured[-1].radius
        fit.taper = (top_r - slope * top_z, slope)

    if platform_height is not None:
        absolute = base + platform_height
        radius, measured = fit.radius_at(absolute)
        fit.radius_at_platform = radius
        fit.platform_measured = measured

    fit.notes.append(
        f"measured from {fit.measured[0].z:.2f} m to {fit.measured_top:.2f} m "
        f"({len(fit.measured)}/{len(fit.slices)} slices)"
    )
    if platform_height is not None and not fit.platform_measured:
        fit.notes.append(
            f"platform at {platform_height:.2f} m is inferred from the taper, "
            "not measured"
        )
    return fit


def trunk_solid(
    fit: TrunkFit, *, top: float | None = None, sides: int = 16, inferred_tail: bool = False
) -> tuple[list[list[tuple[float, float, float]]], list[list[tuple[float, float, float]]]]:
    """Lofted tapered solid from a trunk fit.

    Returns ``(measured_faces, inferred_faces)`` so an exporter can put the part
    that was measured on one layer and the guessed upper taper on another.
    """

    if not fit.fitted:
        return [], []

    rings = [(item.z, item.radius) for item in fit.measured]
    stop = top if top is not None else fit.measured_top or rings[-1][0]

    measured: list[list[tuple[float, float, float]]] = []
    inferred: list[list[tuple[float, float, float]]] = []

    def ring_points(z: float, profile, centre, radius: float):
        values = profile if profile else [radius] * sides
        return [
            (
                centre[0] + values[i % len(values)] * math.cos(2 * math.pi * i / sides),
                centre[1] + values[i % len(values)] * math.sin(2 * math.pi * i / sides),
                z,
            )
            for i in range(sides)
        ]

    def band(lower, upper, target):
        # Triangles, not quads: with a radial profile the two rings generally
        # differ in radius, so a four-point band is twisted and openSkp refuses
        # non-planar faces.
        for i in range(sides):
            j = (i + 1) % sides
            target.append([lower[i], lower[j], upper[j]])
            target.append([lower[i], upper[j], upper[i]])

    previous = ring_points(rings[0][0], fit.measured[0].profile, fit.measured[0].centre, rings[0][1])
    for item in fit.measured[1:]:
        if item.z > stop:
            break
        current = ring_points(item.z, item.profile, item.centre, item.radius)
        band(previous, current, measured)
        previous = current

    measured.append(
        ring_points(rings[0][0], fit.measured[0].profile, fit.measured[0].centre, rings[0][1])[::-1]
    )  # base cap

    if inferred_tail and fit.taper is not None and stop > (fit.measured_top or 0):
        last_z, last_r = fit.measured_top, fit.radius_at_base
        radius, _ = fit.radius_at(last_z)
        z = last_z
        previous_ring = ring_points(z, None, fit.centre, radius)
        while z < stop:
            nxt = min(stop, z + DEFAULT_STEP)
            r_next, _ = fit.radius_at(nxt)
            next_ring = ring_points(nxt, None, fit.centre, r_next)
            band(previous_ring, next_ring, inferred)
            previous_ring = next_ring
            z, radius = nxt, r_next
        inferred.append(ring_points(stop, None, fit.centre, radius))

    return measured, inferred


def find_trunks(
    points: np.ndarray,
    ground: "GroundSurface",
    *,
    band: tuple[float, float] = (0.5, 2.5),
    cell: float = 0.20,
    min_points: int = 120,
    max_spread: float = 0.45,
    min_separation: float = 2.0,
    min_span: float = 1.2,
    max_base_radius: float = 2.0,
    min_coverage: float = 0.35,
    max_eccentricity: float = 2.0,
    max_height: float = DEFAULT_MAX_HEIGHT,
    max_radius: float = DEFAULT_MAX_RADIUS,
    platform_height: float | None = None,
    limit: int = 60,
) -> list["TrunkFit"]:
    """Candidate trunks: dense, tight vertical clusters just above the ground.

    Deliberately conservative — a bush fails the tightness test, and the caller
    is expected to approve what it returns. ``max_eccentricity`` rejects
    candidates whose measured sections are too far from round (foliage/branches
    rather than a stem); set it higher if a real irregular trunk is rejected.
    """

    xyz = np.asarray(points, dtype=np.float64)
    ij = np.floor(xyz[:, :2] / cell).astype(np.int64)
    origin = ij.min(axis=0) - 1
    local = ij - origin
    shape = tuple(int(v) for v in local.max(axis=0) + 2)

    heights = np.full(shape, np.nan)
    covered = ground.covered
    for i in range(shape[0]):
        for j in range(shape[1]):
            x = (origin[0] + i + 0.5) * cell
            y = (origin[1] + j + 0.5) * cell
            ii = int(math.floor(x / ground.grid) - ground.origin[0])
            jj = int(math.floor(y / ground.grid) - ground.origin[1])
            if 0 <= ii < heights.shape[0] and 0 <= jj < heights.shape[1]:
                heights[i, j] = ground.heights[ii, jj]

    if np.isnan(heights).all():
        return []
    heights = np.nan_to_num(heights, nan=float(np.nanmedian(heights)))

    z = xyz[:, 2]
    cell_z = heights[local[:, 0], local[:, 1]]
    relative = z - cell_z
    low = (relative >= band[0]) & (relative <= band[1])

    density = np.zeros(shape)
    np.add.at(density, (local[low, 0], local[low, 1]), 1)
    smooth = ndimage.gaussian_filter(density, sigma=1.2)
    peaks = (smooth == ndimage.maximum_filter(smooth, size=max(1, int(round(min_separation / cell))))) & (smooth > 1)

    fits: list[TrunkFit] = []
    centres: list[tuple[float, float]] = []
    fitted_centres: list[tuple[float, float]] = []
    # A trunk fit used to look at everything within max_base_radius + 1 m
    # (3 m by default). In a row of redwoods that box holds several stems;
    # each slice's inlier ratio is diluted and the circle latches onto a
    # neighbour. Start with a tight box and widen only if a tight fit fails
    # (a genuinely large buttress needs the wider box).
    radii = [
        radius
        for radius in (1.0, 1.2, 1.4, 1.6, 2.0, 2.5, 3.0)
        if radius <= max(DEFAULT_REGION_RADIUS, max_base_radius + 0.5)
    ]
    for i, j in sorted(zip(*np.nonzero(peaks)), key=lambda p: -smooth[p]):
        cx = (origin[0] + i + 0.5) * cell
        cy = (origin[1] + j + 0.5) * cell
        if any(math.hypot(cx - a, cy - b) < min_separation for a, b in centres):
            continue

        band_points = xyz[low]
        near = band_points[
            (np.abs(band_points[:, 0] - cx) < 0.5) & (np.abs(band_points[:, 1] - cy) < 0.5)
        ]
        if len(near) < min_points:
            continue
        spread = float(np.sqrt(((near[:, :2] - near[:, :2].mean(axis=0)) ** 2).sum(axis=1).mean()))
        if spread > max_spread:
            continue

        accepted: TrunkFit | None = None
        for radius in radii:
            fit = fit_trunk(
                xyz,
                (float(near[:, 0].mean()), float(near[:, 1].mean())),
                region_radius=radius,
                ground_z=ground.z_at(cx, cy),
                max_height=max_height,
                max_radius=max_radius,
                platform_height=platform_height,
            )
            if fit is None or not fit.fitted:
                continue
            if fit.measured_span < min_span:
                continue
            base_radius = fit.radius_at_base or 0.0
            if base_radius > max_base_radius:
                continue
            # A low wide blob (shrub, rock, planter) can look circular in a
            # slice; a stem is at least measured taller than its own diameter.
            if fit.measured_span < max(min_span, 2.0 * base_radius):
                continue
            if np.mean([item.coverage for item in fit.measured]) < min_coverage:
                continue
            if max_eccentricity is not None and any(
                (item.eccentricity or 0.0) > max_eccentricity for item in fit.measured
            ):
                continue
            accepted = fit
            break
        if accepted is None:
            continue
        if any(math.hypot(accepted.centre[0] - a, accepted.centre[1] - b) < 0.8 for a, b in fitted_centres):
            continue
        centres.append((cx, cy))
        fitted_centres.append(accepted.centre)
        fits.append(accepted)
        if len(fits) >= limit:
            break

    return fits


# --------------------------------------------------------------------------- #
# ground
# --------------------------------------------------------------------------- #


@dataclass
class GroundSurface:
    grid: float
    heights: np.ndarray
    origin: tuple[float, float]
    covered: np.ndarray
    z_min: float = 0.0
    z_max: float = 0.0
    interpolated: float = 0.0
    method: str = "lowest"

    def z_at(self, x: float, y: float) -> float | None:
        i = int(math.floor(x / self.grid) - self.origin[0])
        j = int(math.floor(y / self.grid) - self.origin[1])
        if 0 <= i < self.heights.shape[0] and 0 <= j < self.heights.shape[1]:
            return float(self.heights[i, j])
        return None

    def faces(self) -> list[list[tuple[float, float, float]]]:
        from .mesh import grid_quad_faces

        return grid_quad_faces(
            self.heights, self.covered, self.origin, self.grid
        )


def _csf_ground_mask(points: np.ndarray, *, downsample: float = 0.25) -> np.ndarray | None:
    """Ground points via Cloth Simulation Filtering, or None if unavailable.

    CSF hangs a cloth above an inverted copy of the cloud and lets it settle, so
    a bush or a rock does not become terrain the way it does with "lowest point
    per cell".
    """

    try:
        import CSF  # type: ignore
    except ImportError:
        return None

    xyz = np.asarray(points, dtype=np.float64)
    keep = np.ones(len(xyz), dtype=bool)
    if downsample > 0:
        cells = np.floor(xyz / downsample).astype(np.int64)
        _, first = np.unique(cells, axis=0, return_index=True)
        keep = np.zeros(len(xyz), dtype=bool)
        keep[first] = True
    sample = xyz[keep]

    import contextlib
    import os

    filter_ = CSF.CSF()
    filter_.params.cloth_resolution = max(0.5, downsample * 2 if downsample else 1.0)
    filter_.params.rigidness = 2
    filter_.params.class_threshold = 0.5
    filter_.params.time_step = 0.65
    filter_.setPointCloud(sample.tolist())

    ground = CSF.VecInt()
    off_ground = CSF.VecInt()
    # The library prints progress straight to stdout; keep it out of our output.
    saved = os.dup(1)
    try:
        with open(os.devnull, "w") as devnull:
            os.dup2(devnull.fileno(), 1)
            filter_.do_filtering(ground, off_ground)
    finally:
        os.dup2(saved, 1)
        os.close(saved)

    index = np.array(list(ground), dtype=np.int64)
    mask = np.zeros(len(xyz), dtype=bool)
    mask[np.flatnonzero(keep)[index]] = True
    return mask


def fit_ground(
    points: np.ndarray,
    *,
    grid: float = 0.5,
    margin: float = 3.0,
    method: str = "csf",
) -> GroundSurface:
    """Terrain heightfield, by default from CSF-classified ground points."""

    xyz = np.asarray(points, dtype=np.float64)
    ground_mask = _csf_ground_mask(xyz) if method == "csf" else None
    if ground_mask is not None and ground_mask.sum() >= 100:
        method_used = "csf"
        source = xyz[ground_mask]
    else:
        method_used = "lowest"
        source = xyz
    origin = np.floor(xyz[:, :2].min(axis=0) / grid).astype(np.int64) - 1
    ij = np.floor(xyz[:, :2] / grid).astype(np.int64) - origin
    shape = tuple(int(v) for v in ij.max(axis=0) + 2)

    count = np.zeros(shape, dtype=np.int32)
    low = np.full(shape, np.inf)
    np.add.at(count, (ij[:, 0], ij[:, 1]), 1)
    np.minimum.at(low, (ij[:, 0], ij[:, 1]), xyz[:, 2])
    data = count > 0

    if method_used == "csf":
        # Recompute the cells from ground points only, but keep the same grid so
        # the footprint still matches the whole scan.
        ground_count = np.zeros(shape, dtype=np.int32)
        ground_low = np.full(shape, np.inf)
        gij = np.floor(source[:, :2] / grid).astype(np.int64) - origin
        np.add.at(ground_count, (gij[:, 0], gij[:, 1]), 1)
        np.minimum.at(ground_low, (gij[:, 0], gij[:, 1]), source[:, 2])
        has_ground = ground_count > 0
        low = np.where(has_ground, ground_low, low)
        data = has_ground

    heights = low.copy()
    heights[~data] = np.nan
    filled = heights.copy()
    if (~data).any():
        indices = ndimage.distance_transform_edt(~data, return_distances=False, return_indices=True)
        filled[~data] = filled[tuple(indices[:, ~data])]
    filled = ndimage.median_filter(filled, size=3)
    filled = ndimage.gaussian_filter(filled, sigma=1.5)

    distance = ndimage.distance_transform_edt(~data)
    covered = distance <= margin / grid

    any_cells = count > 0
    interpolated = float(
        ((any_cells & ~data).sum() / max(1, any_cells.sum()))
    )

    return GroundSurface(
        grid=grid,
        heights=filled,
        origin=(int(origin[0]), int(origin[1])),
        covered=covered,
        z_min=float(np.nanmin(filled)),
        z_max=float(np.nanmax(filled)),
        interpolated=interpolated,
        method=method_used,
    )


# --------------------------------------------------------------------------- #
# planes
# --------------------------------------------------------------------------- #


@dataclass
class PlaneFit:
    normal: tuple[float, float, float]
    offset: float
    inliers: int
    points: int
    residual: float
    corners: list[tuple[float, float, float]]

    def as_dict(self) -> dict:
        return {
            "normal": [round(v, 3) for v in self.normal],
            "offset_m": round(self.offset, 3),
            "inliers": self.inliers,
            "ratio": round(self.inliers / self.points, 3) if self.points else 0.0,
            "residual_m": round(self.residual, 3),
        }


def fit_planes(
    points: np.ndarray,
    *,
    tolerance: float = 0.04,
    max_planes: int = 6,
    min_inliers: int = 400,
    seed: int = 0,
) -> list[PlaneFit]:
    """RANSAC planes for structures: decks, walls, roofs."""

    xyz = np.asarray(points, dtype=np.float64)
    remaining = xyz.copy()
    planes: list[PlaneFit] = []
    rng = np.random.default_rng(seed)

    for _ in range(max_planes):
        if len(remaining) < min_inliers:
            break
        best = None
        best_count = 0
        for _ in range(96):
            picks = rng.choice(len(remaining), 3, replace=False)
            p0, p1, p2 = remaining[picks]
            normal = np.cross(p1 - p0, p2 - p0)
            norm = np.linalg.norm(normal)
            if norm < 1e-9:
                continue
            normal = normal / norm
            distance = np.abs((remaining - p0) @ normal)
            count = int((distance <= tolerance).sum())
            if count > best_count:
                best_count, best = count, (normal, p0)
        if best is None or best_count < min_inliers:
            break
        normal, p0 = best
        distance = np.abs((remaining - p0) @ normal)
        mask = distance <= tolerance
        subset = remaining[mask]
        centre = subset.mean(axis=0)
        _, _, vt = np.linalg.svd(subset - centre, full_matrices=False)
        normal = vt[2]
        offset = float(centre @ normal)

        # corners: the extent of the inliers in the plane's own basis
        u = np.cross(normal, [0.0, 0.0, 1.0])
        if np.linalg.norm(u) < 1e-6:
            u = np.cross(normal, [0.0, 1.0, 0.0])
        u = u / np.linalg.norm(u)
        v = np.cross(normal, u)
        local = subset - centre
        a = local @ u
        b = local @ v
        raw_corners = [
            centre + u * a.min() + v * b.min(),
            centre + u * a.max() + v * b.min(),
            centre + u * a.max() + v * b.max(),
            centre + u * a.min() + v * b.max(),
        ]
        # Snap exactly onto the plane: openSkp rejects a face that is even a
        # fraction of a millimetre out, and float arithmetic drifts.
        corners = [
            tuple(
                (
                    corner
                    - normal * float(np.dot(corner - centre, normal))
                ).tolist()
            )
            for corner in raw_corners
        ]
        planes.append(
            PlaneFit(
                normal=tuple(float(x) for x in normal),
                offset=offset,
                inliers=int(mask.sum()),
                points=len(remaining),
                residual=float(np.median(distance[mask])),
                corners=[tuple(float(c) for c in corner) for corner in corners],
            )
        )
        remaining = remaining[~mask]

    return planes


def filter_structure_planes(
    planes: list[PlaneFit],
    ground: GroundSurface,
    *,
    max_horizontal_span: float = 30.0,
    min_above_ground: float = 1.0,
) -> list[PlaneFit]:
    """Drop terrain-like fitted planes from the structures layer.

    RANSAC on a large site readily finds near-horizontal planes spanning the
    whole terrain scan. Those are terrain, not decks/roofs: a horizontal plane
    must be reasonably local and sit at least ``min_above_ground`` above the
    local ground surface. Vertical walls (normal.z < 0.9) pass through.
    """

    kept: list[PlaneFit] = []
    for plane in planes:
        if abs(plane.normal[2]) >= 0.9:
            xs = [corner[0] for corner in plane.corners]
            ys = [corner[1] for corner in plane.corners]
            zs = [corner[2] for corner in plane.corners]
            if max(max(xs) - min(xs), max(ys) - min(ys)) > max_horizontal_span:
                continue
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)
            cz = sum(zs) / len(zs)
            local_ground = ground.z_at(cx, cy)
            if local_ground is None:
                local_ground = ground.z_min
            if cz <= local_ground + min_above_ground:
                continue
        kept.append(plane)
    return kept
