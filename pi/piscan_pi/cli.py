"""``piscan-pi`` command line: record synthetic or replayed sessions on the Pi.

Only ``record`` and ``config`` live here. Listing completed sessions is handled
by the standalone ``pi/scripts/list-completed.py``, which needs nothing but the
standard library so it keeps working over SSH even if the venv is broken.

Flag precedence: explicit CLI flag > ``pi/config.toml`` > built-in default.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, config as config_module, contract
from .recorder import RecorderError, SessionExists, record_session
from .replay import ReplayError, record_replay, replay_frames, resolve_raw_path
from .verify import verify_session
from .simulator import synthetic_frames


def _add_common(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    # The subparser copy uses SUPPRESS so it cannot clobber a value already given
    # before the subcommand (argparse would otherwise reset it to the default).
    parser.add_argument(
        "--config",
        type=Path,
        default=argparse.SUPPRESS if suppress else None,
        help="explicit config.toml (default: pi/config.toml, or $PISCAN_CONFIG)",
    )


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-root", type=Path, help="defaults to paths.data_root in config")
    parser.add_argument("--name", required=True, help="human name, e.g. 'Avi Redwood - north face'")
    parser.add_argument("--site-id", help="reuse an existing site UUID to group scans")
    parser.add_argument("--session-id", help="override the generated session UUID")
    parser.add_argument(
        "--source",
        choices=("synthetic", "replay", "live"),
        help="defaults to recording.source in config; implied by --replay-from",
    )
    parser.add_argument("--replay-from", type=Path, help="session dir or raw/frames.bin to replay")
    parser.add_argument("--repeat", type=int, default=1, help="replay the source this many times")
    parser.add_argument("--max-frames", type=int, help="stop after this many frames")
    parser.add_argument("--frames", type=int, default=60, help="synthetic frames to generate")
    parser.add_argument("--points", type=int, default=300, help="synthetic points per frame")
    parser.add_argument("--rate", type=float, default=10.0, help="synthetic frame rate in Hz")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--link", action="append", default=[], metavar="SESSION_ID")
    parser.add_argument("--notes", help="initial notes.md body")
    parser.add_argument(
        "--scan-type",
        choices=("exterior", "interior"),
        help="what kind of site this is (drives Mac reconstruction)",
    )
    parser.add_argument("--json", action="store_true")


def _resolve_config(args: argparse.Namespace):
    try:
        return config_module.load(getattr(args, "config", None))
    except config_module.ConfigError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return None


def cmd_record(args: argparse.Namespace) -> int:
    loaded = _resolve_config(args)
    if loaded is None:
        return 2

    data_root = args.data_root or loaded.data_root
    if data_root is None:
        print(
            "ERROR no data root: pass --data-root or set paths.data_root in pi/config.toml",
            file=sys.stderr,
        )
        return 2

    if args.replay_from is not None and args.frames != 60:
        print("ERROR --frames applies to synthetic capture only; use --max-frames", file=sys.stderr)
        return 2

    source = args.source or ("replay" if args.replay_from is not None else loaded.source)
    if source == "live":
        # Recording generated points under `source: "live"` would be a lie.
        print(
            "ERROR `record` writes synthetic/replayed frames only; "
            "use `piscan-pi capture --source live` for the sensor",
            file=sys.stderr,
        )
        return 2
    if args.replay_from is not None and source != "replay":
        print(
            f"ERROR --replay-from requires --source replay (got {source!r})", file=sys.stderr
        )
        return 2

    try:
        if source == "replay":
            if args.replay_from is None:
                print("ERROR --source replay requires --replay-from", file=sys.stderr)
                return 2
            session = record_replay(
                data_root,
                args.replay_from,
                max_frames=args.max_frames,
                repeat=args.repeat,
                name=args.name,
                site_id=args.site_id,
                session_id=args.session_id,
                linked_session_ids=args.link,
                notes=args.notes,
                scan_type=args.scan_type,
            )
        else:
            if args.max_frames is not None or args.repeat != 1:
                print(
                    "ERROR --max-frames/--repeat apply to replay only; use --frames",
                    file=sys.stderr,
                )
                return 2
            if args.frames < 1:
                print("ERROR --frames must be >= 1", file=sys.stderr)
                return 2
            session = record_session(
                data_root,
                synthetic_frames(
                    frames=args.frames,
                    points_per_frame=args.points,
                    rate_hz=args.rate,
                    seed=args.seed,
                ),
                name=args.name,
                site_id=args.site_id,
                session_id=args.session_id,
                source=source,
                linked_session_ids=args.link,
                notes=args.notes,
                scan_type=args.scan_type,
            )
    except SessionExists as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    except (RecorderError, ReplayError, ValueError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    errors = contract.validate(
        "metadata",
        json.loads((session.path / "metadata.json").read_text(encoding="utf-8")),
    )

    payload = {
        "folder": session.folder,
        "relative_path": session.relative_path,
        "path": str(session.path),
        "session_id": session.session_id,
        "site_id": session.site_id,
        "source": source,
        "status": session.status,
        "frames": session.frame_count,
        "points": session.point_count,
        "imu": session.imu_count,
        "raw_bytes": session.raw_bytes,
        "raw_sha256": session.raw_sha256,
        "contract_errors": errors,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"RECORDED  {session.path}")
        print(
            f"  source={source} session={session.session_id} site={session.site_id} "
            f"frames={session.frame_count} points={session.point_count} "
            f"bytes={session.raw_bytes}"
        )
        if errors:
            for error in errors:
                print(f"  CONTRACT ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


def cmd_capture(args: argparse.Namespace) -> int:
    """Run a capture in the foreground (SSH use), stopping cleanly on ^C."""

    import signal
    import time

    from .capture import CaptureActive, CaptureError, CaptureManager, SensorUnavailable

    loaded = _resolve_config(args)
    if loaded is None:
        return 2

    data_root = args.data_root or loaded.data_root
    if data_root is None:
        print("ERROR no data root: pass --data-root or set paths.data_root", file=sys.stderr)
        return 2

    source = args.source or loaded.source
    options: dict = {}
    if source == "synthetic":
        options.update(frames=args.frames, points=args.points, rate_hz=args.rate, seed=args.seed)
    elif source == "replay":
        if args.replay_from is None:
            print("ERROR --source replay requires --replay-from", file=sys.stderr)
            return 2
        options.update(replay_from=args.replay_from, repeat=args.repeat, max_frames=args.max_frames)

    manager = CaptureManager(data_root)
    try:
        status = manager.start(
            name=args.name,
            source=source,
            site_id=args.site_id,
            session_id=args.session_id,
            linked_session_ids=args.link,
            notes=args.notes,
            scan_type=args.scan_type,
            realtime=not args.no_realtime,
            sensor=loaded.sensor,
            **options,
        )
    except (CaptureActive, CaptureError, SensorUnavailable, ValueError, OSError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    if not args.json:
        print(
            f"RECORDING  {status.folder}  source={source} "
            f"{status.source_details.get('sensor_udp') or ''}"
        )

    stop = {"requested": False}

    def on_signal(_number, _frame) -> None:
        stop["requested"] = True

    for name in ("SIGINT", "SIGTERM"):
        number = getattr(signal, name, None)
        if number is not None:
            signal.signal(number, on_signal)

    deadline = time.monotonic() + args.duration if args.duration else None
    last_report = 0.0
    try:
        while True:
            status = manager.status()
            if status.state != "recording":
                break
            if deadline is not None and time.monotonic() >= deadline:
                stop["requested"] = True
            if stop["requested"]:
                status = manager.stop()
                break
            now = time.monotonic()
            if not args.json and now - last_report >= 2.0:
                last_report = now
                print(
                    f"  {status.frames} frames  {status.points} points  "
                    f"{status.elapsed_s:.0f}s  {status.measured_hz or 0:.1f} Hz",
                    flush=True,
                )
            time.sleep(0.2)
    except KeyboardInterrupt:
        status = manager.stop()

    payload = status.as_dict()
    if args.json:
        print(json.dumps(payload, indent=2))
    elif status.promoted:
        print(f"SAVED  {status.promoted}  frames={status.frames} points={status.points}")
    else:
        print(f"NOT SAVED  state={status.state}  {status.error or ''}", file=sys.stderr)
    return 0 if status.state == "complete" else 1


def cmd_decode(args: argparse.Namespace) -> int:
    """Re-decode a session's raw packet log into a new session."""

    from .l2_source import LiveStats, decode_packet_session

    loaded = _resolve_config(args)
    if loaded is None:
        return 2

    data_root = args.data_root or loaded.data_root
    if data_root is None:
        print("ERROR no data root: pass --data-root or set paths.data_root", file=sys.stderr)
        return 2

    stats = LiveStats()
    try:
        session = decode_packet_session(
            data_root,
            args.session,
            name=args.name,
            range_limit=args.range_limit,
            stats=stats,
            site_id=args.site_id,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - a session with no decodable frames
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    payload = {
        "folder": session.folder,
        "relative_path": session.relative_path,
        "path": str(session.path),
        "session_id": session.session_id,
        "frames": session.frame_count,
        "points": session.point_count,
        "decode": stats.as_dict(),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"DECODED  {session.path}  frames={session.frame_count} "
            f"points={session.point_count}"
        )
        print(
            f"  packets={stats.packets} point_packets={stats.point_packets} "
            f"crc_errors={stats.crc_errors} malformed={stats.malformed}"
        )
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    loaded = _resolve_config(args)
    if loaded is None:
        return 2

    warnings = loaded.warnings()
    payload = {
        "path": str(loaded.path) if loaded.path else None,
        "data_root": str(loaded.data_root) if loaded.data_root else None,
        "source": loaded.source,
        "sensor": loaded.sensor,
        "preview": loaded.preview,
        "api": loaded.api,
        "warnings": warnings,
    }

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"config:    {payload['path'] or '(defaults, no config file)'}")
        print(f"data_root: {payload['data_root'] or '(unset)'}")
        print(f"source:    {payload['source']}")
        print(f"api:       {payload['api'].get('bind')}:{payload['api'].get('port')}")
        for warning in warnings:
            print(f"WARNING {warning}")
    return 1 if warnings else 0


