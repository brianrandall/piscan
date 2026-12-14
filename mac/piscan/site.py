"""Automatic site model from an outdoor scan.

Cubes are useless outdoors and a shrink-wrapped mesh is a potato, so this works
from the two things a walking lidar scan actually measures:

* **DTM** — the ground, from the lowest return in each grid cell;
* **DSM** — the top surface, from the highest return in each cell;
* **CHM** = DSM − DTM, the canopy height model.

From those three grids it derives, with no hand work:

* **ground surface** — the DTM as a triangle mesh, over the scanned footprint
  only (cells with no data are not invented);
* **canopy surface** — the DSM where the CHM clears a threshold, with a skirt
  down to the ground at its edge so it reads as a volume rather than a floating
  sheet;
* **trunks** — for each canopy peak, the vertical cluster beneath it gives a
  position and a diameter.

Everything stays in metres. It is a *site context model*: ground you can
measure against, trees you can design around. It is not a survey and not a
species-level tree segmentation — overlapping crowns merge, and ground under
dense canopy is interpolated.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

DEFAULT_GRID = 0.5
DEFAULT_CANOPY_MIN = 1.0
TRUNK_RADIUS = 1.4
TRUNK_MIN_POINTS = 30
TRUNK_HEIGHT = 6.0


@dataclass
class SiteModel:
    ground_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    canopy_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    trunk_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    trunks: list[dict] = field(default_factory=list)
    grid: float = DEFAULT_GRID
    canopy_min: float = DEFAULT_CANOPY_MIN
    ground_cells: int = 0
    canopy_cells: int = 0
    data_coverage: float = 0.0
    ground_min: float = 0.0
    ground_max: float = 0.0
    canopy_max: float = 0.0

    @property
    def face_count(self) -> int:
        return (
            len(self.ground_faces)
            + len(self.canopy_faces)
            + len(self.trunk_faces)
        )

    def stats(self) -> dict:
        return {
            "grid_m": self.grid,
            "canopy_min_m": self.canopy_min,
            "ground_cells": self.ground_cells,
            "canopy_cells": self.canopy_cells,
            "ground_faces": len(self.ground_faces),
            "canopy_faces": len(self.canopy_faces),
            "trunks": len(self.trunks),
            "scan_coverage": round(self.data_coverage, 3),
            "ground_z": [round(self.ground_min, 2), round(self.ground_max, 2)],
            "canopy_max_z": round(self.canopy_max, 2),
        }


def _grids(points: np.ndarray, grid: float):
    """Lowest, highest and count per cell, plus the cell origin."""

    xy = points[:, :2]
    origin = np.floor(xy.min(axis=0) / grid) - 1
    ij = np.floor(xy / grid).astype(np.int64) - origin.astype(np.int64)
    shape = tuple(int(v) for v in ij.max(axis=0) + 2)

    count = np.zeros(shape, dtype=np.int32)
    low = np.full(shape, np.inf)
    high = np.full(shape, -np.inf)
    np.add.at(count, (ij[:, 0], ij[:, 1]), 1)
    np.minimum.at(low, (ij[:, 0], ij[:, 1]), points[:, 2])
    np.maximum.at(high, (ij[:, 0], ij[:, 1]), points[:, 2])
    return origin, shape, count, low, high


def _fill(grid: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Nearest-neighbour fill, so smoothing has something to work on."""

    filled = grid.copy()
    if mask.any():
        indices = ndimage.distance_transform_edt(
            mask, return_distances=False, return_indices=True
        )
        filled[mask] = filled[tuple(indices[:, mask])]
    return filled


def _quad(
    i: int, j: int, z: float, origin: np.ndarray, grid: float
) -> list[tuple[float, float, float]]:
    x0 = (origin[0] + i) * grid
    y0 = (origin[1] + j) * grid
    x1 = x0 + grid
    y1 = y0 + grid
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]


def _cylinder(
    x: float, y: float, z0: float, z1: float, radius: float, sides: int = 12
) -> list[list[tuple[float, float, float]]]:
    faces = []
    angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    ring = [(x + radius * np.cos(a), y + radius * np.sin(a)) for a in angles]
    for index in range(sides):
        ax, ay = ring[index]
        bx, by = ring[(index + 1) % sides]
        faces.append([(ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1)])
    faces.append([(px, py, z1) for px, py in ring])
    return faces


