"""Round, section-fitted reference trunks for exterior SketchUp surfaces."""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree
from scipy.ndimage import gaussian_filter1d, median_filter

STEP = .20
MIN_R, MAX_R = .105, 3.


def _bands(points, step):
    layer = np.floor(points[:, 2] / step).astype(np.int64)
    order = np.argsort(layer)
    cuts = np.flatnonzero(np.diff(layer[order])) + 1
    return {int(layer[b[0]]): points[b, :2] for b in np.split(order, cuts) if len(b) >= 6}


def _seeds(points):
    """Local RANSAC hypotheses. Vote for centres repeated across heights."""
    rng = np.random.default_rng(481)
    votes = []
    for band, xy in _bands(points, STEP * 3).items():
        # Balance repeated views and limit the effect of dense foreground hits.
        _, keep = np.unique(np.floor(xy / .035), axis=0, return_index=True)
        xy = xy[keep]
        if len(xy) < 10:
            continue
        tree = cKDTree(xy)
        ids = rng.choice(len(xy), min(len(xy), 1800), replace=False)
        for width in (1.1, 3.6):
            near = tree.query_ball_point(xy[ids], width, return_sorted=False)
            starts = np.r_[0, np.cumsum([len(g) for g in near])]
            flat = np.concatenate(near)
            arms = (rng.random((2, 12 if width < 2 else 5, len(ids))) * np.diff(starts)).astype(int)
            base = xy[ids]
            u, v = xy[flat[starts[:-1] + arms]] - base
            a, b = (u*u).sum(-1), (v*v).sum(-1)
            det = 2 * (u[..., 0]*v[..., 1] - u[..., 1]*v[..., 0])
            valid = (np.abs(det) > .55 * np.sqrt(a*b)) & (np.minimum(a, b) > .01)
            if width > 2:
                valid &= np.maximum(a, b) > .7
            x = (a*v[..., 1] - b*u[..., 1])[valid] / det[valid]
            y = (b*u[..., 0] - a*v[..., 0])[valid] / det[valid]
            radius = np.hypot(x, y)
            centres = base[np.nonzero(valid)[1]] + np.column_stack((x, y))
            use = ((radius >= MIN_R) & (radius <= .85) if width < 2
                   else (radius >= .70) & (radius <= MAX_R))
            trials = np.column_stack((centres[use], radius[use]))
            if not len(trials):
                continue
            pitch = .10 if width < 2 else .21
            keys = np.rint(trials / pitch).astype(np.int64)
            _, inv, counts = np.unique(np.ascontiguousarray(keys).view("i8,i8,i8").ravel(),
                                       return_inverse=True, return_counts=True)
            means = np.column_stack([np.bincount(inv, col) / counts for col in trials.T])
            for i in np.argsort(-counts)[:140 if width < 2 else 20]:
                if counts[i] < (3 if width < 2 else 6):
                    break
                votes.append([*means[i], band, counts[i]])
    if not votes:
        return []
    votes = np.asarray(votes)
    tree = cKDTree(votes[:, :3])
    seeds = []
    for vote in votes:
        local = votes[tree.query_ball_point(vote[:3], .155 + .09*vote[2])]
        heights = np.unique(local[:, 3])
        if len(heights) < 3:
            continue
        weights = np.minimum(local[:, 4], 80)
        seed = np.average(local[:, :3], axis=0, weights=weights)
        seeds.append((len(heights)*weights.sum(), seed, len(heights)))
    selected = []
    for score, seed, count in sorted(seeds, key=lambda s: -s[0]):
        if any(np.linalg.norm(seed-other) < .18 + .25*other[2]
               for _, other, _ in selected):
            continue
        selected.append((score, seed, count))
    return selected


