from __future__ import annotations

import json

import pytest

from piscan import cli, pull
from piscan.importer import ImportResult, import_session
from piscan.pull import PullError, list_remote_completed, pull_completed, watch_completed

from conftest import make_session


def remote_row(folder: str, session_id: str | None) -> dict:
    return {
        "folder": folder,
        "relative_path": f"scans/{folder}",
        "session_id": session_id,
        "status": "complete",
        "complete_marker": True,
    }


def test_list_remote_completed_quotes_and_parses(monkeypatch) -> None:
    captured: dict = {}

    class FakeCompleted:
        returncode = 0
        stderr = ""
        stdout = json.dumps(
            {
                "sessions": [
                    remote_row("b_scan--22222222", "s2"),
                    remote_row("a_scan--11111111", "s1"),
                ]
            }
        )

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["timeout"] = kwargs.get("timeout")
        return FakeCompleted()

    monkeypatch.setattr(pull.subprocess, "run", fake_run)

    rows = list_remote_completed(
        host="piscan",
        remote_root="/mnt/piscan data",
        remote_script="~/Documents/piScan/pi/scripts/list-completed.py",
    )

    command = captured["command"]
    assert command[:4] == ["ssh", "-o", "BatchMode=yes", "piscan"]
    remote = command[4]
    assert '"$HOME"/Documents/piScan/pi/scripts/list-completed.py' in remote
    assert "'/mnt/piscan data'" in remote
    assert "--data-root" in remote and "--complete" in remote and "--json" in remote
    assert captured["timeout"] == 60.0
    assert [row["folder"] for row in rows] == ["a_scan--11111111", "b_scan--22222222"]


def test_list_remote_completed_reports_ssh_failure(monkeypatch) -> None:
    class FakeCompleted:
        returncode = 255
        stdout = ""
        stderr = "ssh: connect to host piscan port 22: Connection refused\n"

    monkeypatch.setattr(pull.subprocess, "run", lambda *args, **kwargs: FakeCompleted())

    with pytest.raises(PullError, match="ssh to piscan failed"):
        list_remote_completed(host="piscan", remote_root="/mnt/piscan-data")


def test_list_remote_completed_rejects_a_path_as_folder(monkeypatch) -> None:
    class FakeCompleted:
        returncode = 0
        stderr = ""
        stdout = json.dumps({"sessions": [remote_row("../escape", "s1")]})

    monkeypatch.setattr(pull.subprocess, "run", lambda *args, **kwargs: FakeCompleted())

    with pytest.raises(ValueError):
        list_remote_completed(host="piscan", remote_root="/mnt/piscan-data")


def test_pull_imports_only_new_sessions(tmp_path, data_root, session_dir) -> None:
    existing = import_session(data_root=data_root, session=session_dir)
    assert existing.status == "imported"

    second = make_session(
        tmp_path,
        name="Avi Redwood - second pass",
        session_id="bbbbbbbb-2222-4222-8222-222222222222",
        site_id="cccccccc-3333-4333-8333-333333333333",
    )
    sources = {session_dir.name: session_dir, second.name: second}
    calls: list[str] = []

    def fake_importer(**kwargs):
        calls.append(kwargs["scan"])
        assert kwargs["host"] == "piscan"
        return import_session(
            data_root=kwargs["data_root"],
            session=sources[kwargs["scan"]],
            contracts_root=kwargs["contracts_root"],
        )

    rows = [
        remote_row(existing.destination.name, existing.session_id),
        remote_row(second.name, "bbbbbbbb-2222-4222-8222-222222222222"),
    ]

    result = pull_completed(
        data_root=data_root,
        host="piscan",
        remote_root="/mnt/piscan-data",
        lister=lambda: rows,
        importer=fake_importer,
    )

    assert result.ok
    assert calls == [second.name]
    assert result.imported == [second.name]
    assert result.present == [existing.destination.name]
    assert sorted(path.name for path in (data_root / "projects").glob("*/scans/*")) == sorted(
        [existing.destination.name, second.name]
    )
    # A new import rebuilds the catalog for its site.
    second_site = next(
        catalog
        for catalog in result.catalog
        if catalog.site_id == "cccccccc-3333-4333-8333-333333333333"
    )
    assert second_site.revision == 1
    assert second_site.session_count == 1


