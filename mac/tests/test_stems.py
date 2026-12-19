"""Regression tests for automatic exterior SKP geometry."""
from collections import Counter

import numpy as np
import pytest

from piscan.stems import find_stems, context_faces


def _partial_trees():
    rng = np.random.default_rng(142)
    clouds = []
    for x, r in [(0., .26), (3., .46)]:
        h = rng.uniform(0, 7, 6000)
        theta = rng.uniform(-2.15, 1.25, len(h))
        radius = r - .009*h + rng.normal(0, .012, len(h))
        clouds.append(np.column_stack((x+.035*h+radius*np.cos(theta), radius*np.sin(theta), h)))
    wall = np.column_stack((rng.uniform(-1, 5, 5000), rng.normal(3, .012, 5000), rng.uniform(0, 8, 5000)))
    foliage = rng.normal([1, 1, 5], [.8, .8, .8], (2000, 3))
    return np.vstack([wall, foliage, *clouds])


def test_partial_leaning_trunks_and_clutter():
    detected = find_stems(_partial_trees())
    assert len(detected) == 2
    for stem, x, r in zip(detected, (0., 3.), (.26, .46)):
        z, cx, cy, radius = stem.T
        assert z[0] < .5 and z[-1] > 6.5
        assert np.max(abs(cx-(x+.035*z))) < .05
        assert np.max(abs(cy)) < .05
        assert np.max(abs(radius-(r-.009*z))) < .035
        assert radius[0] > radius[-1]+.025


def test_closed_group_and_context_tag(tmp_path):
    openskp = pytest.importorskip("openskp")
    from piscan.skp_export import _surface_bytes
    stem = np.array([[0., 0., 0., .3], [1., .05, -.1, .25], [3., .1, -.08, .2]])
    v = np.array([[.31, 0, .5], [.31, .02, .5], [.31, 0, .6],
                  [.31, 0, 4], [.31, .02, 4], [.31, 0, 4.1]])
    f = context_faces(v, np.arange(6).reshape(2, 3), [stem], .08)
    assert f.tolist() == [[3, 4, 5]]
    p = tmp_path / "tagged.skp"
    p.write_bytes(_surface_bytes(v, f, [stem]))
    model = openskp.SkpFile(str(p)).parse()
    assert {i.name: i.layer for i in model.root.instances} == {
        "Measured scan surface": "Scan context", "Tree T01": "Tree T01"}
    group = next(g for g in model.definitions.values() if g.name == "Tree T01")
    uses = Counter(e for face in group.faces.values() for loop in face.loops for e, _ in loop)
    assert len(group.vertices) == 96 and len(group.faces) == 66
    assert len(uses) == len(group.edges) and set(uses.values()) == {2}


def test_wide_partial_trunk():
    rng = np.random.default_rng(4)
    z = rng.uniform(0, 9, 5000)
    a = rng.uniform(-1.7, 1.7, len(z))
    r = 1.4-z*.015+rng.normal(0, .022, len(z))
    points = np.column_stack((r*np.cos(a)+z*.055, r*np.sin(a), z))
    stem, = find_stems(points)
    assert stem[0, 3] == pytest.approx(1.4, abs=.04)
    assert stem[-1, 3] == pytest.approx(1.265, abs=.04)
    assert stem[-1, 1] == pytest.approx(.495, abs=.05)
