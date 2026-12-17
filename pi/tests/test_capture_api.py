from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from piscan_pi.api import make_server
from piscan_pi.verify import verify_session

SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


@pytest.fixture
def data_root(tmp_path):
    root = tmp_path / "piscan-test-data"
    (root / "scans").mkdir(parents=True)
    return root


@pytest.fixture
def server(data_root):
    httpd = make_server(
        data_root, port=0, sensor={"host_ip": "127.0.0.1", "host_port": 0, "idle_timeout": 30}
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    yield f"http://{host}:{port}"
    httpd.capture_manager.shutdown()
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=5)


def get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def post(url: str, body: dict | str | None) -> tuple[int, dict]:
    data = None if body is None else (body if isinstance(body, str) else json.dumps(body))
    request = urllib.request.Request(
        url,
        data=data.encode("utf-8") if data is not None else None,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def wait_for_capture(server: str, *, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status, payload = get(f"{server}/captures")
        assert status == 200
        if payload["state"] != "recording":
            return payload
        time.sleep(0.02)
    raise AssertionError("capture did not finish")


def test_captures_is_idle_at_first(server) -> None:
    status, payload = get(f"{server}/captures")
    assert status == 200
    assert payload["state"] == "idle"
    assert payload["frames"] == 0


def test_start_and_stop_a_live_capture(server, data_root) -> None:
    status, started = post(
        f"{server}/captures",
        {"name": "Avi Redwood - live capture", "frames": 400, "points": 8, "rate": 200},
    )
    assert status == 202
    assert started["state"] in ("starting", "recording")

    time.sleep(0.08)
    status, progress = get(f"{server}/captures")
    assert status == 200
    assert progress["state"] == "recording"
    assert progress["frames"] > 0

    status, stopped = post(f"{server}/captures/stop", None)
    assert status == 200
    assert stopped["state"] == "complete"
    assert stopped["promoted"]
    assert verify_session(str(stopped["promoted"])).ok

    # The session appears in the normal listing, like any other capture.
    status, listing = get(f"{server}/sessions?complete=1")
    assert status == 200
    assert [row["folder"] for row in listing["sessions"]] == [stopped["folder"]]


def test_second_capture_is_rejected_with_409(server) -> None:
    status, _ = post(
        f"{server}/captures",
        {"name": "first", "frames": 4000, "points": 5, "rate": 200},
    )
    assert status == 202

    status, payload = post(
        f"{server}/captures", {"name": "second", "frames": 5, "points": 5}
    )
    assert status == 409
    assert "already running" in payload["error"]

    # The batch path must refuse too: one recorder.
    status, payload = post(f"{server}/sessions", {"name": "batch", "frames": 2})
    assert status == 409
    assert "live capture" in payload["error"]

    post(f"{server}/captures/stop", None)


def test_abort_discards_the_capture(server, data_root) -> None:
    post(
        f"{server}/captures",
        {"name": "Avi Redwood - abandoned", "frames": 4000, "points": 5, "rate": 200},
    )
    time.sleep(0.05)

    status, payload = post(f"{server}/captures/abort", None)
    assert status == 200
    assert payload["state"] == "aborted"
    assert list((data_root / "scans").iterdir()) == []


def test_live_capture_reports_its_socket(server) -> None:
    status, started = post(f"{server}/captures", {"name": "sensor", "source": "live"})
    assert status == 202
    assert started["source"] == "live"
    assert started["source_details"]["sensor_udp"]["port"] > 0

    status, aborted = post(f"{server}/captures/abort", None)
    assert status == 200
    assert aborted["state"] == "aborted"


def test_capture_accepts_multiple_links(server) -> None:
    status, payload = post(
        f"{server}/captures",
        {
            "name": "Avi Redwood - multi",
            "site_id": SITE_ID,
            "link": ["7de7d37f-b5aa-4da1-bf4a-a53804e50d72", "802ab586-123a-497c-8792-aa176834d88c"],
            "frames": 3,
            "points": 4,
        },
    )
    assert status == 202
    final = wait_for_capture(server)
    assert final["state"] == "complete"

    metadata = json.loads(
        (Path(final["promoted"]) / "metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["linked_session_ids"] == [
        "7de7d37f-b5aa-4da1-bf4a-a53804e50d72",
        "802ab586-123a-497c-8792-aa176834d88c",
    ]


def test_capture_validation(server) -> None:
    status, payload = post(f"{server}/captures", {})
    assert status == 400 and "name" in payload["error"]

    status, payload = post(f"{server}/captures", {"name": "x", "source": "magic"})
    assert status == 400 and "unknown source" in payload["error"]

    status, payload = post(
        f"{server}/captures", {"name": "x", "source": "replay"}
    )
    assert status == 400 and "replay_from" in payload["error"]

    status, payload = post(
        f"{server}/captures", {"name": "x", "link": [1, 2]}
    )
    assert status == 400 and "link" in payload["error"]


def test_health_reports_capture_state(server) -> None:
    status, payload = get(f"{server}/health")
    assert status == 200
    assert payload["capture"] == "idle"


def test_capture_runs_while_a_client_is_absent(server) -> None:
    """The recording must not depend on the request that started it."""

    post(
        f"{server}/captures",
        {"name": "Avi Redwood - detached", "frames": 20, "points": 6, "rate": 20},
    )
    # No polling at all for a whole second: the capture must keep going.
    time.sleep(1.0)
    status, payload = get(f"{server}/captures")
    assert status == 200
    assert payload["frames"] >= 10


def test_projects_group_sessions_by_site(server) -> None:
    for name, site in (
        ("Avi Redwood - north", SITE_ID),
        ("Avi Redwood - south", SITE_ID),
        ("Other site", "0f7b5c56-25cf-46d8-8427-b760feb099bc"),
    ):
        status, _ = post(
            f"{server}/captures",
            {"name": name, "site_id": site, "frames": 2, "points": 4, "realtime": False},
        )
        assert status == 202
        wait_for_capture(server)

    status, payload = get(f"{server}/projects")
    assert status == 200
    projects = payload["projects"]
    assert len(projects) == 2

    by_site = {project["site_id"]: project for project in projects}
    assert by_site[SITE_ID]["sessions"] == 2
    assert by_site[SITE_ID]["name"] == "Avi Redwood - north"
    assert by_site[SITE_ID]["points"] == 2 * 2 * 4
    assert by_site[SITE_ID]["verified"] is True
    other = by_site["0f7b5c56-25cf-46d8-8427-b760feb099bc"]
    assert other["sessions"] == 1

    # Newest project first.
    assert projects[0]["site_id"] == "0f7b5c56-25cf-46d8-8427-b760feb099bc"


def test_projects_is_empty_without_sessions(server) -> None:
    status, payload = get(f"{server}/projects")
    assert status == 200
    assert payload["projects"] == []


def test_points_reports_whether_the_preview_is_registered(server) -> None:
    import urllib.request

    status, payload = post(
        f"{server}/captures",
        {"name": "posed", "frames": 3, "points": 4, "realtime": False},
    )
    assert status == 202
    final = wait_for_capture(server)
    folder = final["folder"]

    request = urllib.request.Request(
        f"{server}/sessions/{folder}/points?max=1000"
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        headers = response.headers
        response.read()

    # A synthetic capture says nothing about its point frame, so the preview
    # must not silently claim to be registered.
    assert headers["X-Preview-Posed"] == "0"
    assert headers["X-Preview-Frames"] == "0/3"
    assert headers["X-Preview-Frame-Index"] == "-1"


def test_single_frame_preview(server) -> None:
    status, _ = post(
        f"{server}/captures",
        {"name": "frames", "frames": 4, "points": 5, "realtime": False},
    )
    assert status == 202
    final = wait_for_capture(server)
    folder = final["folder"]

    status, payload = get(f"{server}/sessions/{folder}")
    assert status == 200

    import urllib.request

    with urllib.request.urlopen(
        f"{server}/sessions/{folder}/points?max=1000&frame=2", timeout=20
    ) as response:
        headers = response.headers
        body = response.read()
    assert headers["X-Preview-Frame-Index"] == "2"
    assert int(headers["X-Point-Count"]) == 5
    assert body[:8] == b"PSCNPTS1"

    status, error = get(f"{server}/sessions/{folder}/points?frame=99")
    assert status == 404
    assert "frame" in error["error"]

    status, error = get(f"{server}/sessions/{folder}/points?frame=abc")
    assert status == 400


def test_scan_type_is_recorded_and_grouped(server) -> None:
    status, payload = post(
        f"{server}/captures",
        {
            "name": "Avi Redwood - exterior",
            "scan_type": "exterior",
            "frames": 2,
            "points": 4,
            "realtime": False,
        },
    )
    assert status == 202
    final = wait_for_capture(server)

    import json as _json

    metadata = _json.loads(open(final["promoted"] + "/metadata.json").read())
    assert metadata["scan_type"] == "exterior"

    status, projects = get(f"{server}/projects")
    assert projects["projects"][0]["scan_type"] == "exterior"

    status, error = post(
        f"{server}/captures", {"name": "bad", "scan_type": "underground"}
    )
    assert status == 400


def test_sensor_start_and_standby_endpoints(server, monkeypatch) -> None:
    calls: list[tuple[str, object]] = []

    def fake_start(sensor, **kwargs):
        calls.append(("start", sensor))
        return {"status": 1}

    def fake_stop(sensor, **kwargs):
        calls.append(("standby", sensor))
        return {"status": 1}

    monkeypatch.setattr("piscan_pi.api.start_sensor", fake_start)
    monkeypatch.setattr("piscan_pi.api.stop_sensor", fake_stop)

    status, payload = post(f"{server}/sensor/start", None)
    assert status == 200
    assert payload["action"] == "start"
    assert payload["warmup_seconds"] == 60.0
    status, payload = post(f"{server}/sensor/standby", None)
    assert status == 200
    assert payload["action"] == "standby"
    assert [name for name, _ in calls] == ["start", "standby"]


def test_sensor_start_failure_reports_503(server, monkeypatch) -> None:
    from piscan_pi.l2_control import SensorCommandError

    def failing(sensor, **kwargs):
        raise SensorCommandError("L2 did not acknowledge")

    monkeypatch.setattr("piscan_pi.api.start_sensor", failing)
    status, payload = post(f"{server}/sensor/start", None)
    assert status == 503
    assert "acknowledge" in payload["error"]


def test_abort_live_capture_sends_sensor_standby(data_root, monkeypatch) -> None:
    import socket

    from piscan_pi.api import make_server

    calls = []

    def fake_stop(sensor, **kwargs):
        calls.append(sensor)
        return {"status": 1}

    monkeypatch.setattr("piscan_pi.api.stop_sensor", fake_stop)
    httpd = make_server(
        data_root,
        port=0,
        sensor={
            "host_ip": "127.0.0.1",
            "host_port": 0,
            "sensor_ip": "127.0.0.1",
            "sensor_port": 6101,
            "idle_timeout": 30,
        },
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    url = f"http://{host}:{port}"
    try:
        status, started = post(f"{url}/captures", {"name": "abort live", "source": "live"})
        assert status == 202
        udp_port = started["source_details"]["sensor_udp"]["port"]
        # Give the capture thread a moment to bind/record.
        time.sleep(0.1)
        status, payload = post(f"{url}/captures/abort", None)
        assert status == 200
        assert payload["state"] == "aborted"
        assert len(calls) == 1
        # Sensor data socket must be free immediately after abort.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.bind(("127.0.0.1", udp_port))
        finally:
            probe.close()
    finally:
        httpd.capture_manager.shutdown()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_stop_live_capture_sends_sensor_standby(data_root, monkeypatch) -> None:
    import socket

    from piscan_pi.api import make_server

    calls = []

    def fake_stop(sensor, **kwargs):
        calls.append((sensor, kwargs))
        return {"status": 1}

    monkeypatch.setattr("piscan_pi.api.stop_sensor", fake_stop)
    httpd = make_server(
        data_root,
        port=0,
        sensor={
            "host_ip": "127.0.0.1",
            "host_port": 0,
            "sensor_ip": "127.0.0.1",
            "sensor_port": 6101,
            "idle_timeout": 30,
        },
    )
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    url = f"http://{host}:{port}"
    try:
        status, started = post(
            f"{url}/captures", {"name": "save live", "source": "live"}
        )
        assert status == 202
        udp_port = started["source_details"]["sensor_udp"]["port"]
        time.sleep(0.1)
        status, payload = post(f"{url}/captures/stop", None)
        assert status == 200
        assert payload["state"] in ("complete", "failed")
        assert len(calls) == 1
        assert calls[0][0]["sensor_ip"] == "127.0.0.1"
        # The capture's receive socket is free before the sensor command binds.
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.bind(("127.0.0.1", udp_port))
        finally:
            probe.close()
    finally:
        httpd.capture_manager.shutdown()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
