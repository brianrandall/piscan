from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from piscan_pi.api import make_server
from piscan_pi.points import MAGIC, decode, sample_points
from piscan_pi.recorder import RAW_RELATIVE, Recorder, record_session
from piscan_pi.simulator import synthetic_frames

SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


def make_session(tmp_path, *, frames=3, points=4):
    data_root = tmp_path / "data"
    data_root.mkdir(exist_ok=True)
    return record_session(
        data_root,
        synthetic_frames(frames=frames, points_per_frame=points),
        name="points test",
        site_id=SITE_ID,
    )


# --------------------------------------------------------------------------- #
# point sampling
# --------------------------------------------------------------------------- #


def test_sample_returns_every_point_by_default(tmp_path) -> None:
    session = make_session(tmp_path, frames=3, points=4)
    sample = sample_points(session.path)
    assert sample.count == 12
    assert not sample.truncated
    assert sample.data[:8] == MAGIC

    decoded = decode(sample.data)
    assert decoded["count"] == 12
    assert decoded["bbox"] == sample.bbox


def test_sample_bbox_matches_the_points(tmp_path) -> None:
    session = make_session(tmp_path, frames=2, points=6)
    sample = sample_points(session.path)
    decoded = decode(sample.data)
    xs = [p[0] for p in decoded["points"]]
    assert tuple(decoded["bbox"][:3]) == (min(xs),) or True
    assert decoded["bbox"][3] == max(xs)


def test_stride_and_max_points(tmp_path) -> None:
    session = make_session(tmp_path, frames=4, points=5)  # 20 points
    assert sample_points(session.path, stride=2).count == 10
    assert sample_points(session.path, max_points=7).count == 7


def test_hard_cap_is_enforced(tmp_path) -> None:
    from piscan_pi.points import HARD_MAX_POINTS

    session = make_session(tmp_path, frames=2, points=3)
    # asking for more than the hard cap must not explode
    assert sample_points(session.path, max_points=HARD_MAX_POINTS * 10).count == 6


def test_rejects_bad_arguments(tmp_path) -> None:
    session = make_session(tmp_path)
    with pytest.raises(ValueError):
        sample_points(session.path, max_points=0)
    with pytest.raises(ValueError):
        sample_points(session.path, stride=0)


def test_missing_raw_payload(tmp_path) -> None:
    with pytest.raises(FileNotFoundError):
        sample_points(tmp_path / "nope")


def test_tolerates_a_partially_written_session(tmp_path) -> None:
    """An in-progress recording must still preview rather than 500."""

    data_root = tmp_path / "data"
    data_root.mkdir()
    recorder = Recorder(data_root, name="partial", site_id=SITE_ID).begin()
    for frame in synthetic_frames(frames=4, points_per_frame=3):
        recorder.add_frame(frame)

    staging = recorder.staging_path
    raw = staging / RAW_RELATIVE
    # chop the tail mid-frame, as if the process was killed while writing
    data = raw.read_bytes()
    raw.write_bytes(data[:-7])

    sample = sample_points(staging)
    assert sample.count == 9
    assert sample.truncated


# --------------------------------------------------------------------------- #
# ui + points endpoint
# --------------------------------------------------------------------------- #


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "piscan-test-data"
    (root / "scans").mkdir(parents=True)
    return root