def build_site(
    points: np.ndarray,
    *,
    grid: float = DEFAULT_GRID,
    canopy_min: float = DEFAULT_CANOPY_MIN,
    trunk_radius: float = TRUNK_RADIUS,
    max_ground_faces: int | None = None,
    detect_trunks: bool = True,
) -> SiteModel:
    """DTM/DSM/CHM -> ground mesh, canopy surface and trunks."""

    xyz = np.asarray(points, dtype=np.float64)
    if len(xyz) == 0:
        raise ValueError("no points")
    if grid <= 0:
        raise ValueError("grid must be > 0")

    origin, shape, count, low, high = _grids(xyz, grid)
    data = count > 0
    coverage = float(data.mean())

    # Ground: lowest return, despiked, gaps filled, smoothed.
    low[~data] = np.nan
    dtm = _fill(low, ~data)
    dtm = ndimage.median_filter(dtm, size=3)
    dtm = ndimage.gaussian_filter(dtm, sigma=1.5)

    # Top surface: highest return where we have data.
    high[~data] = np.nan
    dsm = _fill(high, ~data)
    chm = np.clip(dsm - dtm, 0, 60)
    chm_smooth = ndimage.gaussian_filter(chm, sigma=2.0)

    model = SiteModel(
        grid=grid,
        canopy_min=canopy_min,
        ground_min=float(np.nanmin(dtm)),
        ground_max=float(np.nanmax(dtm)),
        canopy_max=float(np.nanmax(dsm)),
        data_coverage=coverage,
    )

    # Ground mesh: only near measured cells, so the model stops where the
    # scan stops instead of growing an invented disc.
    distance = ndimage.distance_transform_edt(~data)
    usable = distance <= 3.0
    canopy_mask = data & (chm_smooth >= canopy_min)

    for i, j in zip(*np.nonzero(usable)):
        model.ground_faces.append(_quad(int(i), int(j), float(dtm[i, j]), origin, grid))
    model.ground_cells = len(model.ground_faces)

    for i, j in zip(*np.nonzero(canopy_mask)):
        model.canopy_faces.append(_quad(int(i), int(j), float(dsm[i, j]), origin, grid))
    model.canopy_cells = len(model.canopy_faces)

    # Skirt: drop the canopy edge to the ground so it reads as a mass.
    edge = canopy_mask & ~ndimage.binary_erosion(canopy_mask)
    for i, j in zip(*np.nonzero(edge)):
        z_top = float(dsm[i, j])
        z_bottom = float(dtm[i, j])
        if z_top - z_bottom < 0.3:
            continue
        for di, dj in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ni, nj = i + di, j + dj
            inside = (
                0 <= ni < shape[0]
                and 0 <= nj < shape[1]
                and canopy_mask[ni, nj]
            )
            if inside:
                continue
            x = (origin[0] + i) * grid
            y = (origin[1] + j) * grid
            if di == -1:
                quad = [(x, y, z_bottom), (x, y + grid, z_bottom), (x, y + grid, z_top), (x, y, z_top)]
            elif di == 1:
                quad = [(x + grid, y, z_bottom), (x + grid, y + grid, z_bottom), (x + grid, y + grid, z_top), (x + grid, y, z_top)]
            elif dj == -1:
                quad = [(x, y, z_bottom), (x + grid, y, z_bottom), (x + grid, y, z_top), (x, y, z_top)]
            else:
                quad = [(x, y + grid, z_bottom), (x + grid, y + grid, z_bottom), (x + grid, y + grid, z_top), (x, y + grid, z_top)]
            model.canopy_faces.append(quad)

    if not detect_trunks:
        return model

    # Trunks under canopy peaks that actually have a vertical cluster.
    peaks = (
        chm_smooth == ndimage.maximum_filter(chm_smooth, size=int(round(2.5 / grid)))
    ) & (chm_smooth >= canopy_min)
    peak_cells = np.argwhere(peaks)
    ground_z = dtm  # per cell

    for i, j in peak_cells:
        cx = (origin[0] + i + 0.5) * grid
        cy = (origin[1] + j + 0.5) * grid
        base = float(ground_z[i, j])
        near = (
            (np.abs(xyz[:, 0] - cx) <= trunk_radius)
            & (np.abs(xyz[:, 1] - cy) <= trunk_radius)
            & (xyz[:, 2] > base + 0.3)
            & (xyz[:, 2] < base + 3.0)
        )
        cluster = xyz[near]
        if len(cluster) < TRUNK_MIN_POINTS:
            continue
        tx = float(np.median(cluster[:, 0]))
        ty = float(np.median(cluster[:, 1]))
        radial = np.hypot(cluster[:, 0] - tx, cluster[:, 1] - ty)
        radius = float(np.clip(np.percentile(radial, 85), 0.05, 0.6))
        top = min(base + TRUNK_HEIGHT, base + float(chm_smooth[i, j]) * 0.65)
        if top - base < 1.0:
            continue
        model.trunks.append(
            {
                "x": round(tx, 3),
                "y": round(ty, 3),
                "base_z": round(base, 3),
                "top_z": round(top, 3),
                "diameter_m": round(radius * 2, 3),
                "points": int(len(cluster)),
            }
        )
        model.trunk_faces.extend(_cylinder(tx, ty, base, top, radius))

    if max_ground_faces is not None and len(model.ground_faces) > max_ground_faces:
        model.ground_faces = model.ground_faces[:max_ground_faces]
        model.ground_cells = len(model.ground_faces)

    return model
