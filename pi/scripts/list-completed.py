#!/usr/bin/env python3
"""List completed piScan sessions without shell-expanding untrusted names.

Intended to be called over SSH by the Mac (and by the future Pi API):

    ssh <host> 'python3 ~/piScan/pi/scripts/list-completed.py --data-root /mnt/piscan-data --json'

Output is derived from ``scans/*/metadata.json``; folder names are reported as
data, never interpreted by a shell. Read-only: never modifies the data root.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def load_metadata(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def collect(data_root: Path, *, complete_only: bool) -> list[dict]:
    scans = data_root / "scans"
    if not scans.is_dir():
        return []

    rows = []
    for entry in sorted(os.scandir(scans), key=lambda item: item.name):
        if not entry.is_dir(follow_symlinks=False):
            continue
        metadata = load_metadata(Path(entry.path) / "metadata.json")
        if metadata is None:
            continue

        status = metadata.get("status")
        marker = (Path(entry.path) / "COMPLETE").is_file()
        if complete_only and not (status == "complete" and marker):
            continue

        rows.append(
            {
                "folder": entry.name,
                "relative_path": f"scans/{entry.name}",
                "session_id": metadata.get("session_id"),
                "site_id": metadata.get("site_id"),
                "name": metadata.get("name"),
                "created_utc": metadata.get("created_utc"),
                "status": status,
                "complete_marker": marker,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument(
        "--complete", action="store_true", help="only finalized sessions (COMPLETE + status)"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    data_root = args.data_root.expanduser()
    if not data_root.is_dir():
        print(f"ERROR data root not found: {data_root}", file=sys.stderr)
        return 2

    rows = collect(data_root, complete_only=args.complete)

    if args.json or not sys.stdout.isatty():
        print(json.dumps({"data_root": str(data_root), "sessions": rows}, indent=2))
        return 0

    if not rows:
        print("No sessions found.")
        return 0

    for row in rows:
        print(
            f"{row['status'] or '?':12s} {row['folder']}  "
            f"{row['session_id'] or '?'}  {row['name'] or ''}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