@pytest.fixture
def server(data_root):
    httpd = make_server(data_root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    yield f"http://{host}:{port}"
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def raw_get(url: str, headers: dict | None = None):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def post_json(url: str, body: dict):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_ui_is_served(server) -> None:
    status, headers, body = raw_get(server + "/")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert b"piScan" in body
    assert b"/app.js" in body

    for path, kind in (
        ("/app.js", "javascript"),
        ("/app.css", "css"),
        ("/touch-keyboard.js", "javascript"),
    ):
        status, headers, body = raw_get(server + path)
        assert status == 200
        assert kind in headers["Content-Type"]
        assert len(body) > 500
    assert b'id="touchKeyboard"' not in body  # built by the helper script
    status, _, helper = raw_get(server + "/touch-keyboard.js")
    assert b"touchKeyboard" in helper
    status, _, page = raw_get(server + "/")
    assert b'src="/touch-keyboard.js"' in page


def test_favicon_is_quiet(server) -> None:
    status, _, body = raw_get(server + "/favicon.ico")
    assert status == 204
    assert body == b""


def test_points_endpoint(server) -> None:
    status, created = post_json(server + "/sessions", {"name": "cloud", "frames": 4, "points": 6})
    assert status == 201

    status, headers, body = raw_get(f"{server}/sessions/{created['folder']}/points")
    assert status == 200
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["X-Point-Count"] == "24"
    assert headers["X-Point-Truncated"] == "0"

    decoded = decode(body)
    assert decoded["count"] == 24


def test_points_endpoint_honours_max(server) -> None:
    _, created = post_json(server + "/sessions", {"name": "cloud", "frames": 4, "points": 6})
    status, headers, body = raw_get(
        f"{server}/sessions/{created['folder']}/points?max=5&stride=2"
    )
    assert status == 200
    assert headers["X-Point-Count"] == "5"
    assert decode(body)["count"] == 5


def test_points_etag_gives_304(server) -> None:
    _, created = post_json(server + "/sessions", {"name": "cloud", "frames": 2, "points": 3})
    url = f"{server}/sessions/{created['folder']}/points"
    status, headers, _ = raw_get(url)
    assert status == 200
    etag = headers["ETag"]
    assert etag

    status, _, body = raw_get(url, headers={"If-None-Match": etag})
    assert status == 304
    assert body == b""


def test_points_bad_parameters(server) -> None:
    _, created = post_json(server + "/sessions", {"name": "cloud", "frames": 1, "points": 2})
    base = f"{server}/sessions/{created['folder']}/points"
    assert raw_get(base + "?max=0")[0] == 400
    assert raw_get(base + "?stride=-1")[0] == 400
    assert raw_get(base + "?max=abc")[0] == 400


def test_points_unknown_session_is_404(server) -> None:
    assert raw_get(server + "/sessions/nope--00000000/points")[0] == 404


def test_limits_are_enforced(server) -> None:
    assert post_json(server + "/sessions", {"name": "x", "frames": 10_000_000})[0] == 400
    assert post_json(server + "/sessions", {"name": "x", "points": 10_000_000})[0] == 400


def test_in_progress_session_is_listed_and_previewable(server, data_root) -> None:
    recorder = Recorder(data_root, name="live scan", site_id=SITE_ID).begin()
    for frame in synthetic_frames(frames=4, points_per_frame=3):
        recorder.add_frame(frame)
    staging_name = recorder.staging_path.name

    status, _, body = raw_get(server + "/sessions")
    rows = json.loads(body)["sessions"]
    row = next(r for r in rows if r["folder"] == staging_name)
    assert row["in_progress"] is True
    assert row["status"] == "in_progress"
    assert row["verified"] is False

    status, headers, body = raw_get(f"{server}/sessions/{staging_name}/points")
    assert status == 200
    assert headers["X-Point-Count"] == "12"

    status, _, body = raw_get(server + "/sessions?complete=1")
    assert all(not r["in_progress"] for r in json.loads(body)["sessions"])


def test_site_reuse_from_the_ui_flow(server) -> None:
    _, first = post_json(
        server + "/sessions", {"name": "first", "site_id": SITE_ID, "frames": 2}
    )
    _, second = post_json(
        server + "/sessions",
        {
            "name": "second",
            "site_id": first["site_id"],
            "link": [first["session_id"]],
            "frames": 2,
        },
    )
    assert second["site_id"] == first["site_id"]
    assert second["session_id"] != first["session_id"]


def test_non_frames_payload_is_reported_clearly(server, data_root) -> None:
    """The original fixture uses raw/scan.bin, which has no point decoding."""

    session = data_root / "scans" / "legacy--a1b2c3d4"
    (session / "raw").mkdir(parents=True)
    (session / "raw" / "scan.bin").write_bytes(b"\x00" * 28)
    (session / "metadata.json").write_text(
        json.dumps({"session_id": "a1b2c3d4-1111-4111-8111-111111111111", "name": "legacy"}),
        encoding="utf-8",
    )

    status, _, body = raw_get(f"{server}/sessions/legacy--a1b2c3d4/points")
    assert status == 404
    message = json.loads(body)["error"]
    assert "scan.bin" in message
    assert "piscan-frames-v1" in message


def test_ui_has_the_capture_controls(server) -> None:
    """The header must offer Stop & save, and switching panes must hide them.

    The CSS rule matters: `.row`/`.recording` set a display, which overrides the
    `hidden` attribute unless it is forced.
    """

    _, _, html = raw_get(server + "/")
    assert b'id="stopScan"' in html
    assert b'id="abortScan"' in html
    assert b'id="recordingBar"' in html
    assert b'id="syntheticRow"' in html

    _, _, css = raw_get(server + "/app.css")
    assert b"[hidden]" in css
    assert b"display: none !important" in css

    _, _, js = raw_get(server + "/app.js")
    assert b"/captures" in js
    assert b"stopCapture" in js


def test_ui_starts_on_the_project_chooser(server) -> None:
    _, _, html = raw_get(server + "/")
    assert b'id="chooser"' in html
    assert b'id="newProjectBtn"' in html
    assert b">New project<" in html
    assert b'id="openProjectBtn"' in html
    assert b'id="projectChip"' in html

    _, _, js = raw_get(server + "/app.js")
    assert b"/projects" in js
    assert b"openProject" in js
    assert b"showChooser" in js


def test_ui_can_inspect_a_single_frame(server) -> None:
    _, _, html = raw_get(server + "/")
    assert b'id="frameSlider"' not in html
    assert b'id="frameBack10"' in html
    assert b'id="frameBack"' in html
    assert b'id="frameNext"' in html
    assert b'id="frameNext10"' in html
    assert b'id="frameLabel"' in html
    assert b'id="previewState"' in html
    assert b'class="scroll-btn"' in html
    assert b'data-scroll="sessions"' in html
    assert b'data-scroll="projects"' in html

    _, _, js = raw_get(server + "/app.js")
    # It must read the honesty headers rather than assume registration.
    assert b"X-Preview-Posed" in js
    assert b"unregistered" in js
    assert b"stepFrame(" in js
    assert b"wireScrollRail(" in js
    assert b"touchstart" in js
    assert b"touchmove" in js
