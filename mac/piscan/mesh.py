"""Turn a registered point cloud into a surface a person can measure in CAD.

A point cloud is useless to draw over: there is nothing to snap to. The first
pass here is deliberately simple and honest — **voxel occupancy, then greedy
rectangle merging**:

* points are binned into cubes of ``size`` metres;
* every cube face with an empty neighbour becomes a quad;
* coplanar quads are merged into the largest rectangle they fit in.

That turns a 2 M-point scan of a floor into a few thousand flat faces at wall
and floor planes. It is a *block model*: surfaces land within one voxel of the
real thing and are quantised to the voxel grid, so it is a good reference to
trace over and a bad instrument for millimetre dimensions. A mesh backend
(Poisson) can drop in behind :func:`voxel_surface` later without changing the
exporter.

Pure numpy; no new service dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Surface:
    """Axis-aligned quads, in metres, in the cloud's own frame."""

    faces: list[list[tuple[float, float, float]]]
    voxel: float
    cells: int
    bounds: tuple[float, float, float, float, float, float]

    @property
    def face_count(self) -> int:
        return len(self.faces)


def _greedy_rects(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Merge a 2-D boolean mask into as few rectangles as a greedy scan finds."""

    height, width = mask.shape
    used = np.zeros_like(mask, dtype=bool)
    rects: list[tuple[int, int, int, int]] = []

    for y in range(height):
        row = mask[y]
        if not row.any():
            continue
        x = 0
        while x < width:
            if not row[x] or used[y, x]:
                x += 1
                continue

            x2 = x
            while x2 + 1 < width and row[x2 + 1] and not used[y, x2 + 1]:
                x2 += 1

            y2 = y
            while (
                y2 + 1 < height
                and mask[y2 + 1, x : x2 + 1].all()
                and not used[y2 + 1, x : x2 + 1].any()
            ):
                y2 += 1

            used[y : y2 + 1, x : x2 + 1] = True
            rects.append((y, x, y2, x2))
            x = x2 + 1

    return rects


def grid_quad_faces(
    heights: np.ndarray,
    mask: np.ndarray,
    origin,
    grid: float,
) -> list[list[tuple[float, float, float]]]:
    """Quads from a heightfield, sharing corner heights with their neighbours.

    A per-cell flat quad is a step: adjacent cells sit at different z, so no
    corner is shared and the surface arrives downstream as thousands of loose
    islands. Averaging the four cell heights into node heights makes one
    continuous sheet, which welds, renders and booleans properly.
    """

    h = np.asarray(heights, dtype=np.float64)
    nx, ny = h.shape
    nodes = np.zeros((nx + 1, ny + 1), dtype=np.float64)
    counts = np.zeros((nx + 1, ny + 1), dtype=np.float64)
    for di in (0, 1):
        for dj in (0, 1):
            nodes[di : di + nx, dj : dj + ny] += h
            counts[di : di + nx, dj : dj + ny] += 1
    nodes /= np.maximum(counts, 1)

    faces = []
    covered = np.asarray(mask, dtype=bool)
    for i, j in zip(*np.nonzero(covered)):
        x0 = (origin[0] + i) * grid
        y0 = (origin[1] + j) * grid
        x1 = x0 + grid
        y1 = y0 + grid
        faces.append(
            [
                (x0, y0, float(nodes[i, j])),
                (x1, y0, float(nodes[i + 1, j])),
                (x1, y1, float(nodes[i + 1, j + 1])),
                (x0, y1, float(nodes[i, j + 1])),
            ]
        )
    return faces


def trim_points(points: np.ndarray, *, quantile: float = 0.999) -> np.ndarray:
    """Drop the far tail of a cloud, radially, so a few stray returns cannot
    stretch the model across the county.

    Trimming is by distance from the median point, not per axis: a long thin
    building keeps its length, an isolated 60 m outlier goes.
    """

    if not 0.5 < quantile <= 1.0:
        raise ValueError("quantile must be in (0.5, 1.0]")
    xyz = np.asarray(points, dtype=np.float64)
    if len(xyz) < 100:
        return xyz
    centre = np.median(xyz, axis=0)
    distance = np.linalg.norm(xyz - centre, axis=1)
    limit = np.quantile(distance, quantile)
    return xyz[distance <= limit]


def voxel_surface(
    points: np.ndarray,
    *,
    size: float = 0.10,
    min_cell_points: int = 1,
) -> Surface:
    """Build a merged quad surface from *points* (an ``(n, 3)`` array, metres)."""

    if size <= 0:
        raise ValueError("size must be > 0")
    if len(points) == 0:
        raise ValueError("no points to mesh")

    xyz = np.asarray(points, dtype=np.float64)
    low = xyz.min(axis=0)
    high = xyz.max(axis=0)

    cells = np.floor(xyz / size).astype(np.int64)
    unique, counts = np.unique(cells, axis=0, return_counts=True)
    if min_cell_points > 1:
        unique = unique[counts >= min_cell_points]
    if len(unique) == 0:
        raise ValueError("no cells survived min_cell_points")

    index_low = unique.min(axis=0) - 1
    index_high = unique.max(axis=0) + 1
    shape = tuple(int(v) for v in (index_high - index_low + 1))

    occupied = np.zeros(shape, dtype=bool)
    occupied[tuple((unique - index_low).T)] = True

    faces: list[list[tuple[float, float, float]]] = []
    origin = index_low * size

    for axis in range(3):
        for sign in (-1, 1):
            # A face exists where this cell is filled and its neighbour is not.
            shifted = np.zeros_like(occupied)
            source = [slice(None)] * 3
            target = [slice(None)] * 3
            if sign < 0:
                source[axis] = slice(1, None)
                target[axis] = slice(None, -1)
            else:
                source[axis] = slice(None, -1)
                target[axis] = slice(1, None)
            shifted[tuple(target)] = occupied[tuple(source)]
            exposed = occupied & ~shifted

            other = [i for i in range(3) if i != axis]
            for slice_index in range(shape[axis]):
                plane = np.take(exposed, slice_index, axis=axis)
                if not plane.any():
                    continue
                # `plane` is indexed (other[0], other[1]) — the same order the
                # rect coordinates are used in below. Transposing here would
                # silently swap the two axes on every face.
                for y0, x0, y1, x1 in _greedy_rects(plane):
                    a0 = origin[other[0]] + y0 * size
                    a1 = origin[other[0]] + (y1 + 1) * size
                    b0 = origin[other[1]] + x0 * size
                    b1 = origin[other[1]] + (x1 + 1) * size
                    level = origin[axis] + (slice_index + (0 if sign < 0 else 1)) * size

                    corners = [(a0, b0), (a1, b0), (a1, b1), (a0, b1)]
                    if sign < 0:
                        corners.reverse()

                    quad = []
                    for a, b in corners:
                        point = [0.0, 0.0, 0.0]
                        point[axis] = level
                        point[other[0]] = a
                        point[other[1]] = b
                        quad.append((round(point[0], 4), round(point[1], 4), round(point[2], 4)))
                    faces.append(quad)

    return Surface(
        faces=faces,
        voxel=size,
        cells=int(len(unique)),
        bounds=(
            float(low[0]),
            float(low[1]),
            float(low[2]),
            float(high[0]),
            float(high[1]),
            float(high[2]),
        ),
    )
