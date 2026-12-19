"""Command-line entry point for the piScan Mac toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .catalog import build_catalogs
from .importer import import_session
from .migrate import migrate_layout
from .site_document import SITE_FILE, SiteError, build_site_document, write_site
from .skp_export import DEFAULT_VOXEL, ExportError, export_session, export_site
from .pull import DEFAULT_REMOTE_SCRIPT, PullError, pull_completed, watch_completed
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


def _cmd_reconstruct(args: argparse.Namespace) -> int:
    from .mesh import trim_points
    from .reconstruct import fit_ground, fit_trunk, find_trunks
    from .skp_export import load_points

    root = args.data_root.expanduser().resolve()
    from . import layout

    session = Path(args.session).expanduser()
    if not session.is_dir():
        found = layout.find_session_by_folder(root, str(args.session)) or layout.find_session(
            root, str(args.session)
        )
        if found is None:
            print(f"ERROR no such session: {args.session}", file=sys.stderr)
            return 2
        session = found

    points = trim_points(load_points(session), quantile=args.trim)
    ground = fit_ground(points, grid=args.grid)

    if args.region:
        try:
            parts = [float(value) for value in args.region.split(",")]
        except ValueError:
            print("ERROR --region expects x,y[,radius]", file=sys.stderr)
            return 2
        if len(parts) < 2:
            print("ERROR --region expects x,y[,radius]", file=sys.stderr)
            return 2
        fits = []
        fit = fit_trunk(
            points,
            (parts[0], parts[1]),
            region_radius=parts[2] if len(parts) > 2 else 1.5,
            ground_z=ground.z_at(parts[0], parts[1]),
            platform_height=args.platform_height,
        )
        if fit is not None:
            fits.append(fit)
    elif args.auto:
        fits = find_trunks(
            points,
            ground,
            platform_height=args.platform_height,
            limit=args.limit,
        )
    else:
        print("ERROR choose --region x,y or --auto", file=sys.stderr)
        return 2

    payload = [fit.as_dict() for fit in fits if fit.fitted]
    if args.json:
        print(json.dumps({"ground": {"z": [round(ground.z_min, 2), round(ground.z_max, 2)],
                                     "interpolated": round(ground.interpolated, 3)},
                          "trunks": payload}, indent=2))
        return 0 if payload else 1

    if not payload:
        print("No trunk fitted. Point --region at the tree, or widen the radius.")
        return 1

    print(f"ground {ground.z_min:.1f}..{ground.z_max:.1f} m "
          f"({ground.interpolated * 100:.0f}% interpolated)")
    for fit in fits:
        if not fit.fitted:
            continue
        base = fit.radius_at_base or 0
        print(f"\ntrunk ({fit.centre[0]:.1f}, {fit.centre[1]:.1f})  base z {fit.ground_z:.2f} m")
        print(f"  diameter at base      {base * 200:.0f} cm")
        print(f"  measured up to        {fit.measured_top:.2f} m "
              f"({len(fit.measured)} slices)")
        for note in fit.notes:
            print(f"  note: {note}")
        if fit.platform_height is not None and fit.radius_at_platform is not None:
            kind = "measured" if fit.platform_measured else "inferred"
            print(f"  diameter at {fit.platform_height:.2f} m   "
                  f"{fit.radius_at_platform * 200:.0f} cm ({kind})")
    return 0


def _cmd_site(args: argparse.Namespace) -> int:
    from . import contracts, layout

    root = args.data_root.expanduser().resolve()

    if args.action == "show":
        directory = Path(args.directory).expanduser() if args.directory else None
        if directory is None:
            if not args.project:
                print("ERROR --project or --directory is required", file=sys.stderr)
                return 2
            matches = [
                project for project in layout.iter_project_dirs(root) if args.project in project.name
            ]
            if len(matches) != 1:
                print(f"ERROR project {args.project!r} not found or ambiguous", file=sys.stderr)
                return 2
            directory = matches[0]
        path = directory / SITE_FILE if directory.is_dir() else directory
        if not path.is_file():
            print(f"ERROR no {SITE_FILE} at {path}", file=sys.stderr)
            return 1
        document = json.loads(path.read_text(encoding="utf-8"))
        if args.json:
            print(json.dumps(document, indent=2))
            return 0
        trees = document.get("trees", [])
        ground = document.get("ground", {})
        print(f"{document.get('site_name')}  ({path})")
        print(f"  ground   {ground.get('method')} {ground.get('grid_m')} m, "
              f"{ground.get('faces')} faces, {ground.get('interpolated', 0) * 100:.0f}% interpolated")
        print(f"  canopy   {'yes' if document.get('canopy', {}).get('included') else 'no'}, "
              f"{document.get('canopy', {}).get('faces')} faces")
        print(f"  trees    {len(trees)}")
        for tree in trees:
            platform = tree.get("platform", {})
            measured = "measured" if platform.get("measured") else "inferred"
            radius = platform.get("radius_m")
            print(f"    {tree['id']}  ({tree['centre'][0]:7.1f},{tree['centre'][1]:6.1f})  "
                  f"d {tree.get('diameter_at_base_m', 0) * 100:3.0f} cm  "
                  f"measured→{tree['measured_top_z']:4.1f} m  "
                  f"platform d {'' if radius is None else f'{radius * 200:3.0f} cm'} ({measured})")
        print(f"  structures {len(document.get('structures', []))}")
        return 0

    if args.project:
        matches = [
            project for project in layout.iter_project_dirs(root) if args.project in project.name
        ]
        if len(matches) != 1:
            print(f"ERROR project {args.project!r} not found or ambiguous", file=sys.stderr)
            return 2
        from .site_document import select_site_session

        try:
            session = select_site_session(matches[0])
        except SiteError as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 1
        directory = matches[0]
    elif args.session:
        session = Path(args.session).expanduser()
        if not session.is_dir():
            found = layout.find_session_by_folder(root, str(args.session)) or layout.find_session(
                root, str(args.session)
            )
            if found is None:
                print(f"ERROR no such session: {args.session}", file=sys.stderr)
                return 2
            session = found
        directory = session.parent.parent
    else:
        print("ERROR use --project or --session", file=sys.stderr)
        return 2

    regions = []
    for value in args.trunk or []:
        parts = [float(item) for item in value.split(",")]
        if len(parts) != 2:
            print(f"ERROR --trunk expects x,y (got {value!r})", file=sys.stderr)
            return 2
        regions.append((parts[0], parts[1]))

    try:
        build = build_site_document(
            root,
            session,
            grid=args.grid,
            platform_height=args.platform_height,
            include_canopy=not args.no_canopy,
            include_planes=not args.no_planes,
            ground_method=args.ground,
            trunk_regions=regions or None,
            auto_trunks=not args.no_trunks,
            max_trunks=args.max_trunks,
            max_eccentricity=args.max_eccentricity,
            max_height=args.max_height,
            max_base_radius=args.max_base_radius,
            trim=args.trim,
        )
    except (SiteError, OSError, ValueError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1

    errors = contracts.validate("site_geometry", build.document)
    if errors:
        print("ERROR generated site.json is invalid: " + "; ".join(errors), file=sys.stderr)
        return 1

    from .site_document import write_site_outputs

    paths = write_site_outputs(build, directory, session_name=session.name)

    if args.json:
        print(json.dumps({"document": build.document, "paths": {k: str(v) for k, v in paths.items() if v}}, indent=2))
    else:
        print(f"SITE  {paths['site']}")
        if paths.get("glb"):
            print(f"  mesh {paths['glb']}")
        if paths.get("skp"):
            print(f"  skp  {paths['skp']}")
        if paths.get("skp_error"):
            print(f"  WARN skp export skipped: {paths['skp_error']}", file=sys.stderr)
        stats = build.document
        print(f"  ground {stats['ground']['faces']} faces ({stats['ground']['method']}), "
              f"canopy {stats['canopy']['faces']}, trees {len(stats['trees'])}, "
              f"structures {len(stats['structures'])}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from .skp_export import export_surface, is_registered, registered_export_sessions

    root = args.data_root.expanduser().resolve()
    sessions: list[Path] = []

    from . import layout

    if args.session is not None:
        given = Path(args.session).expanduser()
        if not given.is_dir():
            from . import layout as layout_module

            found = layout_module.find_session_by_folder(
                root, str(args.session)
            ) or layout_module.find_session(root, str(args.session))
            if found is None:
                print(f"ERROR no such session: {args.session}", file=sys.stderr)
                return 2
            given = found
        sessions = [given]
    elif args.project is not None:
        matches = [
            project
            for project in layout.iter_project_dirs(root)
            if args.project in project.name
        ]
        if not matches:
            print(f"ERROR no project matching {args.project!r}", file=sys.stderr)
            return 2
        if len(matches) > 1:
            print(
                "ERROR project name is ambiguous: "
                + ", ".join(project.name for project in matches),
                file=sys.stderr,
            )
            return 2
        maps = registered_export_sessions(matches[0])
        if args.mode == "surface" or (args.mode == "auto" and maps):
            sessions = maps
        else:
            sessions = [s for s in layout.iter_sessions(root) if s.parent.parent == matches[0]]
    else:
        print("ERROR choose --session or --project", file=sys.stderr)
        return 2

    if not sessions:
        print("ERROR nothing to export", file=sys.stderr)
        return 1

    if len(sessions) > 1 and args.name:
        print("ERROR --name requires a single session", file=sys.stderr)
        return 2

    results = []
    failures = 0
    def project_type(session) -> str | None:
        project = session.parent.parent
        document = project / "project.json"
        try:
            data = json.loads(document.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        value = data.get("scan_type")
        return value if isinstance(value, str) else None

    def session_type(session) -> str | None:
        try:
            data = json.loads(
                (session / "metadata.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return None
        value = data.get("scan_type")
        return value if isinstance(value, str) else None

    for session in sessions:
        wanted = args.mode
        if wanted == "auto" and is_registered(session):
            wanted = "surface"
        if wanted == "auto":
            wanted = "voxel" if (project_type(session) or session_type(session)) == "interior" else "site"
        try:
            if wanted == "surface":
                results.append(export_surface(session, out_dir=args.out, name=args.name, force=True))
                continue
            if wanted == "site":
                trunk_regions = []
                for value in args.trunk or []:
                    parts = [float(item) for item in value.split(",")]
                    if len(parts) != 2:
                        raise ValueError(f"--trunk expects x,y (got {value!r})")
                    trunk_regions.append((parts[0], parts[1]))
                if not trunk_regions:
                    # No extra step for the operator: find the serious trunks
                    # and report what was found.
                    try:
                        from .mesh import trim_points
                        from .reconstruct import find_trunks, fit_ground
                        from .skp_export import load_points

                        pts = trim_points(load_points(session), quantile=args.trim)
                        ground = fit_ground(pts, grid=args.grid)
                        found = find_trunks(
                            pts,
                            ground,
                            platform_height=args.platform_height,
                            limit=args.max_trunks,
                        )
                        trunk_regions = [(fit.centre[0], fit.centre[1]) for fit in found]
                        if not args.json:
                            print(
                                f"  {len(trunk_regions)} trunk(s) detected automatically",
                                file=sys.stderr,
                            )
                    except Exception as exc:  # noqa: BLE001 - export must not fail for this
                        print(f"  trunk detection skipped: {exc}", file=sys.stderr)

                result = export_site(
                    root,
                    session,
                    grid=args.grid,
                    canopy_min=args.canopy_min,
                    platform_height=args.platform_height,
                    trunk_regions=trunk_regions,
                    include_canopy=not args.no_canopy,
                    include_planes=not args.no_planes,
                    ground_method=args.ground,
                    scan_points=args.points,
                    name=args.name,
                    out_dir=args.out,
                    trim=args.trim,
                )
                results.append(result)
                continue
            results.append(
                export_session(
                    root,
                    session,
                    voxel=args.voxel,
                    name=args.name,
                    out_dir=args.out,
                    trim=args.trim,
                )
            )
        except (ExportError, OSError, ValueError) as exc:
            failures += 1
            print(f"SKIPPED {session.name}: {exc}", file=sys.stderr)

    def describe(result) -> dict:
        entry = {
            "path": str(result.path),
            "session": result.session,
            "bytes": result.bytes,
            "seconds": round(result.seconds, 2),
        }
        if hasattr(result, "faces"):  # voxel model
            entry.update(
                {
                    "mode": "voxel",
                    "faces": result.faces,
                    "cells": result.cells,
                    "points": result.points,
                    "voxel": result.voxel,
                }
            )
        else:  # site model
            entry.update({"mode": "site", **result.stats})
        return entry

    if args.json:
        print(json.dumps([describe(result) for result in results], indent=2))
    else:
        for result in results:
            entry = describe(result)
            if entry["mode"] in ("surface", "voxel"):
                print(
                    f"EXPORTED {result.path}  faces={entry['faces']:,} "
                    f"points={entry['points']:,} {result.bytes / 1e6:.1f} MB "
                    f"({result.seconds:.1f}s)"
                )
            else:
                print(
                    f"EXPORTED {result.path}  ground={entry['ground_faces']:,} "
                    f"canopy={entry['canopy_faces']:,} "
                    f"trunks={entry['trunks']} "
                    f"{result.bytes / 1e6:.1f} MB ({result.seconds:.1f}s)"
                )
        if not results:
            print("Nothing exported")

    return 0 if results and not failures else 1


def _cmd_migrate(args: argparse.Namespace) -> int:
    try:
        report = migrate_layout(
            args.data_root,
            dry_run=args.dry_run,
            contracts_root=args.contracts,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report.as_dict(), indent=2))
        return 0 if report.ok else 1

    for source, destination in report.renamed:
        print(f"PROJECT  {source} -> {destination}")
    for source, destination in report.moved:
        print(f"SCAN     {source} -> {destination}")
    for note in report.kept:
        print(f"KEPT     {note} (not empty; inspect by hand)")
    for error in report.errors:
        print(f"ERROR    {error}")

    if not (report.moved or report.renamed):
        print("NOTHING TO DO  already using projects/")
    elif args.dry_run:
        print(f"DRY RUN  would move {len(report.moved)} scan(s) into {len(report.projects)} project(s)")
    else:
        print(
            f"DONE     {len(report.moved)} scan(s) in {len(report.projects)} project(s), "
            f"{report.verified} verified after the move"
        )
    return 0 if report.ok else 1


def _cmd_lio(args: argparse.Namespace) -> int:
    from . import layout, lio

    if args.action == "build":
        try:
            lio.build_image(args.image)
        except lio.LioError as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 1
        print(f"built {args.image}")
        return 0

    if not args.data_root or not args.session:
        print("ERROR semantics: reconstruct needs --data-root and --session", file=sys.stderr)
        return 2
    root = args.data_root.expanduser().resolve()
    if not root.is_dir():
        print(f"ERROR data root is not a directory: {root}", file=sys.stderr)
        return 2
    session = Path(args.session).expanduser()
    if not session.is_dir():
        found = layout.find_session_by_folder(root, str(args.session)) or layout.find_session(
            root, str(args.session)
        )
        if found is None:
            print(f"ERROR no such session: {args.session}", file=sys.stderr)
            return 2
        session = found
    try:
        report = lio.run_reconstruction(
            root,
            session,
            image=args.image,
            play_rate=args.play_rate,
            scan_packets=args.scan_packets,
            range_limit=args.range_limit,
            drain_seconds=args.drain_seconds,
            timeout=args.timeout,
            build_site=not args.no_site,
            grid=args.grid,
            platform_height=args.platform_height,
            max_trunks=args.max_trunks,
            max_eccentricity=args.max_eccentricity,
            max_height=args.max_height,
            max_base_radius=args.max_base_radius,
            trim=args.trim,
            include_canopy=not args.no_canopy,
            include_planes=not args.no_planes,
            ground_method=args.ground,
            export_skp=args.skp,
            contracts_root=args.contracts,
        )
    except lio.LioError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    q = report.get("quality", {})
    print(f"LIO {report.get('status')}  session={session.name}  poses={q.get('odom_poses')}  "
          f"scans={q.get('input_scans')}  tracked={q.get('tracked_scan_ratio')}")
    print(f"  map   {report.get('outputs', {}).get('work_dir')}/map.pcd  "
          f"points={q.get('map_points')}  bounds={q.get('map_bounds_m')}")
    print(f"  traj  {report.get('outputs', {}).get('work_dir')}/trajectory.json  (full quaternion wxyz)")
    if report.get("derived_session"):
        print(f"  map session {report['derived_session']['folder']}")
    merged = report.get("merged_session")
    if isinstance(merged, dict) and merged.get("status") in ("merged", "partial"):
        print(
            f"  merged {merged.get('placed_count')}/{merged.get('source_count')} scans "
            f"-> {merged.get('session')} ({merged.get('point_count')} points)"
        )
    elif isinstance(merged, dict) and merged.get("status") == "failed":
        print(f"  WARN merge failed: {merged.get('error')}")
    if report.get("site"):
        site = report["site"]
        print(f"  site  {site['json']}  trees={site['trees']}  ground={site['ground_faces']}  canopy={site['canopy_faces']}")
    if report.get("site_error"):
        print(f"  WARN site build failed: {report['site_error']}")
    if report.get("skp"):
        print(f"  skp   {report['skp']['path']}")
    if report.get("skp_error"):
        print(f"  WARN skp export failed: {report['skp_error']}")
    for message in q.get("warnings", []):
        print(f"  WARN {message}")
    for message in q.get("missing_data", []):
        print(f"  MISSING {message}")
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    from . import layout
    from .merge import auto_merge_project

    root = args.data_root.expanduser().resolve()
    matches = [
        project for project in layout.iter_project_dirs(root) if args.project in project.name
    ]
    if len(matches) != 1:
        print(f"ERROR project {args.project!r} not found or ambiguous", file=sys.stderr)
        return 2
    try:
        outcome = auto_merge_project(matches[0], contracts_root=args.contracts, force=args.force)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR merge failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(outcome, indent=2))
        return 0
    if outcome.get("status") == "merged":
        print(
            f"merged {outcome.get('placed_count')}/{outcome.get('source_count')} scans "
            f"-> {outcome.get('session')} ({outcome.get('point_count')} points)"
        )
        if outcome.get("unplaced"):
            print(f"  not placed: {', '.join(outcome['unplaced'])}")
        return 0
    if outcome.get("status") == "skipped":
        print(f"skipped: {outcome.get('reason')}" + (f" ({outcome.get('error')})" if outcome.get("error") else ""))
        return 0
    print(f"ERROR merge {outcome.get('status')}: {outcome.get('error')}")
    return 1


def _cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve_web

    root = args.data_root.expanduser().resolve()
    if not root.is_dir():
        print(f"ERROR data root is not a directory: {root}", file=sys.stderr)
        return 2
    try:
        return serve_web(root, port=args.port)
    except OSError as exc:
        print(f"ERROR cannot start server on 127.0.0.1:{args.port}: {exc}", file=sys.stderr)
        return 1


def _cmd_catalog(args: argparse.Namespace) -> int:
    if getattr(args, "set_type", None):
        from .catalog import set_project_type

        raw = args.set_type
        if "=" not in raw:
            print("ERROR --set-type expects PROJECT=TYPE", file=sys.stderr)
            return 2
        project, scan_type = (part.strip() for part in raw.split("=", 1))
        try:
            result = set_project_type(
                args.data_root, project, scan_type, contracts_root=args.contracts
            )
        except (ValueError, OSError, RuntimeError) as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(
                json.dumps(
                    {
                        "site_id": result.site_id,
                        "project_dir": str(result.project_dir),
                        "revision": result.revision,
                        "changed": result.changed,
                        "scan_type": scan_type,
                    },
                    indent=2,
                )
            )
        else:
            state = "updated" if result.changed else "unchanged"
            print(
                f"{state:9s} {result.project_dir.name}  scan_type={scan_type}  "
                f"revision={result.revision}"
            )
        return 0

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
                        "project_dir": str(result.project_dir),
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
            f"{state:9s} {result.project_dir.name}  revision={result.revision}  "
            f"sessions={result.session_count}"
        )
    return 0


def _pull_payload(result) -> dict:
    return {
        "status": "ok" if result.ok else "failed",
        "dry_run": result.dry_run,
        "imported": result.imported,
        "present": result.present,
        "would_import": result.would_import,
        "skipped_quarantined": [
            {"folder": folder, "reason": reason}
            for folder, reason in result.skipped_quarantined
        ],
        "quarantined": [
            {"folder": folder, "errors": errors}
            for folder, errors in result.quarantined
        ],
        "errors": result.errors,
        "catalog": [
            {
                "site_id": catalog.site_id,
                "project_dir": str(catalog.project_dir),
                "revision": catalog.revision,
                "changed": catalog.changed,
                "sessions": catalog.session_count,
            }
            for catalog in result.catalog
        ],
        "catalog_error": result.catalog_error,
        "site_builds": result.site_builds,
        "skp_exports": result.skp_exports,
    }


def _cmd_pull(args: argparse.Namespace) -> int:
    try:
        result = pull_completed(
            data_root=args.data_root,
            host=args.host,
            remote_root=args.remote_root,
            rsync_bin=args.rsync_bin,
            ssh_bin=args.ssh_bin,
            remote_script=args.remote_script,
            contracts_root=args.contracts,
            dry_run=args.dry_run,
            retry_quarantined=args.retry_quarantined,
            catalog=not args.no_catalog,
        )
    except PullError as exc:
        print(f"ERROR {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(_pull_payload(result), indent=2))
        return 0 if result.ok else 1

    for folder in result.imported:
        print(f"IMPORTED  {folder}")
    for folder in result.would_import:
        print(f"WOULD IMPORT  {folder}")
    for folder, reason in result.skipped_quarantined:
        print(f"SKIPPED   {folder}  (previously quarantined: {reason})")
    for folder, errors in result.quarantined:
        print(f"QUARANTINED  {folder}")
        for error in errors:
            print(f"  ERROR {error}")
    for error in result.errors:
        print(f"ERROR {error}")
    for catalog in result.catalog:
        if catalog.changed:
            print(
                f"CATALOG   {catalog.project_dir.name}  revision={catalog.revision}  "
                f"sessions={catalog.session_count}"
            )
    if result.catalog_error:
        print(f"ERROR catalog: {result.catalog_error}")
    for built in result.site_builds:
        if built.get("status") == "built" and built.get("refit_from_merged"):
            print(
                f"SITE REFIT  {built['project']}  session={built.get('session')}  "
                f"trees={built.get('trees')}  ground_faces={built.get('ground_faces')}"
            )
        elif built.get("status") == "built" and built.get("map_only"):
            print(
                f"MAP REGISTERED  {built['project']}  source={built.get('source_session')}  "
                f"map_session={built.get('session')}"
            )
        elif built.get("status") == "built":
            print(
                f"SITE GENERATED  {built['project']}  session={built['session']}  "
                f"trees={built.get('trees')}  ground_faces={built.get('ground_faces')}"
            )
        else:
            print(
                f"WARN auto-processing failed for {built.get('project')}: "
                f"{built.get('error')}"
            )
    for batch in result.skp_exports:
        for item in batch.get("exported", []):
            print(
                f"SKP EXPORTED  {batch.get('project')}  {item.get('file')}  "
                f"mode={item.get('mode')}  bytes={item.get('bytes')}"
            )
        for item in batch.get("failed", []):
            print(
                f"WARN SKP export failed for {batch.get('project')} "
                f"{item.get('session')}: {item.get('error')}"
            )

    if result.present:
        print(f"UNCHANGED {len(result.present)} session(s) already on the Mac")
    if not (result.imported or result.would_import or result.quarantined or result.errors):
        print("UP TO DATE  no new completed sessions on the Pi")

    return 0 if result.ok else 1


def _watch_reporter(*, as_json: bool):
    def report(event: dict) -> None:
        if as_json:
            print(json.dumps(event), flush=True)
            return

        clock = str(event.get("at", ""))[11:19] or "--:--:--"
        if event["status"] == "unreachable":
            print(
                f"{clock}  unreachable  {event['error']}  "
                f"(retry in {event['next_delay']:.0f}s)",
                flush=True,
            )
            return

        details = [f"{event['present'] + len(event['imported'])} on the Mac"]
        if event["imported"]:
            details.insert(0, f"imported {len(event['imported'])}")
            details.extend(event["imported"])
        if event["would_import"]:
            details.append(f"would import {', '.join(event['would_import'])}")
        if event["skipped_quarantined"]:
            details.append(f"skipped {len(event['skipped_quarantined'])} quarantined")
        if event["quarantined"]:
            details.append(f"quarantined {', '.join(event['quarantined'])}")
        if event["errors"]:
            details.append(f"errors: {'; '.join(event['errors'])}")
        if event["catalog_error"]:
            details.append(f"catalog error: {event['catalog_error']}")
        for built in event.get("site_builds", []):
            merged = built.get("merged") if isinstance(built.get("merged"), dict) else {}
            if built.get("status") == "built" and built.get("refit_from_merged"):
                details.append(
                    f"site refit from merged {built.get('project')} "
                    f"({built.get('session')})"
                )
            elif (
                built.get("status") == "built"
                and built.get("map_only")
                and merged.get("status") in ("merged", "partial")
            ):
                details.append(
                    f"maps merged {built.get('project')} "
                    f"({merged.get('placed_count')}/{built.get('source_count') or merged.get('placed_count')} scans)"
                )
            elif built.get("status") == "built" and built.get("map_only"):
                details.append(f"map registered {built.get('project')}")
            elif built.get("status") == "built":
                details.append(f"site built {built.get('project')}")
            else:
                details.append(f"auto-processing failed {built.get('project')}")
            if built.get("failed_maps"):
                details.append(f"{len(built['failed_maps'])} scan(s) failed registration")
            if merged.get("status") == "failed" or built.get("merge_warning"):
                details.append(f"merge failed {built.get('project')}")
        for batch in event.get("skp_exports", []):
            for item in batch.get("exported", []):
                details.append(
                    f"skp exported {batch.get('project')}/{item.get('file')}"
                )
            for item in batch.get("failed", []):
                details.append(
                    f"skp failed {batch.get('project')}/{item.get('session')}: {item.get('error')}"
                )
        if not event["imported"] and not event["would_import"]:
            details.append("nothing new")
        print(f"{clock}  ok           {'  '.join(details)}", flush=True)

    return report


def _cmd_watch(args: argparse.Namespace) -> int:
    if args.interval <= 0:
        print("ERROR --interval must be greater than zero", file=sys.stderr)
        return 2
    if args.max_interval < args.interval:
        print("ERROR --max-interval must be at least --interval", file=sys.stderr)
        return 2

    try:
        watch_completed(
            interval=args.interval,
            max_interval=args.max_interval,
            on_event=_watch_reporter(as_json=args.json),
            data_root=args.data_root,
            host=args.host,
            remote_root=args.remote_root,
            rsync_bin=args.rsync_bin,
            ssh_bin=args.ssh_bin,
            remote_script=args.remote_script,
            contracts_root=args.contracts,
            dry_run=args.dry_run,
            retry_quarantined=args.retry_quarantined,
            catalog=not args.no_catalog,
        )
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 0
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

    site = subparsers.add_parser(
        "site",
        help="build or show site.json — the structured site geometry",
    )
    site.add_argument("action", choices=("build", "show"))
    site.add_argument("--data-root", type=Path, required=True)
    site.add_argument("--project", help="project folder name (or part of one)")
    site.add_argument("--session", help="session folder or id (build) / site.json path (show)")
    site.add_argument("--directory", help="directory holding site.json (show)")
    site.add_argument("--grid", type=float, default=1.0, help="sample grid in metres")
    site.add_argument("--platform-height", type=float, default=None,
                      help="height above ground where the platform attaches")
    site.add_argument("--ground", choices=("csf", "lowest"), default="csf")
    site.add_argument("--no-canopy", action="store_true")
    site.add_argument("--no-planes", action="store_true")
    site.add_argument("--no-trunks", action="store_true", help="skip trunk detection")
    site.add_argument("--trunk", action="append", default=[], metavar="X,Y")
    site.add_argument("--max-trunks", type=int, default=60)
    site.add_argument(
        "--max-eccentricity",
        type=float,
        default=2.0,
        help="reject trunk candidates with a section eccentricity above this (default 2.0)",
    )
    site.add_argument(
        "--max-height",
        type=float,
        default=30.0,
        help="maximum height above ground to fit a trunk (default 30 m)",
    )
    site.add_argument(
        "--max-base-radius",
        type=float,
        default=2.0,
        help="largest base radius accepted by auto trunk detection (default 2.0 m)",
    )
    site.add_argument("--trim", type=float, default=0.999)
    site.add_argument("--json", action="store_true")
    site.set_defaults(func=_cmd_site)

    migrate = subparsers.add_parser(
        "migrate",
        help="move a flat scans/ + sites/ data root into projects/",
    )
    migrate.add_argument("--data-root", type=Path, required=True)
    migrate.add_argument("--contracts", type=Path, help="path to contracts/ (default: repo)")
    migrate.add_argument("--dry-run", action="store_true", help="report the plan only")
    migrate.add_argument("--json", action="store_true")
    migrate.set_defaults(func=_cmd_migrate)

    export = subparsers.add_parser(
        "export",
        help="write registered scan surfaces or fitted/voxel models via openSkp",
    )
    export.add_argument("--data-root", type=Path, required=True)
    target = export.add_mutually_exclusive_group(required=True)
    target.add_argument("--session", help="session folder name or id")
    target.add_argument("--project", help="project folder name (or part of one)")
    export.add_argument(
        "--mode",
        choices=("auto", "surface", "site", "voxel"),
        default="auto",
        help="auto uses surfaces for registered maps, otherwise site or voxel",
    )
    export.add_argument(
        "--grid",
        type=float,
        default=1.0,
        help="sample grid in metres for site mode (default 1.0; 0.5 for detail)",
    )
    export.add_argument("--canopy-min", type=float, default=1.0,
                        help="height above ground that counts as canopy (default 1.0)")
    export.add_argument("--platform-height", type=float, default=None,
                        help="height above ground where a platform attaches")
    export.add_argument("--no-canopy", action="store_true",
                        help="omit the canopy surface (ground and trunks only)")
    export.add_argument("--no-planes", action="store_true",
                        help="omit fitted structures (walls, decks, roofs)")
    export.add_argument("--ground", choices=("csf", "lowest"), default="csf",
                        help="terrain extraction: CSF cloth simulation (default) or lowest-per-cell")
    export.add_argument("--trunk", action="append", default=[], metavar="X,Y",
                        help="reconstruct a trunk at this plan position (repeatable)")
    export.add_argument("--max-trunks", type=int, default=60,
                        help="cap on automatically detected trunks (default 40)")
    export.add_argument("--points", type=int, default=20000,
                        help="scan points kept on a hidden layer (0 disables)")
    export.add_argument(
        "--voxel",
        type=float,
        default=DEFAULT_VOXEL,
        help=f"voxel size in metres for voxel mode (default {DEFAULT_VOXEL})",
    )
    export.add_argument(
        "--trim",
        type=float,
        default=0.999,
        help="drop points beyond this radial quantile (default 0.999)",
    )
    export.add_argument("--name", help="override the export name")
    export.add_argument("--out", type=Path, help="output directory (default: project exports/)")
    export.add_argument("--json", action="store_true")
    export.set_defaults(func=_cmd_export)

    reconstruct = subparsers.add_parser(
        "reconstruct",
        help="fit CAD geometry (trunks, ground) to a scan and report the evidence",
    )
    reconstruct.add_argument("--data-root", type=Path, required=True)
    reconstruct.add_argument("--session", required=True, help="session folder or id")
    target = reconstruct.add_mutually_exclusive_group(required=False)
    target.add_argument("--region", help="x,y[,radius] around one tree")
    target.add_argument("--auto", action="store_true", help="find candidates automatically")
    reconstruct.add_argument("--grid", type=float, default=0.5)
    reconstruct.add_argument("--platform-height", type=float, default=None,
                             help="height above ground where the platform attaches")
    reconstruct.add_argument("--trim", type=float, default=0.999)
    reconstruct.add_argument("--limit", type=int, default=20)
    reconstruct.add_argument("--json", action="store_true")
    reconstruct.set_defaults(func=_cmd_reconstruct)

    lio = subparsers.add_parser(
        "lio",
        help="native L2 packet log -> offline Point-LIO map/trajectory + site model",
    )
    lio.add_argument("action", choices=("build", "reconstruct"))
    lio.add_argument("--data-root", type=Path)
    lio.add_argument("--session", help="session folder name/id or path containing raw/packets.bin")
    lio.add_argument("--image", default="piscan-lio:noetic")
    lio.add_argument("--play-rate", type=float, default=0.5)
    lio.add_argument("--scan-packets", type=int, default=18)
    lio.add_argument("--range-limit", type=float, default=100.0)
    lio.add_argument("--drain-seconds", type=float, default=5.0)
    lio.add_argument("--timeout", type=float)
    lio.add_argument("--grid", type=float, default=1.0)
    lio.add_argument("--platform-height", type=float)
    lio.add_argument("--max-trunks", type=int, default=60)
    lio.add_argument("--max-eccentricity", type=float, default=2.0)
    lio.add_argument("--max-height", type=float, default=30.0)
    lio.add_argument("--max-base-radius", type=float, default=2.0)
    lio.add_argument("--trim", type=float, default=0.999)
    lio.add_argument("--no-canopy", action="store_true")
    lio.add_argument("--no-planes", action="store_true")
    lio.add_argument("--ground", choices=("csf", "lowest"), default="csf")
    lio.add_argument("--no-site", action="store_true")
    lio.add_argument("--skp", action="store_true")
    lio.add_argument("--contracts", type=Path)
    lio.add_argument("--json", action="store_true")
    lio.set_defaults(func=_cmd_lio)

    merge = subparsers.add_parser(
        "merge",
        help="merge multiple Point-LIO registered maps in one project into a derived session",
    )
    merge.add_argument("--data-root", type=Path, required=True)
    merge.add_argument("--project", required=True, help="project folder or unique part of its name")
    merge.add_argument("--force", action="store_true", help="recompute even when up to date")
    merge.add_argument("--contracts", type=Path)
    merge.add_argument("--json", action="store_true")
    merge.set_defaults(func=_cmd_merge)

    serve = subparsers.add_parser(
        "serve",
        help="run the local Mac web app (read-only project browser, localhost only)",
    )
    serve.add_argument("--data-root", type=Path, required=True)
    serve.add_argument(
        "--port",
        type=int,
        default=5199,
        help="localhost port (default: 5199)",
    )
    serve.set_defaults(func=_cmd_serve)

    catalog = subparsers.add_parser(
        "catalog", help="derive project catalogs (project.json) from imported scans"
    )
    catalog.add_argument("--data-root", type=Path, required=True)
    catalog.add_argument("--contracts", type=Path, help="path to contracts/ (default: repo)")
    catalog.add_argument(
        "--check", action="store_true", help="report drift without writing"
    )
    catalog.add_argument(
        "--set-type",
        metavar="PROJECT=TYPE",
        help="set an existing project's site type (exterior|interior) instead of rebuilding",
    )
    catalog.add_argument("--json", action="store_true")
    catalog.set_defaults(func=_cmd_catalog)

    def add_pull_arguments(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--data-root", type=Path, required=True)
        sub.add_argument("--host", required=True, help="SSH target, e.g. piscan")
        sub.add_argument(
            "--remote-root", required=True, help="Pi data root, e.g. /mnt/piscan-data"
        )
        sub.add_argument(
            "--remote-script",
            default=DEFAULT_REMOTE_SCRIPT,
            help=f"remote lister (default: {DEFAULT_REMOTE_SCRIPT})",
        )
        sub.add_argument("--rsync-bin", default="rsync")
        sub.add_argument("--ssh-bin", default="ssh")
        sub.add_argument(
            "--contracts", type=Path, help="path to contracts/ (default: repo)"
        )
        sub.add_argument(
            "--dry-run", action="store_true", help="report new sessions without importing"
        )
        sub.add_argument(
            "--retry-quarantined",
            action="store_true",
            help="retry sessions recorded as quarantined by an earlier pull",
        )
        sub.add_argument(
            "--no-catalog", action="store_true", help="do not rebuild site catalogs"
        )

    pull = subparsers.add_parser(
        "pull",
        help="import every completed Pi session the Mac does not have yet",
    )
    add_pull_arguments(pull)
    pull.add_argument("--json", action="store_true")
    pull.set_defaults(func=_cmd_pull)

    watch = subparsers.add_parser(
        "watch",
        help="poll the Pi and import new completed sessions as they appear",
    )
    add_pull_arguments(watch)
    watch.add_argument(
        "--interval",
        type=float,
        default=15.0,
        help="seconds between polls while the Pi is reachable (default: 15)",
    )
    watch.add_argument(
        "--max-interval",
        type=float,
        default=120.0,
        help="backoff ceiling in seconds when the Pi is unreachable (default: 120)",
    )
    watch.add_argument("--json", action="store_true", help="one JSON object per poll")
    watch.set_defaults(func=_cmd_watch)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