def _circle(xy, initial, *, tracking=False):
    """Robust geometric fit with a prior for partially visible rings."""
    if len(xy) < 9:
        return None
    guess = initial.copy()
    tol = min(.095, .045 + .035 * initial[2])
    for k in range(6):
        delta = xy - guess[:2]
        dist = np.hypot(*delta.T)
        err = dist - guess[2]
        weights = (1 + (err / (tol * (1.5 if k < 2 else .81))) ** 2) ** -2
        jac = np.column_stack((delta / np.maximum(dist[:, None], .001), np.ones(len(err))))
        prior = np.diag([1., 1., 2.]) * max(.1, weights.sum() * (.032 if tracking else .004))
        step = np.linalg.solve(jac.T @ (weights[:, None]*jac) + prior,
                               jac.T @ (weights*err) + prior @ (initial - guess))
        guess += step
        if np.linalg.norm(step) < .0003:
            break
    if not MIN_R <= guess[2] <= MAX_R:
        return None
    delta = xy - guess[:2]
    error = np.hypot(*delta.T) - guess[2]
    mask = np.abs(error) < tol
    count = int(mask.sum())
    if count < 9:
        return None
    angles = np.arctan2(delta[mask, 1], delta[mask, 0])
    bins = np.floor(angles * 12 / np.pi).astype(int) % 24
    coverage = len(np.unique(bins))
    inner = np.sum(error < -tol)
    outer = np.sum((error > tol) & (error < tol*3))
    ratio = count / (count + 2*inner + outer)
    residual = float(np.median(abs(error[mask])))
    if coverage < 5 or ratio < (.28 if tracking and coverage >= 10 else .37) or residual > tol*.60:
        return None
    # Disconnected patches (e.g. a wall plus a nearby shrub) can span
    # many sectors without ever forming a continuous arc.
    gaps = np.flatnonzero(~np.tile(np.bincount(bins, minlength=24) > 0, 2))
    arc = int(np.diff(gaps).max()-1) if len(gaps) else 24
    return guess, count, coverage, ratio, residual, arc


def _trace(xyz, seed):
    """Find an unambiguous stem segment and follow the axis in both directions."""
    zbin = np.floor(xyz[:, 2] / STEP).astype(int)
    xy = xyz[:, :2]
    r = np.hypot(*(xy-seed[:2]).T)
    close = abs(r-seed[2]) < .105
    layers, hits = np.unique(zbin[close], return_counts=True)
    if len(layers) < 7 or hits.sum() < 80:
        return
    start, end = int(layers.min()), int(layers.max())
    if end-start < 8:
        return
    candidates = []
    for z in range(start, end+1, 3):
        sel = abs(zbin-z) <= 1
        if np.count_nonzero(sel & close) < 10:
            continue
        if np.count_nonzero(sel & (r < seed[2]-.12)) > np.count_nonzero(sel & close):
            continue
        fit = _circle(xy[sel], seed)
        if fit is None:
            continue
        circle, count, coverage, ratio, residual, arc = fit
        if coverage >= 7 and ratio > .55 and np.linalg.norm(circle - seed) < .24:
            candidates.append((coverage * ratio * np.log(count), z, fit))
    if len(candidates) < 2:
        return
    _, base, first = max(candidates, key=lambda item: item[0])
    rows = {base: first}
    for direction in (-1, 1):
        prev = first[0].copy()
        misses = 0
        for z in range(base+direction, base + direction*151, direction):
            if misses >= 4:
                break
            sel = abs(zbin-z) <= 1
            fit = _circle(xy[sel], prev, tracking=True)
            if fit is not None:
                circle, count, coverage, ratio, residual, arc = fit
                if (np.linalg.norm(circle[:2]-prev[:2]) < .085 + .025*misses
                        and abs(circle[2]-prev[2]) < .044 + .012*misses
                        and .53*first[0][2] < circle[2] < 1.6*first[0][2]
                        and np.count_nonzero((zbin == z) & (abs(np.hypot(*(xy-circle[:2]).T)-circle[2]) < .06)) >= 2):
                    rows[z] = fit
                    prev = circle
                    misses = 0
                    continue
            misses += 1
    keys = sorted(rows)
    stats = np.array([[z, *rows[z][0], *rows[z][1:]] for z in keys], float)
    return stats


def _detect(points, seeds):
    tree = cKDTree(points[:, :2])
    results = []
    for _, seed, _ in seeds:
        idx = tree.query_ball_point(seed[:2], seed[2]+.85)
        rows = _trace(points[idx], seed)
        if rows is None or len(rows) < 9:
            continue
        sound = (rows[:, 8] >= 7) & (rows[:, 6] >= .5)
        # A sparse scan can cover the whole circumference with gaps.
        sound |= (rows[:, 5] >= 16) & (rows[:, 6] >= .80)
        if np.count_nonzero(sound) < max(5, .15*len(rows)):
            continue
        med = np.median(rows[:, 1:4], axis=0)
        # Short segments need a clean arc. Corners, bushes and detached
        # branches occasionally fit a circle at several adjacent levels.
        z = (rows[:, 0]+.5)*STEP
        if z[-1]-z[0] < 4.5 and (np.median(rows[:, 6]) < .80 or np.median(rows[:, 5]) < 9):
            continue
        if z[0] > np.quantile(points[idx, 2], .025) + 2.6:
            continue
        slope, offset = np.polyfit(z, rows[:, 1:3], 1)
        deviation = np.linalg.norm(rows[:, 1:3] - z[:, None]*slope - offset, axis=1)
        if np.linalg.norm(slope) > .30 or np.quantile(deviation, .9) > .21:
            continue
        score = np.sum(rows[:, 5]*rows[:, 6])
        results.append((score, med, rows))
    kept = []
    for score, med, rows in sorted(results, key=lambda t: -t[0]):
        if any(np.linalg.norm(med[:2]-other[1][:2]) < .90*(med[2]+other[1][2]) for other in kept):
            continue
        kept.append((score, med, rows))
    return kept