def cmd_verify(args: argparse.Namespace) -> int:
    results = [verify_session(path) for path in args.session]
    payload = [result.as_dict() for result in results]

    if args.json:
        print(json.dumps(payload if len(payload) > 1 else payload[0], indent=2))
    else:
        for item, result in zip(payload, results):
            state = "OK  " if item["ok"] else "FAIL"
            print(
                f"{state}  {result.path.name}  session={item['session_id']} "
                f"files={item['files_checked']} bytes={item['bytes_checked']}"
            )
            for error in item["errors"]:
                print(f"  ERROR {error}")
            for warning in item["warnings"]:
                print(f"  WARN  {warning}")

    return 0 if all(item["ok"] for item in payload) else 1


def cmd_serve(args: argparse.Namespace) -> int:
    import signal

    from .api import make_server

    loaded = _resolve_config(args)
    if loaded is None:
        return 2

    data_root = args.data_root or loaded.data_root
    if data_root is None:
        print("ERROR no data root: pass --data-root or set paths.data_root", file=sys.stderr)
        return 2

    bind = args.bind or str(loaded.api.get("bind") or "127.0.0.1")
    port = args.port if args.port is not None else int(loaded.api.get("port") or 8787)

    try:
        server = make_server(
            data_root,
            bind=bind,
            port=port,
            source=args.source or loaded.source,
            sensor=loaded.sensor,
            scan_type=args.scan_type,
            allow_non_loopback=args.allow_non_loopback,
        )
    except (ValueError, OSError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    manager = server.capture_manager

    def on_signal(signal_number, _frame) -> None:
        # systemd sends SIGTERM. Keep whatever was captured rather than losing
        # it: the session is finalized as `interrupted` and stays on disk.
        print(f"signal {signal_number}: stopping", file=sys.stderr)
        status = manager.shutdown() if manager is not None else None
        if status is not None and status.promoted:
            print(f"kept {status.state} session {status.promoted}", file=sys.stderr)
        raise SystemExit(0)

    for name in ("SIGTERM", "SIGINT"):
        number = getattr(signal, name, None)
        if number is not None:
            signal.signal(number, on_signal)

    host, actual_port = server.server_address[0], server.server_address[1]
    print(f"piscan-pi {__version__} serving {data_root} on http://{host}:{actual_port}")
    if bind not in ("127.0.0.1", "::1", "localhost"):
        print(f"WARNING listening on {bind}; this exceeds the loopback-only default", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopping", file=sys.stderr)
    finally:
        if manager is not None:
            manager.shutdown()
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piscan-pi",
        description="piScan Pi-side capture tooling (synthetic/replay first, L2 later)",
    )
    parser.add_argument("--version", action="version", version=f"piscan-pi {__version__}")
    _add_common(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    record = subparsers.add_parser(
        "record", help="record a session into <data-root>/scans/"
    )
    _add_common(record, suppress=True)
    _add_record_options(record)
    record.set_defaults(func=cmd_record)

    show = subparsers.add_parser("config", help="show the resolved Pi configuration")
    _add_common(show, suppress=True)
    show.add_argument("--json", action="store_true")
    show.set_defaults(func=cmd_config)

    check = subparsers.add_parser("verify", help="verify finalized session directories")
    check.add_argument("session", nargs="+", type=Path)
    check.add_argument("--json", action="store_true")
    check.set_defaults(func=cmd_verify)

    capture = subparsers.add_parser(
        "capture",
        help="run a capture in the foreground (Ctrl-C = Stop & Save)",
    )
    _add_common(capture, suppress=True)
    capture.add_argument("--data-root", type=Path)
    capture.add_argument("--name", required=True)
    capture.add_argument("--source", choices=("synthetic", "replay", "live"))
    capture.add_argument("--site-id")
    capture.add_argument("--session-id")
    capture.add_argument("--link", action="append", default=[], metavar="SESSION_ID")
    capture.add_argument("--notes")
    capture.add_argument(
        "--scan-type",
        choices=("exterior", "interior"),
        help="what kind of site this is (drives Mac reconstruction)",
    )
    capture.add_argument("--frames", type=int, default=60, help="synthetic frame count")
    capture.add_argument("--points", type=int, default=300, help="synthetic points/frame")
    capture.add_argument("--rate", type=float, default=10.0, help="synthetic frame rate")
    capture.add_argument("--seed", type=int, default=7)
    capture.add_argument("--replay-from", type=Path)
    capture.add_argument("--repeat", type=int, default=1)
    capture.add_argument("--max-frames", type=int)
    capture.add_argument(
        "--duration", type=float, help="stop automatically after this many seconds"
    )
    capture.add_argument(
        "--no-realtime", action="store_true", help="do not pace to the frame timestamps"
    )
    capture.add_argument("--json", action="store_true")
    capture.set_defaults(func=cmd_capture)

    decode = subparsers.add_parser(
        "decode",
        help="re-decode raw/packets.bin from a session into a new session",
    )
    _add_common(decode, suppress=True)
    decode.add_argument("session", type=Path, help="session directory with raw/packets.bin")
    decode.add_argument("--data-root", type=Path)
    decode.add_argument("--name", help="name for the decoded session")
    decode.add_argument("--site-id")
    decode.add_argument(
        "--range-limit", type=float, default=100.0, help="drop points beyond this range (m)"
    )
    decode.add_argument("--json", action="store_true")
    decode.set_defaults(func=cmd_decode)

    serve = subparsers.add_parser("serve", help="run the loopback HTTP API")
    _add_common(serve, suppress=True)
    serve.add_argument("--data-root", type=Path)
    serve.add_argument("--bind", help="defaults to api.bind in config (127.0.0.1)")
    serve.add_argument("--port", type=int, help="defaults to api.port in config")
    serve.add_argument("--source", help="default source for new sessions")
    serve.add_argument(
        "--scan-type",
        choices=("exterior", "interior"),
        help="default site type for new projects",
    )
    serve.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="permit binding beyond 127.0.0.1 (explicit approval required)",
    )
    serve.set_defaults(func=cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
