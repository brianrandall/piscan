"""Coarse exterior grade in registered metres. No changes to the source map."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree


def _metadata(session):
    try:
        data = json.loads((session / "metadata.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def route_files(session):
    """Locate optional Point-LIO tracks, including sources of a placed merge."""
    project = session.parent.parent
    cal = _metadata(session).get("calibration") or {}
    if not isinstance(cal, dict):
        return []
    merge = cal.get("merge") or {}
    rows = merge.get("sources") if isinstance(merge, dict) else None
    files = []
    for row in rows if isinstance(rows, list) else [{}]:
        if not isinstance(row, dict):
            continue
        folder = row.get("folder", session.name)
        if not isinstance(folder, str) or Path(folder).name != folder or folder in ("", ".."):
            continue
        source = session.parent / folder
        meta = _metadata(source)
        if row.get("session_id") and row["session_id"] != meta.get("session_id"):
            continue
        calibration = meta.get("calibration")
        if not isinstance(calibration, dict):
            continue
        report = calibration.get("registration_report")
        if not isinstance(report, str) or not report:
            continue
        path = (project / report).with_name("trajectory.csv").resolve()
        if path.is_relative_to((project / "processed" / "lio").resolve()) and path.is_file():
            files.append((path, row.get("transform") or {}))
    return files


def read_routes(session):
    from .merge import _transform_points
    routes = []
    for path, transform in route_files(session):
        try:
            with path.open(encoding="utf-8") as stream:
                next(stream, None)
                lines = [line for line in stream if line.strip()]
            if len(lines) < 3:
                continue
            track = np.loadtxt(lines, delimiter=",", usecols=(1, 2, 3), ndmin=2)
            if transform:
                track = _transform_points(track, transform).astype(float)
        except (OSError, ValueError, TypeError, AttributeError, IndexError):
            continue
        track = track[np.isfinite(track).all(axis=1)]
        if len(track) > 2:
            routes.append(track)
    return routes


def _path_samples(track, tree, z):
    # One observation per 40 cm. Dwell time and lowering the rig at a
    # stop should not weight the fit or introduce a step at the end.
    _, indices = np.unique(np.floor(track[:, :2]/.4), axis=0, return_index=True)
    route = track[np.sort(indices)].copy()
    if len(route) < 7 or np.linalg.norm(np.ptp(route[:, :2], axis=0)) < 2.5:
        return None
    offsets = []
    for p in route:
        near = tree.query_ball_point(p[:2], .48)
        if len(near):
            offsets.append(p[2] - np.quantile(z[near], .08))
    offsets = np.asarray(offsets)
    offsets = offsets[(offsets > .65) & (offsets < 2.7)]
    if len(offsets) < 5:
        return None
    # Learn the most consistent carried height close to the track.
    peak = max(offsets, key=lambda x: np.count_nonzero(abs(offsets-x) < .16))
    good = offsets[abs(offsets-peak) < .16]
    if len(good) < max(4, .4*len(offsets)):
        return None
    height = np.median(good)
    route[:, 2] -= height
    return route, float(height)


def _connected(xyz, radius, slope):
    xy = xyz[:, :2]
    pairs = cKDTree(xy).query_pairs(radius, output_type="ndarray")
    d = xyz[pairs[:, 0]] - xyz[pairs[:, 1]]
    i, j = pairs[abs(d[:, 2]) <= .20 + slope*np.hypot(*d[:, :2].T)].T
    graph = coo_matrix((np.ones(len(i)), (i, j)), shape=(len(xyz),)*2)
    return connected_components(graph, directed=False)[1]


def _low_samples(points, path):
    # Each small patch gets one vote, regardless of scan density. Skip
    # the lowest isolated return in dense patches.
    _, inv, count = np.unique(np.floor(points[:, :2]/.42).astype(int), axis=0,
                              return_inverse=True, return_counts=True)
    order = np.lexsort((points[:, 2], inv.ravel()))
    q = points[order[np.cumsum(count)-count + np.minimum(count//8, 2)]]
    if len(path):
        dist, idx = cKDTree(path[:, :2]).query(q[:, :2])
        delta = q[:, 2]-path[idx, 2]
        q = q[(delta < .40+.58*dist) & (delta > -.48-.95*dist)]
    if len(q) < 20:
        return None
    # Isolated low points are unreliable. Conversely, reject sheets of
    # foliage or siding when a lower surface exists immediately nearby.
    dist, idx = cKDTree(q[:, :2]).query(q[:, :2], k=min(len(q), 48))
    ceiling = np.quantile(q[idx, 2]+.55*dist, .10, axis=1)
    q = q[(q[:, 2] < ceiling+.18) & (dist[:, 4] < 1.6)]
    if len(q) < 20:
        return None
    labels = _connected(q, 1.85, .84)
    if len(path):
        near = cKDTree(path[:, :2]).query(q[:, :2])[0] < 2.0
        counts = np.bincount(labels[near], minlength=labels.max()+1)
        main = counts.argmax()
        if counts[main] < 4:
            return None
    else:
        main = np.bincount(labels).argmax()
    q = q[labels == main]
    if len(q) < 20 or np.linalg.svd(q[:, :2]-q[:, :2].mean(0), compute_uv=False)[1] < 3:
        return None
    return q


@dataclass
class Terrain:
    vertices: np.ndarray
    faces: np.ndarray
    step: float
    offsets: list[float]
    samples: int


def fit_terrain(points, routes=(), stems=(), step=1.25):
    """Fit a robust smooth height field with a penalty on changes of slope."""
    points = np.asarray(points, dtype=float)
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 40:
        return None
    tree = cKDTree(points[:, :2]) if len(routes) or len(stems) else None
    paths, heights = [], []
    for track in routes:
        sample = _path_samples(track, tree, points[:, 2])
        if sample is not None:
            route, height = sample
            paths.append(route)
            heights.append(height)
    path = np.vstack(paths) if paths else np.empty((0, 3))
    low = _low_samples(points, path)
    if low is None:
        return None
    # The lowest supported trunk section is an upper bound on local
    # grade. Include nearby low returns at the edges of sparse scans.
    bases = []
    bounds = cKDTree(np.vstack([low, path])[:, :2])
    for stem in stems:
        h, x, y, r = stem[0]
        if bounds.query([x,y])[0] > 6:
            continue
        near = tree.query_ball_point([x,y], r+1.)
        if len(near) >= 12:
            z0 = np.quantile(points[near, 2], .003)
            bases.append([x,y,min(h, max(h-1.0,z0))])
    bases = np.asarray(bases).reshape(-1,3)
    q = np.vstack([low, path, bases])
    step = max(step, np.ptp(q[:, :2], axis=0).max()/110)
    origin = np.floor(q[:, :2].min(0)/step)*step - 3*step
    uv = (q[:, :2]-origin)/step
    nx, ny = np.ceil(uv.max(0)).astype(int)+4
    ids = np.arange(nx*ny).reshape(nx, ny)
    xy = np.indices(ids.shape).reshape(2, -1).T*step + origin
    i, j = np.floor(uv).astype(int).T
    a, b = (uv-np.floor(uv)).T
    # Use the same split for data interpolation and the exported terrain.
    nodes = np.stack([ids[i,j],ids[i+1,j],ids[i,j+1],ids[i+1,j+1]],axis=1)
    coeff = np.stack([1-np.maximum(a,b),np.maximum(a-b,0),np.maximum(b-a,0),np.minimum(a,b)],axis=1)
    A = coo_matrix((coeff.ravel(), (np.repeat(np.arange(len(q)),4), nodes.ravel())),
                   shape=(len(q), ids.size)).tocsr()
    terms = []
    for grid in (ids,ids.T):
        terms.append((np.stack([grid[:-2],grid[1:-1],grid[2:]],axis=-1), [1,-2,1]))
    terms.append((np.stack([ids[:-1,:-1],ids[1:,:-1],ids[:-1,1:],ids[1:,1:]],axis=-1), [1,-1,-1,1]))
    penalty = diags(np.full(ids.size,1e-7))
    for blocks, weights in terms:
        n = blocks.size//len(weights)
        B = coo_matrix((np.tile(weights,n), (np.repeat(np.arange(n),len(weights)),blocks.ravel())),
                       shape=(n,ids.size)).tocsr()
        penalty = penalty + 8*(B.T @ B)
    base = np.r_[np.ones(len(low)), np.full(len(path), 10.), np.full(len(bases), 10.)]
    weight = base.copy()
    for _ in range(6):
        W = A.T @ diags(weight)
        z = spsolve(W @ A + penalty, W @ q[:, 2])
        residual = q[:, 2] - A @ z
        # Higher returns often come from understory or the sides of trunks.
        scale = np.where(residual > 0, .18, .32)
        weight = base/(1+(residual/scale)**2)
        weight[len(low):] = base[len(low):]
        if len(bases):
            weight[-len(bases):] = np.where(residual[-len(bases):] < 0, 18., .3)
    support = q[weight > .15, :2]
    if len(support) < 20:
        return None
    corners = np.stack([ids[:-1,:-1], ids[1:,:-1], ids[1:,1:], ids[:-1,1:]],axis=-1).reshape(-1,4)
    faces = corners[:, [[0,1,2],[0,2,3]]].reshape(-1,3)
    dist = cKDTree(support).query(xy)[0]
    faces = faces[dist[faces].max(1) <= 2.45*step]
    if not len(faces):
        return None
    used, new = np.unique(faces.ravel(),return_inverse=True)
    faces = new.reshape(-1,3)
    vertices = _round_boundary(np.column_stack([xy,z])[used], faces)
    return Terrain(vertices, faces, step, heights, len(low))


def _round_boundary(vertices, faces):
    """Soften the staircase at the edge without changing the inner grid."""
    edges = np.sort(np.vstack([faces[:, [0,1]], faces[:, [1,2]], faces[:, [2,0]]]), axis=1)
    unique, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = unique[counts == 1]
    ends = np.vstack([boundary,boundary[:, ::-1]])
    degree = np.bincount(ends[:, 0], minlength=len(vertices))
    selected = degree == 2
    for _ in range(3):
        update = np.zeros_like(vertices)
        np.add.at(update, ends[:, 0], vertices[ends[:, 1]])
        new = vertices.copy()
        new[selected] = .6*vertices[selected] + .2*update[selected]
        a,b,c = new[faces].transpose(1,0,2)
        if np.min(np.cross(b-a,c-a)[:,2]) < .01:
            break
        vertices = new
    return vertices


def heights_at(terrain, xy):
    """Interpolate strictly inside the actual mesh, including its clipped outline."""
    result = np.full(len(xy), np.nan)
    a, b, c = terrain.vertices[terrain.faces].transpose(1,0,2)
    u, v = b-a, c-a
    det = u[:,0]*v[:,1] - u[:,1]*v[:,0]
    for i, pt in enumerate(xy):
        dx, dy = (pt - a[:, :2]).T
        x = (dx*v[:,1] - dy*v[:,0])/det
        y = (dy*u[:,0] - dx*u[:,1])/det
        valid = np.flatnonzero((x >= -1e-9) & (y >= -1e-9) & (x+y <= 1+1e-9))
        if len(valid):
            k = valid[0]
            result[i] = a[k,2] + x[k]*u[k,2] + y[k]*v[k,2]
    return result


def meet_grade(stems, terrain):
    """Bridge a small unsupported base with the lowest fitted radius and centre."""
    if terrain is None:
        return stems
    result = []
    angles = np.arange(16)*np.pi/8
    circle = np.column_stack([np.cos(angles),np.sin(angles)])
    for stem in stems:
        z,x,y,r = stem[0]
        grade = heights_at(terrain, np.vstack([[x,y], [x,y]+r*circle]))
        if np.isfinite(grade).all() and 0 < z-grade.min()+.05 <= 3.5:
            stem = np.vstack([[grade.min()-.05, x,y,r], stem])
        result.append(stem)
    return result
