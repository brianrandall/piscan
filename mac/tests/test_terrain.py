"""Exterior grade, tag independence and trajectory handling."""
import json

import numpy as np
import pytest

from piscan.terrain import fit_terrain, heights_at, meet_grade, read_routes


def _hill():
    x,y = np.mgrid[-8:8.01:.15,-3:3:.15]
    z = np.minimum(.18*x, -.53*x) + .05*y
    return np.column_stack([x.ravel(),y.ravel(),z.ravel()])


def test_path_supports_descent_and_preserves_crest():
    rng = np.random.default_rng(41)
    x = np.linspace(-7, 7, 169)
    track = np.column_stack([x,0*x,np.minimum(.18*x,-.53*x)+1.83])
    points = _hill()
    points = points[points[:,0] < 3]
    points[:,2] += rng.normal(0,.018,len(points))
    stops = np.tile(track[-1],(45,1))
    stops[:,2] -= np.linspace(0,1,len(stops))
    ground = fit_terrain(np.vstack([points,points+[0,0,5]]), [np.vstack([track,stops])])
    assert ground.offsets[0] == pytest.approx(1.83,abs=.16)
    profile = heights_at(ground,track[:,:2])
    assert np.isfinite(profile).all()
    assert 1 < profile.max()-profile[0] < 1.6
    assert 3.25 < profile.max()-profile[-1] < 4.1
    assert np.isnan(heights_at(ground,np.array([[50,30]]))[0])
    assert len(ground.faces) < 500


def test_no_track_and_missing_floor():
    xyz = _hill()
    grade = fit_terrain(xyz)
    assert grade is not None and grade.offsets == []
    assert fit_terrain(xyz[:15]) is None
    assert fit_terrain(np.column_stack([np.arange(120),np.zeros((120,2))])) is None
    stem = np.array([[.4,1.,0.,.3],[4.,1.,.05,.23]])
    extended, = meet_grade([stem], grade)
    np.testing.assert_array_equal(extended[1:],stem)
    assert extended[0,0] < heights_at(grade,stem[:1,1:3])[0]
    far = stem + [0,50,0,0]
    assert meet_grade([far],grade)[0] is far


def test_registered_merge_uses_placed_track_and_invalidates_cache(tmp_path):
    from piscan.skp_export import _surface_stamp
    merged = tmp_path / "scans" / "merge"
    source = merged.parent / "walk"
    folder = tmp_path / "processed" / "lio" / "original"
    folder.mkdir(parents=True)
    source.mkdir(parents=True)
    (merged/"raw").mkdir(parents=True)
    (merged/"raw/frames.bin").write_bytes(b"x")
    (source/"metadata.json").write_text(json.dumps({
        "session_id":"abc", "calibration":{"registration_report":"processed/lio/original/report.json"}}))
    row = {"folder":"walk", "session_id":"abc", "transform":{"yaw_deg":90,"tx":3,"ty":4,"dz":5}}
    (merged/"metadata.json").write_text(json.dumps({
        "scan_type":"exterior","calibration":{"merge":{"sources":[row]}}}))
    before = _surface_stamp(merged)
    assert not read_routes(merged)
    file = folder/"trajectory.csv"
    file.write_text("timestamp_ns,px,py,pz\n1,1,2,3\n2,1,3,4\n3,1,4,5\n")
    assert before != _surface_stamp(merged)
    route, = read_routes(merged)
    np.testing.assert_allclose(route[0], [1,5,8])
    file.write_text("header\n1,no,bad,data\n")
    assert not read_routes(merged)


def test_ground_has_its_own_tag(tmp_path):
    openskp = pytest.importorskip("openskp")
    from piscan.skp_export import _surface_bytes
    ground = fit_terrain(_hill())
    file = tmp_path / "ground.skp"
    file.write_bytes(_surface_bytes(np.eye(3),np.array([[0,1,2]]),terrain=ground))
    m = openskp.SkpFile(str(file)).parse()
    assert {i.layer for i in m.root.instances} == {"Ground","Scan context"}
    group = next(g for g in m.definitions.values() if g.name == "Ground")
    assert len(group.faces) == len(ground.faces)
    assert all(e.soft and e.smooth for e in group.edges.values())
    assert all(f.normal[2]>0 for f in group.faces.values())
