"""Exercise the read-only model handler without binding a network listener."""
import io
import json
from types import SimpleNamespace

import numpy as np
import pytest

from piscan import scan_model as sm
from piscan.web import PiscanRequestHandler
from piscan_pi.recorder import Frame, record_session


def unpack(data):
    assert data[:4] == b"PSM1"
    pos = 8 + int.from_bytes(data[4:8], "little")
    header = json.loads(data[8:pos])
    arrays = []
    for i,n in enumerate(header["sizes"]):
        arrays.append(np.frombuffer(data, "<u4" if i%2 else "<f4", n, pos))
        pos += n*4
    assert pos == len(data)
    return header, arrays


def test_registered_endpoint_and_invalidation(tmp_path):
    project = tmp_path / "projects" / "test--12345678"
    project.mkdir(parents=True)
    x,y = np.mgrid[3:5:.04, -4:-2:.04].reshape(2,-1)
    points = np.column_stack([x,y,x*.1])
    session = record_session(
        project, [Frame(timestamp_ns=0, points=tuple(map(tuple,points)), pose=None, imu=None)],
        name="Map", source="replay", scan_type="interior",
    ).path
    req = object.__new__(PiscanRequestHandler)
    req.server = SimpleNamespace(data_root=tmp_path)
    req.path = f"/api/projects/{project.name}/sessions/{session.name}/scan-model"
    statuses = []
    req.send_response = statuses.append
    req.send_header = lambda *args: None
    req.end_headers = lambda: None
    req.wfile = io.BytesIO()
    req.do_GET()
    assert statuses[-1] == 422
    meta = session / "metadata.json"
    doc = json.loads(meta.read_text())
    doc["frames"]["map_source"] = "point-lio-registered"
    meta.write_text(json.dumps(doc))
    before = set(project.rglob("*"))
    req.wfile = io.BytesIO()
    req.do_GET()
    assert statuses[-1] == 200
    payload = req.wfile.getvalue()
    header,(xyz,triangles,grade,_,raw,detail) = unpack(payload)
    assert header["trees"] == [] and header["paths"] == [] and not len(grade)
    assert len(triangles) > 300 and triangles.max() < len(xyz)//3
    np.testing.assert_allclose(raw.reshape(-1,3),points,atol=1e-6)
    assert not len(detail) or detail.max() < len(points)
    assert sm.scan_model(session) == payload
    assert set(project.rglob("*")) == before
    doc["point_count"] += 1
    meta.write_text(json.dumps(doc))
    with pytest.raises(ValueError,match="incomplete"):
        sm.scan_model(session)


def test_route_registration_and_stationary_dot(tmp_path):
    session = tmp_path/"scans"/"merge"
    session.mkdir(parents=True)
    rows = []
    for i in range(2):
        folder = f"walk{i}"
        source = session.parent / folder
        source.mkdir()
        report = f"processed/lio/{folder}/report.json"
        (source/"metadata.json").write_text(json.dumps({"calibration":{"registration_report":report}}))
        track = (tmp_path/report).with_name("trajectory.csv")
        track.parent.mkdir(parents=True)
        track.write_text("t,px,py,pz\n1,1,2,3\n" + ("2,1,3,3\n3,1,4,3\n" if i else ""))
        rows.append({"folder":folder,"transform":{"yaw_deg":90,"tx":5,"ty":4,"dz":2}})
    (session/"metadata.json").write_text(json.dumps({"calibration":{"merge":{"sources":rows}}}))
    tracks, names = sm._tracks(session)
    dot,walk = [sm._route(t,None,n) for t,n in zip(tracks,names)]
    assert dot["stationary"] and dot["segments"] == [[[3.,5.,5.]]]
    assert not walk["stationary"] and walk["segments"][0][-1] == [1.,5.,5.]
    assert walk["source"] == "walk1"


def test_route_suppresses_jitter_and_splits_gaps():
    still = np.random.default_rng(123).normal(0,.04,(200,3))
    assert sm._route(still,None,"start")["stationary"]
    route = np.array([[0.,0,1],[1,0,1],[6,0,1],[7,0,1]])
    assert len(sm._route(route,None,"walk")["segments"]) == 2


def test_sparse_returns_preserve_coordinates():
    p = np.column_stack([np.arange(10.), np.zeros((10,2))])
    header, (_,_,_,_,raw,detail) = unpack(sm._geometry(p,exterior=False))
    assert header["points"] == 10
    np.testing.assert_array_equal(raw,p.ravel())
    np.testing.assert_array_equal(detail,np.arange(10))
