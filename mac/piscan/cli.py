"""Command-line entry point for the piScan Mac toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .catalog import build_catalogs
from .importer import import_session
from .session import verify_session


def _print_verification(result, *, quiet: bool, as_json: bool) -> None:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "session_dir": str(result.session_dir),
                    "session_id": result.session_id,
                    "files_checked": result.files_checked,
                    "bytes_checked": result.bytes_checked,
                    "errors": result.errors,
                    "warnings": result.warnings,
                },
                indent=2,
            )
        )
        return

    if result.ok and quiet:
        return

    for warning in result.warnings:
        print(f"WARN  {warning}")
    for error in result.errors:
        print(f"ERROR {error}")

    if result.ok:
        identifier = result.session_id or "?"
        print(
            f"OK    {result.session_dir.name}  session={identifier}  "
            f"files={result.files_checked} bytes={result.bytes_checked}"
        )
    else:
        print(f"FAIL  {result.session_dir}  errors={len(result.errors)}")


def _cmd_verify(args: argparse.Namespace) -> int:
    result = verify_session(args.session_dir, contracts_root=args.contracts)
    _print_verification(result, quiet=args.quiet, as_json=args.json)
    return 0 if result.ok else 1


def _cmd_import(args: argparse.Namespace) -> int:
    try:
        result = import_session(
            data_root=args.data_root,
            session=args.session,
            host=args.host,
            remote_root=args.remote_root,
            scan=args.scan,
            rsync_bin=args.rsync_bin,
            ssh_bin=args.ssh_bin,
            contracts_root=args.contracts,
        )
    except (ValueError, OSError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                {
                    "status": result.status,
                    "destination": str(result.destination) if result.destination else None,
                    "quarantine": str(result.quarantine) if result.quarantine else None,
                    "session_id": result.session_id,
                    "errors": result.errors,
                },
                indent=2,
            )
        )
    else:
        if result.status == "imported":
            print(f"IMPORTED  {result.destination}")
        elif result.status == "already-imported":
            print(f"UNCHANGED {result.destination}  (already imported and verified)")
        else:
            print(f"QUARANTINED  {result.quarantine}")
            for error in result.errors:
                print(f"  ERROR {error}")

    return 0 if result.ok else 1


def _cmd_catalog(args: argparse.Namespace) -> int:
    try:
        results = build_catalogs(
            args.data_root, contracts_root=args.contracts, write=not args.check
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                [
                    {
                        "site_id": result.site_id,
                        "site_dir": str(result.site_dir),
                        "revision": result.revision,
                        "changed": result.changed,
                        "sessions": result.session_count,
                    }
                    for result in results
                ],
                indent=2,
            )
        )
        return 0

    if not results:
        print("No sites found (no imported scans).")
        return 0

    for result in results:
        state = "updated" if result.changed else "unchanged"
        print(
            f"{state:9s} {result.site_dir.name}  revision={result.revision}  "
            f"sessions={result.session_count}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piscan",
        description="piScan Mac toolkit: verify, import and catalog scan sessions.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify = subparsers.add_parser(
        "verify", help="verify a finalized session directory against the contract"
    )
    verify.add_argument("session_dir", type=Path)
    verify.add_argument("--contracts", type=Path, help="path to contracts/ (default: repo)")
    verify.add_argument("--json", action="store_true")
    verify.add_argument("--quiet", action="store_true")
    verify.set_defaults(func=_cmd_verify)

    importer = subparsers.add_parser(
        "import", help="import a verified session into the Mac data root"
    )
    importer.add_argument("--data-root", type=Path, required=True)
    source = importer.add_mutually_exclusive_group(required=True)
    source.add_argument("--session", type=Path, help="local session directory")
    source.add_argument("--host", help="SSH target, e.g. scanner@piscan")
    importer.add_argument("--remote-root", help="Pi data root, e.g. /mnt/piscan-data")
    importer.add_argument("--scan", help="remote scan folder name")
    importer.add_argument("--rsync-bin", default="rsync")
    importer.add_argument("--ssh-bin", default="ssh")
    importer.add_argument("--contracts", type=Path, help="path to contracts/ (default: repo)")
    importer.add_argument("--json", action="store_true")
    importer.set_defaults(func=_cmd_import)

    catalog = subparsers.add_parser(
        "catalog", help="derive site catalogs (site.json) from imported scans"
    )
    catalog.add_argument("--data-root", type=Path, required=True)
    catalog.add_argument("--contracts", type=Path, help="path to contracts/ (default: repo)")
    catalog.add_argument(
        "--check", action="store_true", help="report drift without writing"
    )
    catalog.add_argument("--json", action="store_true")
    catalog.set_defaults(func=_cmd_catalog)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