def _profile(rows):
    """Smooth the measured axis. Pool upward radius spikes into a gentle taper."""
    bins = np.arange(rows[0, 0], rows[-1, 0]+1)
    z = (bins+.5)*STEP
    data = np.column_stack([np.interp(bins, rows[:, 0], col) for col in rows[:, 1:4].T])
    data = median_filter(data, size=(5, 1), mode="nearest")
    confidence = np.interp(bins, rows[:, 0], rows[:, 5]*rows[:, 6]**2)
    # Weighted, decreasing isotonic regression. A poorly seen crown must
    # not thicken the whole tree. Allow a wider root flare where observed.
    radii = data[:, 2]
    lower = np.median(radii[:max(5, len(z)//3)])
    blocks = []
    for i, (r, w) in enumerate(zip(radii, confidence)):
        r = min(r, lower*(1.45 if i < 4 else 1.08))
        start = i
        while blocks and blocks[-1][1] < r:
            start, old_r, old_w = blocks.pop()
            r = (old_r*old_w + r*w)/(w+old_w)
            w += old_w
        blocks.append((start, r, w))
    for start, radius, _ in blocks:
        radii[start:] = radius
    data = gaussian_filter1d(data, 3, axis=0, mode="nearest")
    # Drop redundant sections only after fitting. Bound transverse change
    # (axis displacement plus radius error) to 12 mm at every sample.
    keep = {0, len(z)-1}
    pending = [(0, len(z)-1)]
    while pending:
        lo, hi = pending.pop()
        delta = data[lo:hi+1] - np.linspace(data[lo], data[hi], hi-lo+1)
        error = np.linalg.norm(delta[:, :2], axis=1)+abs(delta[:, 2])
        if error.max() > .012:
            k = lo+int(error.argmax())
            keep.add(k)
            pending.extend([(lo, k), (k, hi)])
    return np.column_stack((z, data))[sorted(keep)]


def find_stems(points):
    """Return per-map arrays of (elevation, centre X, centre Y, radius) in m."""
    xyz = np.asarray(points, dtype=float)[:, :3]
    xyz = xyz[np.isfinite(xyz).all(axis=1)]
    if len(xyz) < 80:
        return []
    fits = _detect(xyz, _seeds(xyz))
    return [_profile(f[2]) for f in sorted(fits, key=lambda f: tuple(f[1][:2]))]


def context_faces(vertices, faces, stems, spacing):
    """Replace bark patches with the fitted solids, leaving branches beyond them."""
    if not stems:
        return faces
    centres = vertices[faces].mean(axis=1)
    tree = cKDTree(centres[:, :2])
    keep = np.ones(len(faces), dtype=bool)
    pad = max(.09, min(.20, spacing*1.2))
    for stem in stems:
        z, x, y, r = stem.T
        origin = np.mean(stem[:, 1:3], axis=0)
        extent = np.linalg.norm(stem[:, 1:3]-origin, axis=1).max()+r.max()+pad
        ids = np.asarray(tree.query_ball_point(origin, extent), dtype=int)
        a, b, h = centres[ids].T
        d = np.hypot(a-np.interp(h, z, x), b-np.interp(h, z, y))
        keep[ids[(d < np.interp(h, z, r)+pad) & (h >= z[0]-.08) & (h <= z[-1]+.08)]] = False
    return faces[keep]


SIDES = 32


def add_stem(group, stem, material, units):
    """Join matching points on parallel circles with planar, outward-facing quads."""
    angle = np.arange(SIDES)*2*np.pi/SIDES
    rings = []
    for z, x, y, radius in stem:
        pts = np.column_stack((x+radius*np.cos(angle), y+radius*np.sin(angle), np.full(SIDES, z)))
        rings.append([tuple(p) for p in (pts*units).tolist()])
    paint = dict(material=material, back_material=material)
    group.add_face(rings[0][::-1], **paint)
    group.add_face(rings[-1], **paint)
    for low, high in zip(rings, rings[1:]):
        for j in range(SIDES):
            group.add_face([low[j-1], low[j], high[j], high[j-1]],
                           soft_edges=True, smooth_edges=True, **paint)
