"""``piscan-pi`` command line: record synthetic/replay sessions on the Pi.

Only ``record`` lives here. Listing completed sessions is handled by the
standalone ``pi/scripts/list-completed.py``, which needs nothing but the
standard library so it keeps working over SSH even if the venv is broken.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__, contract
from .recorder import RecorderError, SessionExists, record_session
from .simulator import synthetic_frames


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--name", required=True, help="human name, e.g. 'Avi Redwood - north face'")
    parser.add_argument("--site-id", help="reuse an existing site UUID to group scans")
    parser.add_argument("--session-id", help="override the generated session UUID")
    parser.add_argument(
        "--source", default="synthetic", choices=("synthetic", "replay", "live")
    )
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--points", type=int, default=300, help="points per frame")
    parser.add_argument("--rate", type=float, default=10.0, help="frame rate in Hz")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--link", action="append", default=[], metavar="SESSION_ID")
    parser.add_argument("--notes", help="initial notes.md body")
    parser.add_argument("--json", action="store_true")


def cmd_record(args: argparse.Namespace) -> int:
    if args.frames < 1:
        print("ERROR --frames must be >= 1", file=sys.stderr)
        return 2

    frames = synthetic_frames(
        frames=args.frames,
        points_per_frame=args.points,
        rate_hz=args.rate,
        seed=args.seed,
    )

    try:
        session = record_session(
            args.data_root,
            frames,
            name=args.name,
            site_id=args.site_id,
            session_id=args.session_id,
            source=args.source,
            linked_session_ids=args.link,
            notes=args.notes,
        )
    except SessionExists as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    except RecorderError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    errors = contract.validate("metadata", json.loads(
        (session.path / "metadata.json").read_text(encoding="utf-8")
    ))

    payload = {
        "folder": session.folder,
        "relative_path": session.relative_path,
        "path": str(session.path),
        "session_id": session.session_id,
        "site_id": session.site_id,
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
            f"  session={session.session_id} site={session.site_id} "
            f"frames={session.frame_count} points={session.point_count} "
            f"bytes={session.raw_bytes}"
        )
        if errors:
            for error in errors:
                print(f"  CONTRACT ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piscan-pi",
        description="piScan Pi-side capture tooling (synthetic/replay first, L2 later)",
    )
    parser.add_argument("--version", action="version", version=f"piscan-pi {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    record = subparsers.add_parser(
        "record", help="record a synthetic session into <data-root>/scans/"
    )
    _add_record_options(record)
    record.set_defaults(func=cmd_record)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