def test_quarantined_session_is_not_retried_until_requested(data_root) -> None:
    calls: list[str] = []

    def failing_importer(**kwargs):
        calls.append(kwargs["scan"])
        return ImportResult(
            status="quarantined",
            quarantine=data_root / ".quarantine" / "bad",
            errors=["raw/scan.bin hash mismatch"],
        )

    kwargs = dict(
        data_root=data_root,
        host="piscan",
        remote_root="/mnt/piscan-data",
        lister=lambda: [remote_row("bad_scan--11111111", "s1")],
        importer=failing_importer,
    )

    first = pull_completed(**kwargs)
    assert [folder for folder, _ in first.quarantined] == ["bad_scan--11111111"]
    assert not first.ok
    state = json.loads((data_root / ".pull-state.json").read_text(encoding="utf-8"))
    assert "s1" in state["quarantined"]

    second = pull_completed(**kwargs)
    assert calls == ["bad_scan--11111111"]
    assert second.quarantined == []
    assert [folder for folder, _ in second.skipped_quarantined] == [
        "bad_scan--11111111"
    ]

    retried = pull_completed(**kwargs, retry_quarantined=True)
    assert calls == ["bad_scan--11111111", "bad_scan--11111111"]
    assert [folder for folder, _ in retried.quarantined] == ["bad_scan--11111111"]


def test_pull_dry_run_imports_nothing(data_root) -> None:
    def exploding_importer(**kwargs):  # pragma: no cover - must not be called
        raise AssertionError("dry run must not import")

    result = pull_completed(
        data_root=data_root,
        host="piscan",
        remote_root="/mnt/piscan-data",
        dry_run=True,
        lister=lambda: [remote_row("new_scan--11111111", "s1")],
        importer=exploding_importer,
    )

    assert result.ok
    assert result.would_import == ["new_scan--11111111"]
    assert result.imported == []
    assert list((data_root / "projects").glob("*/scans/*")) == []
    assert not (data_root / ".pull-state.json").exists()


def test_pull_propagates_a_connection_failure(data_root) -> None:
    def offline_importer(**kwargs):
        raise ConnectionError("ssh to piscan failed: connection reset")

    with pytest.raises(PullError, match="connection reset"):
        pull_completed(
            data_root=data_root,
            host="piscan",
            remote_root="/mnt/piscan-data",
            lister=lambda: [remote_row("new_scan--11111111", "s1")],
            importer=offline_importer,
        )


def test_watch_backs_off_and_recovers(data_root) -> None:
    events: list[dict] = []
    sleeps: list[float] = []
    attempts = {"count": 0}

    def lister() -> list[dict]:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PullError("pi is away")
        return []

    cycles = watch_completed(
        interval=15,
        max_interval=45,
        max_cycles=3,
        on_event=events.append,
        sleeper=sleeps.append,
        data_root=data_root,
        host="piscan",
        remote_root="/mnt/piscan-data",
        lister=lister,
    )

    assert cycles == 3
    assert [event["status"] for event in events] == [
        "unreachable",
        "unreachable",
        "ok",
    ]
    assert [event["next_delay"] for event in events] == [30, 45, 15]
    assert sleeps == [30, 45]


def test_pull_cli_json(monkeypatch, capsys, tmp_path) -> None:
    result = pull.PullResult(imported=["new_scan--11111111"])
    monkeypatch.setattr(cli, "pull_completed", lambda **kwargs: result)

    code = cli.main(
        [
            "pull",
            "--data-root",
            str(tmp_path),
            "--host",
            "piscan",
            "--remote-root",
            "/mnt/piscan-data",
            "--json",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["imported"] == ["new_scan--11111111"]
    assert payload["status"] == "ok"


def test_watch_cli_interrupt_is_clean(monkeypatch, capsys) -> None:
    def interrupted(**kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "watch_completed", interrupted)

    code = cli.main(
        [
            "watch",
            "--data-root",
            "/tmp/unused",
            "--host",
            "piscan",
            "--remote-root",
            "/mnt/piscan-data",
        ]
    )

    assert code == 0
    assert "stopped" in capsys.readouterr().err


def test_watch_cli_rejects_a_bad_interval(capsys) -> None:
    code = cli.main(
        [
            "watch",
            "--data-root",
            "/tmp/unused",
            "--host",
            "piscan",
            "--remote-root",
            "/mnt/piscan-data",
            "--interval",
            "0",
        ]
    )

    assert code == 2
    assert "interval" in capsys.readouterr().err


def test_pull_runs_site_auto_build_after_import(tmp_path, data_root, session_dir, monkeypatch) -> None:
    built: list[str] = []

    def fake_auto_build(project_dir, *, contracts_root=None):
        built.append(project_dir.name)
        return {
            "status": "built",
            "project": project_dir.name,
            "session": "fake",
            "trees": 1,
            "ground_faces": 10,
        }

    monkeypatch.setattr("piscan.site_document.auto_build_site", fake_auto_build)
    result = pull_completed(
        data_root=data_root,
        host="piscan",
        remote_root="/mnt/piscan-data",
        lister=lambda: [remote_row(session_dir.name, None)],
        importer=lambda **kwargs: import_session(
            data_root=kwargs["data_root"], session=session_dir
        ),
    )
    assert result.ok
    assert len(built) == 1
    assert result.site_builds[0]["status"] == "built"
