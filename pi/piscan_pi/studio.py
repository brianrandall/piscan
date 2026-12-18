"""Pi-hosted piScan studio UI: the shared Mac web app over a project mirror.

The Pi only serves the already-processed project snapshot published by the Mac
and exposes kiosk controls for the attached touchscreen. Heavy processing stays
on the Mac; the mirror is opened read-only unless explicitly disabled.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

DEFAULT_PORT = 5199
DEFAULT_CAPTURE_URL = "http://127.0.0.1:8787/"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="piscan-studio",
        description="Serve the shared piScan studio UI natively on the Pi (loopback only)",
    )
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--kiosk", action="store_true", help="enable touchscreen kiosk controls")
    parser.add_argument("--read-only", action="store_true", help="refuse project mutations")
    parser.add_argument(
        "--kiosk-state-dir",
        type=Path,
        default=None,
        help="directory holding chromium.pid / close.request (default ~/.local/state/piscan-kiosk)",
    )
    parser.add_argument(
        "--capture-url",
        default=DEFAULT_CAPTURE_URL,
        help="local Pi capture UI shown by the kiosk Capture button",
    )
    parser.add_argument("--quiet", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.data_root.expanduser().resolve()
    if not root.is_dir():
        print(f"ERROR data root not found: {root}", file=sys.stderr)
        return 2
    try:
        from piscan.web import create_server
    except ImportError as exc:
        print(
            "ERROR cannot import piscan.web (is the Mac package installed in this venv?): "
            f"{exc}",
            file=sys.stderr,
        )
        return 2
    try:
        server = create_server(
            root,
            port=args.port,
            quiet=args.quiet,
            kiosk=args.kiosk,
            read_only=args.read_only,
            kiosk_state_dir=args.kiosk_state_dir,
            capture_url=args.capture_url if args.kiosk else None,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR cannot start studio server: {exc}", file=sys.stderr)
        return 1
    host, port = server.server_address[:2]
    print(
        f"piScan studio: http://{host}:{port}/  (data root: {root}, "
        f"kiosk={bool(args.kiosk)}, read_only={bool(args.read_only)})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
