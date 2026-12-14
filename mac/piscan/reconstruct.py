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
DEFAULT_MAX_HEIGHT = 6.0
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
        if not (0.02 <= r <= 1.2):
            continue
        distance = np.abs(np.hypot(xy[:, 0] - cx, xy[:, 1] - cy) - r)
        count = int((distance <= tolerance).sum())
        if count > best_count:
            best_count, best = count, (cx, cy, r, distance <= tolerance)

    if best is None or best_count < MIN_INLIERS:
        return None

    cx, cy, r, mask = best
    refined = algebraic_circle(xy[mask])
    if refined is not None and 0.02 <= refined[2] <= 1.2:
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
            and 0.02 <= self.radius_at_base <= 1.2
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
            if abs(item.z - z) <= DEFAULT_STEP:
                return item.radius, True
        if self.taper is not None:
            raw = self.taper[0] + self.taper[1] * z
            floor = (self.radius_at_base or 0.05) * 0.6
            ceiling = (self.radius_at_base or 0.05) * 1.2
            return float(np.clip(raw, floor, ceiling)), False
        return self.radius_at_base, False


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
            band[:, :2], tolerance=tolerance, seed=seed + abs(int(round(z * 100)))
        )
        if result is None:
            fit.slices.append(Slice(z, None, None, len(band), 0, tolerance, 0.0, None))
            misses += 1
        else:
            fx, fy, radius, mask = result
            coverage = _angular_coverage((fx, fy), band[:, :2], mask)
            distance = np.abs(np.hypot(band[mask, 0] - fx, band[mask, 1] - fy) - radius)
            item = Slice(
                z=float(z),
                centre=(fx, fy),
                radius=radius,
                points=len(band),
                inliers=int(mask.sum()),
                tolerance=tolerance,
                coverage=coverage,
                residual=float(np.median(distance)),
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

    def ring(z: float, radius: float):
        return [
            (
                fit.centre[0] + radius * math.cos(2 * math.pi * i / sides),
                fit.centre[1] + radius * math.sin(2 * math.pi * i / sides),
                z,
            )
            for i in range(sides)
        ]

    def band(z0, r0, z1, r1, target):
        lower = ring(z0, r0)
        upper = ring(z1, r1)
        for i in range(sides):
            j = (i + 1) % sides
            target.append([lower[i], lower[j], upper[j], upper[i]])

    for (z0, r0), (z1, r1) in zip(rings, rings[1:]):
        if z1 > stop:
            break
        band(z0, r0, z1, r1, measured)

    measured.append(ring(rings[0][0], rings[0][1])[::-1])  # base cap

    if inferred_tail and fit.taper is not None and stop > (fit.measured_top or 0):
        last_z, last_r = fit.measured_top, fit.radius_at_base
        radius, _ = fit.radius_at(last_z)
        z = last_z
        while z < stop:
            nxt = min(stop, z + DEFAULT_STEP)
            r_next, _ = fit.radius_at(nxt)
            band(z, radius, nxt, r_next, inferred)
            z, radius = nxt, r_next
        inferred.append(ring(stop, radius))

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
    min_span: float = 0.8,
    platform_height: float | None = None,
    limit: int = 40,
) -> list["TrunkFit"]:
    """Candidate trunks: dense, tight vertical clusters just above the ground.

    Deliberately conservative — a bush fails the tightness test, and the caller
    is expected to approve what it returns.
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

        fit = fit_trunk(
            xyz,
            (float(near[:, 0].mean()), float(near[:, 1].mean())),
            ground_z=ground.z_at(cx, cy),
            platform_height=platform_height,
        )
        if fit is None or not fit.fitted or fit.measured_span < min_span:
            continue
        centres.append((cx, cy))
        fits.append(fit)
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

    def z_at(self, x: float, y: float) -> float | None:
        i = int(math.floor(x / self.grid) - self.origin[0])
        j = int(math.floor(y / self.grid) - self.origin[1])
        if 0 <= i < self.heights.shape[0] and 0 <= j < self.heights.shape[1]:
            return float(self.heights[i, j])
        return None

    def faces(self) -> list[list[tuple[float, float, float]]]:
        faces = []
        for i, j in zip(*np.nonzero(self.covered)):
            x0 = (self.origin[0] + i) * self.grid
            y0 = (self.origin[1] + j) * self.grid
            x1, y1 = x0 + self.grid, y0 + self.grid
            z = float(self.heights[i, j])
            faces.append([(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)])
        return faces


def fit_ground(points: np.ndarray, *, grid: float = 0.5, margin: float = 3.0) -> GroundSurface:
    """Heightfield from the lowest return per cell, over the scanned footprint."""

    xyz = np.asarray(points, dtype=np.float64)
    origin = np.floor(xyz[:, :2].min(axis=0) / grid).astype(np.int64) - 1
    ij = np.floor(xyz[:, :2] / grid).astype(np.int64) - origin
    shape = tuple(int(v) for v in ij.max(axis=0) + 2)

    count = np.zeros(shape, dtype=np.int32)
    low = np.full(shape, np.inf)
    np.add.at(count, (ij[:, 0], ij[:, 1]), 1)
    np.minimum.at(low, (ij[:, 0], ij[:, 1]), xyz[:, 2])
    data = count > 0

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

    return GroundSurface(
        grid=grid,
        heights=filled,
        origin=(int(origin[0]), int(origin[1])),
        covered=covered,
        z_min=float(np.nanmin(filled)),
        z_max=float(np.nanmax(filled)),
        interpolated=float((~data).sum() / max(1, data.size)),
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
        corners = [
            tuple((centre + u * a.min() + v * b.min()).tolist()),
            tuple((centre + u * a.max() + v * b.min()).tolist()),
            tuple((centre + u * a.max() + v * b.max()).tolist()),
            tuple((centre + u * a.min() + v * b.max()).tolist()),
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
