from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from piscan_pi.api import MAX_BODY, make_server
from piscan_pi.recorder import record_session
from piscan_pi.simulator import synthetic_frames

SITE_ID = "d4e5f6a7-4444-4444-8444-444444444444"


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
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_health(server, data_root) -> None:
    status, payload = get(f"{server}/health")
    assert status == 200
    assert payload["status"] == "ok"
    assert payload["data_root"] == str(data_root)
    assert payload["disk_free_bytes"] > 0


def test_sessions_is_empty_at_first(server) -> None:
    status, payload = get(f"{server}/sessions")
    assert status == 200
    assert payload["sessions"] == []


def test_post_records_and_lists_a_session(server, data_root) -> None:
    status, payload = post(
        f"{server}/sessions",
        {"name": "Avi Redwood - api run", "site_id": SITE_ID, "frames": 3, "points": 5},
    )
    assert status == 201
    assert payload["status"] == "complete"
    assert payload["frames"] == 3
    assert payload["points"] == 15
    assert payload["verified"] is True

    status, listing = get(f"{server}/sessions?complete=1")
    assert status == 200
    assert len(listing["sessions"]) == 1
    row = listing["sessions"][0]
    assert row["folder"] == payload["folder"]
    assert row["verified"] is True
    assert row["source"] == "synthetic"


def test_get_single_session(server) -> None:
    _, created = post(f"{server}/sessions", {"name": "one", "frames": 2, "points": 3})
    status, payload = get(f"{server}/sessions/{created['folder']}")
    assert status == 200
    assert payload["session"]["session_id"] == created["session_id"]
    assert payload["verification"]["ok"] is True


def test_get_unknown_session_is_404(server) -> None:
    status, payload = get(f"{server}/sessions/does_not_exist--00000000")
    assert status == 404
    assert "not found" in payload["error"]


def test_path_traversal_is_rejected(server) -> None:
    for path in ("..", "../..", "%2e%2e", "a/../../b"):
        status, _ = get(f"{server}/sessions/{path}")
        assert status in (400, 404)
        assert status != 200


def test_post_replay(server, data_root) -> None:
    source = record_session(
        data_root,
        synthetic_frames(frames=4, points_per_frame=3),
        name="source",
        site_id=SITE_ID,
    )
    status, payload = post(
        f"{server}/sessions",
        {"name": "replayed", "replay_from": str(source.path), "max_frames": 2, "repeat": 2},
    )
    assert status == 201
    assert payload["source"] == "replay"
    assert payload["frames"] == 4
    assert payload["verified"] is True


def test_post_validation_errors(server) -> None:
    assert post(f"{server}/sessions", {"frames": 1})[0] == 400
    assert post(f"{server}/sessions", {"name": "  "})[0] == 400
    assert post(f"{server}/sessions", {"name": "x", "frames": 0})[0] == 400
    assert post(f"{server}/sessions", {"name": "x", "source": "replay"})[0] == 400
    assert post(f"{server}/sessions", "not json")[0] == 400
    assert post(f"{server}/sessions", "[1,2,3]")[0] == 400
    assert post(f"{server}/sessions", None)[0] == 400


def test_duplicate_session_conflicts(server) -> None:
    body = {"name": "twice", "session_id": "11111111-2222-4333-8444-555555555555"}
    assert post(f"{server}/sessions", body)[0] == 201
    status, payload = post(f"{server}/sessions", body)
    assert status == 409
    assert "refusing to overwrite" in payload["error"]


def test_oversized_body_is_rejected(server) -> None:
    status, payload = post(f"{server}/sessions", {"name": "x" * (MAX_BODY + 10)})
    assert status in (413, 400)


def test_unknown_route_is_404(server) -> None:
    assert get(f"{server}/nope")[0] == 404
    assert post(f"{server}/other", {"name": "x"})[0] == 404


def test_refuses_non_loopback_bind(data_root) -> None:
    with pytest.raises(ValueError):
        make_server(data_root, bind="0.0.0.0", port=0)


def test_requires_existing_data_root(tmp_path) -> None:
    with pytest.raises(ValueError):
        make_server(tmp_path / "missing", port=0)
