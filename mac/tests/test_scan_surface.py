"""Geometry and round-trip checks independent of a live scanner."""
import json

import numpy as np
import pytest
from scipy.spatial import cKDTree

from piscan.scan_surface import reconstruct_surface


def _sample():
    # Two thin horizontal sheets and a disjoint vertical wall, offset from
    # the origin so mirroring or transposing axes cannot pass unnoticed.
    a, b = np.mgrid[1:3:.04, -4:-2:.04].reshape(2, -1)
    return np.vstack([
        np.column_stack((a, b, np.full_like(a, z))) for z in (.24, 2.21)
    ] + [np.column_stack((np.full_like(a, 4.3), b, a - .9))])


def test_no_curtain_between_sheets():
    p = _sample()
    v, f, h = reconstruct_surface(p, max_faces=1400)
    assert 100 < len(f) <= 1400
    assert not ((v[:, 0] < 3.6) & (v[:, 2] > .4) & (v[:, 2] < 2)).any()
    assert cKDTree(p).query(v[f].mean(1))[0].max() < .2
    assert np.quantile(cKDTree(v).query(p)[0], .9) < .20
    assert len(np.unique(np.sort(f, axis=1), axis=0)) == len(f)
    edges = np.sort(np.stack((f, np.roll(f, 1, axis=1)), axis=2).reshape(-1, 2))
    assert np.unique(edges, axis=0, return_counts=True)[1].max() == 2


def test_partial_leaning_trunk_follows_observed_arc():
    t, z = np.mgrid[-1.35:1.35:.035, .2:4:.04].reshape(2, -1)
    r = .48 - .025*z + .045*np.cos(3*t)
    p = np.column_stack((.12*z + r*np.cos(t), r*np.sin(t), z))
    v, f, spacing = reconstruct_surface(p)
    centres = v[f].mean(1)
    distances = cKDTree(p).query(centres)[0]
    # At the open endpoints the tangent can extend by about one cell.
    # Check fidelity separately on the observed face and along its fringe.
    x, _, z = centres.T
    inside = (x - .12*z > .16) & (z > .2) & (z < 3.96)
    assert inside.mean() > .5
    assert np.quantile(distances[inside], .95) < .03
    assert np.quantile(distances, .95) < spacing
    assert (v[:, 0] - .12*v[:, 2]).min() > -.08
    assert np.ptp(v[:, 2]) > 3.6


def test_isolated_points_cannot_form_a_model():
    with pytest.raises(ValueError, match="no locally supported"):
        reconstruct_surface(np.eye(3).repeat(10, axis=0))


def test_cli_and_auto_export_share_one_surface(tmp_path):
    openskp = pytest.importorskip("openskp")
    from piscan.cli import main
    from piscan.skp_export import auto_export_registered, export_surface, ExportError
    from piscan.site_document import SiteBuild, write_site_outputs
    from piscan_pi.recorder import Frame, record_session

    project = tmp_path / "projects" / "sample--12345678"
    project.mkdir(parents=True)
    points = _sample()
    session = record_session(
        project, [Frame(timestamp_ns=0, points=tuple(map(tuple, points)), pose=None, imu=None)],
        name="Map", source="replay", scan_type="interior",
    ).path
    with pytest.raises(ExportError, match="registered"):
        export_surface(session)
    meta = session / "metadata.json"
    data = json.loads(meta.read_text())
    data["frames"]["map_source"] = "point-lio-registered"
    meta.write_text(json.dumps(data))
    assert main(["export", "--data-root", str(tmp_path), "--session", str(session)]) == 0
    result = export_surface(session)
    assert result.stats["cached"]
    assert result.path.name == session.name + "-surface.skp"
    assert result.bytes <= 15_000_000
    skp = openskp.SkpFile(str(result.path))
    group, = skp.parse().definitions.values()
    assert len(group.faces) == result.stats["faces"]
    assert all(e.soft and e.smooth for e in group.edges.values())
    prim, = skp.build_scene().surface_primitives
    v = np.asarray(prim.positions).reshape(-1, 3)[:, [0, 2, 1]] * [1, -1, 1]
    assert cKDTree(points).query(v)[0].max() < .2
    assert len(auto_export_registered(tmp_path, project)["skipped"]) == 1
    build = SiteBuild({"exports": {}}, ground_faces=[[(1, -4, .24), (2, -4, .24), (2, -3, .24)]])
    paths = write_site_outputs(build, project, session_name=session.name)
    assert paths["skp"] == result.path
    saved = result.path.read_bytes()
    data["point_count"] += 1
    meta.write_text(json.dumps(data))
    assert auto_export_registered(tmp_path, project)["failed"]
    assert result.path.read_bytes() == saved


def test_asymmetric_profile_faces_positive_x_in_cad_mode():
    from piscan.reconstruct import radial_profile

    t = np.linspace(0, 2*np.pi, 320, endpoint=False)
    r = .5 + .1*np.cos(t)
    xy = np.column_stack([r*np.cos(t), r*np.sin(t)])
    radii, _ = radial_profile((0, 0), xy, np.ones(len(xy), dtype=bool))
    assert np.argmax(radii) == 0 and np.argmin(radii) == 8
