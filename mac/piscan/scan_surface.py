"""Local, open surface reconstruction of registered LiDAR returns (metres).

Each grid node estimates a tangent plane from nearby observations. Where a
grid edge crosses a coherent surface, link the four cells incident to it.
The grid is only for finding neighbours. Vertices lie at averaged surface
crossings, not at voxel corners. Unobserved regions stay open.
"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

AXES = np.eye(3, dtype=np.int64)
CORNERS = np.indices((2, 2, 2)).reshape(3, -1).T


def _dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def _field(tree, nodes, h):
    """Fit local planes, retaining both support distance and sheet thickness."""
    normals = np.zeros((len(nodes), 3))
    offsets = np.zeros(len(nodes))
    for start in range(0, len(nodes), 16000):
        sl = slice(start, start + 16000)
        q = nodes[sl] * h
        dist, idx = tree.query(q, k=64, distance_upper_bound=2.5 * h)
        ok = (dist[:, 0] < 1.9 * h) & np.isfinite(dist[:, 4])
        if not ok.any():
            continue
        delta = tree.data[np.minimum(idx[ok], tree.n - 1)] - q[ok, None]
        weights = np.exp(-0.5 * (dist[ok] / (1.1 * h)) ** 2)
        weights /= weights.sum(axis=1, keepdims=True)
        mid = np.einsum("ij,ijk->ik", weights, delta)
        delta -= mid[:, None]
        cov = (delta * weights[:, :, None]).transpose(0, 2, 1) @ delta
        val, vec = np.linalg.eigh(cov)
        keep = (val[:, 1] > (0.085 * h) ** 2) & (val[:, 0] < 0.74 * val[:, 1])
        n = vec[keep, :, 0]
        at = np.flatnonzero(ok)[keep] + start
        normals[at] = n
        offsets[at] = _dot(n, mid[keep])
    return normals, offsets


def _keys(cells):
    # Structured keys avoid collisions and a dense volume for distant returns.
    return np.ascontiguousarray(cells, dtype=np.int64).view("i8,i8,i8").reshape(-1)


def _unique(cells, **kwargs):
    result = np.unique(_keys(cells), **kwargs)
    if not kwargs:
        return result.view(np.int64).reshape(-1, 3)
    return (result[0].view(np.int64).reshape(-1, 3), *result[1:])


def _nets(tree, occupied, h):
    nodes = _unique((occupied[:, None] + CORNERS).reshape(-1, 3))
    # Fill a one-node halo over small gaps between laser sweeps. Thin
    # repeated hits so a single scan line cannot dominate the local fit.
    nodes = _unique(np.concatenate([nodes, *(nodes + step for step in np.vstack((AXES,-AXES)))]))
    _, indices = _unique(np.floor(tree.data / (h * .38)), return_inverse=True)
    counts = np.bincount(indices)
    reps = np.array([np.bincount(indices, col) / counts for col in tree.data.T]).T
    normals, offsets = _field(cKDTree(reps), nodes, h)
    supported = np.any(normals != 0, axis=1)
    nodes, normals, offsets = nodes[supported], normals[supported], offsets[supported]
    if not len(nodes):
        raise ValueError("no locally supported surface")
    keys = _keys(nodes)
    quads, hits = [], []
    for axis in range(3):
        step, u, v = AXES[[axis, (axis + 1) % 3, (axis + 2) % 3]]
        ends = nodes + step
        b = np.searchsorted(keys, _keys(ends)).clip(max=len(nodes) - 1)
        a = np.flatnonzero(np.all(nodes[b] == ends, axis=1))
        b = b[a]
        agreement = _dot(normals[a], normals[b])
        flip = np.sign(agreement)
        d0, d1 = offsets[a], offsets[b] * flip
        slope = (normals[a, axis] + normals[b, axis] * flip) / 2
        accept = ((np.abs(agreement) > 0.40)
                  & (((d0 > 0) & (d1 <= 0)) | ((d0 <= 0) & (d1 > 0)))
                  & ((d0 - d1) * slope > h * 0.002)
                  & (np.abs(d0 - d1 - h * slope) < h * 0.91))
        root = nodes[a[accept]]
        t = d0[accept] / (d0[accept] - d1[accept])
        hits.append((root + t[:, None] * step) * h)
        quads.append(root[:, None] + np.array([-u-v, -v, np.zeros_like(step), -u]))
    hits = np.concatenate(hits)
    if not len(hits):
        raise ValueError("no locally supported surface")
    _, ids = _unique(np.concatenate(quads).reshape(-1, 3), return_inverse=True)
    count = np.bincount(ids)
    vertices = np.array([np.bincount(ids, np.repeat(col, 4)) / count for col in hits.T]).T
    return vertices, ids.reshape(-1, 4)


def _orient(vertices, faces):
    """Propagate winding through shared edges. Remove tiny isolated islands."""
    edges = np.stack([faces, np.roll(faces, -1, axis=1)], axis=2).reshape(-1, 2)
    key = edges.min(1) * len(vertices) + edges.max(1)
    order = np.argsort(key)
    pairs = np.flatnonzero(np.diff(key[order]) == 0)
    left, right = order[pairs], order[pairs + 1]
    i, j = left // 3, right // 3
    n = len(faces)
    graph = coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n))
    _, component = connected_components(graph, directed=False)
    keep = np.bincount(component)[component] >= 4
    if not keep.any():
        raise ValueError("too few connected observations for a surface")
    links = [[] for _ in range(n)]
    for a, b, same in zip(i.tolist(), j.tolist(), (edges[left, 0] == edges[right, 0]).tolist()):
        links[a].append((b, same))
        links[b].append((a, same))
    signs = [0] * n
    for start in np.flatnonzero(keep):
        if signs[start]:
            continue
        signs[start] = 1
        todo = [start]
        while todo:
            a = todo.pop()
            for b, same in links[a]:
                if not signs[b]:
                    signs[b] = -signs[a] if same else signs[a]
                    todo.append(b)
    flipped = np.array(signs) < 0
    faces[flipped] = faces[flipped, ::-1]
    # Prefer upward-facing terrain and outward-facing vertical trunks.
    a, b, c = vertices[faces].transpose(1, 0, 2)
    normal = np.cross(b-a, c-a)
    centre = np.array([np.bincount(component, col) for col in a.T]).T
    centre /= np.bincount(component)[:, None]
    score = np.where(abs(normal[:, 2]) > .7 * np.linalg.norm(normal, axis=1),
                     normal[:, 2], _dot(normal, a - centre[component]))
    reverse = np.bincount(component, score)[component] < 0
    faces[reverse] = faces[reverse, ::-1]
    used, indices = np.unique(faces[keep].ravel(), return_inverse=True)
    return vertices[used], indices.reshape(-1, 3)


def _mesh(tree, occupied, h):
    vertices, quads = _nets(tree, occupied, h)
    # Relax the net within the local sampling scale to reduce scan-line noise.
    src, dst = quads.ravel(), np.roll(quads, -1, axis=1).ravel()
    i, j = np.r_[src, dst], np.r_[dst, src]
    count = np.bincount(i)
    original = vertices
    for _ in range(2):
        avg = np.array([np.bincount(i, col[j]) / count for col in vertices.T]).T
        vertices = vertices * .4 + avg * .45 + original * .15
    a, b, c, d = vertices[quads].transpose(1, 0, 2)
    other = _dot(a-c, a-c) > _dot(b-d, b-d)
    quads[other] = np.roll(quads[other], 1, axis=1)
    faces = quads[:, [0, 1, 2, 2, 3, 0]].reshape(-1, 3)
    a, b, c = vertices[faces].transpose(1, 0, 2)
    area2 = np.linalg.norm(np.cross(b-a, c-a), axis=1)
    valid = (area2 > max(.015 * h*h, 2e-6))
    valid &= tree.query((a+b+c)/3)[0] < min(1.55 * h, .30)
    valid &= (tree.query(vertices)[0][faces].max(axis=1) < min(1.75*h, .32))
    return _orient(vertices, faces[valid])


def _reduce(vertices, faces, target, h):
    """Contract disjoint edges. Prefer short edges along flat patches.

    Charge movement across a plane more than movement along it. Preserve
    boundaries by allowing boundary vertices to move only along a border.
    Reject batches locally wherever a surviving face would fold or shrink
    to a sliver.
    """
    for _ in range(25):
        if len(faces) <= target:
            break
        n = len(vertices)
        a, b, c = vertices[faces].transpose(1, 0, 2)
        normal = np.cross(b-a, c-a)
        unit = normal / np.maximum(np.linalg.norm(normal, axis=1)[:, None], 1e-12)
        ii = faces.ravel()
        jj = np.roll(faces, -1, axis=1).ravel()
        keys, counts = np.unique(np.minimum(ii, jj) * n + np.maximum(ii, jj),
                                 return_counts=True)
        i, j = divmod(keys, n)
        border = np.zeros(n, bool)
        border[i[counts == 1]] = border[j[counts == 1]] = True
        allowed = (counts == 1) | (~border[i] & ~border[j])
        i, j = i[allowed], j[allowed]
        delta = vertices[i] - vertices[j]
        cost = _dot(delta, delta) * np.where(border[i], .35, .12)
        for x in range(3):
            for y in range(x, 3):
                weights = np.repeat(unit[:, x] * unit[:, y], 3)
                total = np.bincount(ii, weights, minlength=n)
                cost += (total[i] + total[j]) * delta[:, x] * delta[:, y] * (1 if x == y else 2)
        order = np.argsort(cost)
        i, j = i[order], j[order]
        best = np.full(n, len(i))
        ranks = np.arange(len(i))
        np.minimum.at(best, i, ranks)
        np.minimum.at(best, j, ranks)
        pairs = np.flatnonzero((best[i] == ranks) & (best[j] == ranks))
        pairs = pairs[:max(1, int((len(faces) - target) * .62))]
        i, j = i[pairs], j[pairs]
        new = vertices.copy()
        new[i] = new[j] = (vertices[i] + vertices[j]) * .5
        remap = np.arange(n)
        remap[j] = i
        u, v, w = remap[faces].T
        surviving = (u != v) & (u != w) & (v != w)
        a, b, c = new[faces].transpose(1, 0, 2)
        bad = surviving & (_dot(np.cross(b-a, c-a), unit) < .035 * h*h)
        blocked = np.zeros(n, bool)
        blocked[faces[bad]] = True
        ok = ~(blocked[i] | blocked[j])
        if not ok.any():
            break
        vertices[i[ok]] = new[i[ok]]
        remap[j[~ok]] = j[~ok]
        u, v, w = remap[faces].T
        faces = remap[faces[(u != v) & (u != w) & (v != w)]]
    return vertices, faces


def _clean(vertices, faces, tree, h):
    """Discard duplicates, degenerate triangles and unsupported spans."""
    _, unique = _unique(np.sort(faces, axis=1), return_index=True)
    faces = faces[np.sort(unique)]
    a, b, c = vertices[faces].transpose(1, 0, 2)
    area2 = np.linalg.norm(np.cross(b-a, c-a), axis=1)
    valid = area2 > max(.015 * h*h, 2e-6)
    valid &= tree.query((a+b+c)/3)[0] < min(1.55 * h, .27)
    valid &= tree.query(vertices)[0][faces].max(axis=1) < min(1.75*h, .29)
    ii = faces.ravel()
    jj = np.roll(faces, -1, axis=1).ravel()
    keys = np.minimum(ii, jj) * len(vertices) + np.maximum(ii, jj)
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    # The net can pinch together where more than two sheets meet.
    valid &= (counts[inverse].reshape(-1, 3) <= 2).all(axis=1)
    mids = (vertices[ii] + vertices[jj]) * .5
    valid &= (tree.query(mids)[0].reshape(-1, 3) < min(1.8*h, .30)).all(axis=1)
    valid &= (np.linalg.norm(vertices[ii]-vertices[jj], axis=1).reshape(-1, 3)
              < min(h*4.5, .70)).all(axis=1)
    return _orient(vertices, faces[valid])


def reconstruct_surface(points, *, max_faces=71000, min_spacing=.08):
    """Return vertices (metres), triangle indices and the chosen grid spacing."""
    points = np.asarray(points, dtype=np.float64)
    points = points[np.isfinite(points).all(axis=1)]
    if len(points) < 7 or max_faces < 100 or not .01 <= min_spacing <= .4:
        raise ValueError("insufficient data or invalid surface budget")
    tree = cKDTree(points)
    h = min_spacing
    # Coarser samples need a larger support band across successive sweeps.
    sample = tree.data[::max(1, tree.n // 5000)]
    separation = np.median(tree.query(sample, k=7)[0][:, -1])
    h = max(h, min(.15, separation * 1.3))
    for _ in range(16):
        occupied = _unique(np.floor(points / h).astype(np.int64))
        if len(occupied) > 2.45 * max_faces:
            h *= 1.16
            continue
        vertices, faces = _mesh(tree, occupied, h)
        if len(faces) <= max_faces * 4.8:
            vertices, faces = _reduce(vertices, faces, max_faces, h)
            vertices, faces = _clean(vertices, faces, tree, h)
            if len(faces) <= max_faces:
                return vertices, faces, h
        h *= max(1.06, (len(faces) / (max_faces * 4)) ** .47)
    raise ValueError("cannot meet face budget at this site scale")
