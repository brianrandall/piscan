"""Assemble ``site.json``: the one structured description of a scanned site.

Downstream tools — openSkp, the viewer, PyMuz — should never have to
understand our session format or refit anything. They read this file:

* **ground** — the measured terrain surface, its resolution, and how much of it
  was interpolated;
* **trees** — one entry per reconstructed stem, carrying the per-slice radial
  profile, so a tool with no knowledge of us can loft the same solid, plus the
  height at which measurement stopped;
* **structures** — fitted planes for decks, walls and roofs.

Everything that was inferred says so (``platform.measured``, ``ground.interpolated``).
A ``site.glb`` sits beside it with the same geometry, one named mesh per layer.
"""

from __future__ import annotations

import datetime as _datetime
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import __version__, layout
from .mesh import trim_points
from .reconstruct import (
    GroundSurface,
    TrunkFit,
    filter_structure_planes,
    fit_ground,
    fit_planes,
    fit_trunk,
    find_trunks,
    trunk_solid,
)
from .site import build_site

SITE_FILE = "site.json"
MESH_FILE = "site.glb"


class SiteError(RuntimeError):
    pass


@dataclass
class SiteBuild:
    document: dict
    ground_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    canopy_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    trunk_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    structure_faces: list[list[tuple[float, float, float]]] = field(default_factory=list)
    paths: dict = field(default_factory=dict)


def _utc_now() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _metadata(session: Path) -> dict:
    try:
        document = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _project_of(session: Path) -> Path | None:
    candidate = session.parent.parent
    return candidate if (candidate / layout.PROJECT_FILE).is_file() else None


def project_sessions(project_dir: str | os.PathLike[str]) -> list[Path]:
    """Completed/linked session folders inside a project, sorted by name."""

    project = Path(project_dir)
    scans_dir = project / layout.SCANS_SUBDIR
    if not scans_dir.is_dir():
        return []
    return sorted(
        (
            entry
            for entry in scans_dir.iterdir()
            if entry.is_dir()
            and not entry.name.startswith(".")
            and (entry / "metadata.json").is_file()
        ),
        key=lambda item: item.name,
    )


MERGED_MAP_SOURCE = "merged-registered"


def merged_site_session(project_dir: str | os.PathLike[str]) -> Path | None:
    """Return the project's generated merged registered map, when one exists."""

    project = Path(project_dir)
    candidates = []
    for session in project_sessions(project):
        metadata = _metadata(session)
        frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
        if (
            frames.get("map_source") == MERGED_MAP_SOURCE
            and metadata.get("status") in (None, "complete")
            and (session / "raw" / "frames.bin").is_file()
        ):
            candidates.append((str(metadata.get("created_utc") or ""), session.name, session))
    if not candidates:
        return None
    return max(candidates)[2]


def select_site_session(
    project_dir: str | os.PathLike[str],
    *,
    requested: str | None = None,
) -> Path:
    """Pick the session a project site fit should use, deterministically.

    Order: an explicitly requested folder, the generated multi-scan merged
    registered map (when present), the session already recorded in
    ``site.json`` (so single-scan refits keep the same source), the project's
    anchor session, then the largest raw payload.
    """

    project = Path(project_dir)
    sessions = project_sessions(project)
    if not sessions:
        raise SiteError("project has no sessions to fit")

    if requested is not None:
        needle = str(requested).strip()
        for session in sessions:
            if session.name == needle:
                return session
        for session in sessions:
            metadata = _metadata(session)
            if metadata.get("session_id") == needle:
                return session
        raise SiteError(f"session not found in project: {requested}")

    merged = merged_site_session(project)
    if merged is not None:
        return merged

    existing = _read_json(project / SITE_FILE)
    if isinstance(existing, dict):
        rows = existing.get("sessions")
        if isinstance(rows, list):
            for item in rows:
                if not isinstance(item, dict):
                    continue
                folder = item.get("folder")
                if isinstance(folder, str):
                    for session in sessions:
                        if session.name == folder:
                            return session

    project_doc = _read_json(project / layout.PROJECT_FILE) or {}
    anchor = project_doc.get("anchor_session_id")
    if isinstance(anchor, str) and anchor:
        for session in sessions:
            if _metadata(session).get("session_id") == anchor and (
                (session / "raw" / "frames.bin").is_file()
            ):
                return session

    def raw_bytes(directory: Path) -> int:
        for relative in ("raw/frames.bin", "raw/packets.bin"):
            candidate = directory / relative
            if candidate.is_file():
                return candidate.stat().st_size
        return 0

    return max(sessions, key=lambda session: (raw_bytes(session), session.name))


def _number_or(value, default, *, minimum=None, maximum=None, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if integer:
        if int(value) != value:
            return default
        value = int(value)
    else:
        value = float(value)
    if minimum is not None and value < minimum:
        return default
    if maximum is not None and value > maximum:
        return default
    return value


def _site_fitting_params(document: dict | None) -> dict:
    """Read build_site_document kwargs from an existing site.json, safely."""

    doc = document if isinstance(document, dict) else {}
    fitting = doc.get("fitting") if isinstance(doc.get("fitting"), dict) else {}
    ground = doc.get("ground") if isinstance(doc.get("ground"), dict) else {}
    ground_method = fitting.get("ground_method")
    platform = fitting.get("platform_height_m")
    include_canopy = fitting.get("include_canopy")
    include_planes = fitting.get("include_planes")
    return {
        "grid": _number_or(ground.get("grid_m"), 1.0, minimum=1e-6, maximum=20.0),
        "canopy_min": _number_or(
            fitting.get("canopy_min_m"), 1.0, minimum=1e-6, maximum=50.0
        ),
        "platform_height": (
            None
            if platform is None
            else _number_or(platform, None, minimum=0.0, maximum=200.0)
        ),
        "include_canopy": include_canopy if isinstance(include_canopy, bool) else True,
        "include_planes": include_planes if isinstance(include_planes, bool) else True,
        "ground_method": ground_method if ground_method in ("csf", "lowest") else "csf",
        "auto_trunks": True,
        "max_trunks": _number_or(
            fitting.get("max_trunks"), 60, minimum=1, maximum=500, integer=True
        ),
        "max_eccentricity": _number_or(
            fitting.get("max_eccentricity"), 2.0, minimum=1e-6, maximum=50.0
        ),
        "max_height": _number_or(
            fitting.get("max_height_m"), 30.0, minimum=1e-6, maximum=200.0
        ),
        "max_base_radius": _number_or(
            fitting.get("max_base_radius_m"), 2.0, minimum=1e-6, maximum=50.0
        ),
        "trim": _number_or(fitting.get("trim"), 0.999, minimum=1e-6, maximum=1.0),
    }


def _site_refit_from_merged(
    project: Path,
    *,
    contracts_root: str | os.PathLike[str] | None,
    build_kwargs: dict,
) -> dict | None:
    """Auto-refit an exterior site from the merged map, preserving fitting."""

    merged = merged_site_session(project)
    if merged is None:
        return None
    project_doc = _read_json(project / layout.PROJECT_FILE) or {}
    existing = _read_json(project / SITE_FILE)
    merged_meta = _metadata(merged)
    scan_type = (
        project_doc.get("scan_type")
        or merged_meta.get("scan_type")
        or (existing.get("scan_type") if isinstance(existing, dict) else None)
    )
    if scan_type != "exterior":
        return None
    try:
        metadata_mtime = (merged / "metadata.json").stat().st_mtime_ns
        site_mtime = (project / SITE_FILE).stat().st_mtime_ns
    except OSError:
        return None
    site_rows = existing.get("sessions") if isinstance(existing, dict) else None
    first_row = site_rows[0] if isinstance(site_rows, list) and site_rows else None
    source_current = (
        isinstance(first_row, dict)
        and first_row.get("folder") == merged.name
        and (project / MESH_FILE).is_file()
        and site_mtime >= metadata_mtime
    )
    if source_current:
        return None
    params = _site_fitting_params(existing)
    params.update(build_kwargs)
    from . import contracts

    try:
        build = build_site_document(project.parent.parent, merged, **params)
        errors = contracts.validate("site_geometry", build.document, contracts_root)
        if errors:
            raise SiteError(
                "generated site.json is invalid: " + "; ".join(errors[:4])
            )
        paths = write_site_outputs(build, project, session_name=merged.name)
    except Exception as exc:  # noqa: BLE001 - keep previous site, report failure
        return {
            "status": "failed",
            "project": project.name,
            "session": merged.name,
            "refit_from_merged": True,
            "error": str(exc),
        }
    document = build.document
    outcome = {
        "status": "built",
        "project": project.name,
        "session": merged.name,
        "refit_from_merged": True,
        "trees": len(document.get("trees", [])),
        "structures": len(document.get("structures", [])),
        "ground_faces": document.get("ground", {}).get("faces", 0),
        "canopy_faces": document.get("canopy", {}).get("faces", 0),
        "glb": bool(paths.get("glb")),
        "skp": paths["skp"].name if paths.get("skp") else None,
    }
    if paths.get("skp_error"):
        outcome["skp_error"] = paths["skp_error"]
    return outcome


def _is_sensor_frame_live_session(session: Path) -> bool:
    """True when a session is a live L2 capture still in the sensor frame."""

    metadata = _metadata(session)
    frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
    if frames.get("point_frame") != "sensor":
        return False
    return (session / "raw" / "packets.bin").is_file()


def _linked_registered_session(project: Path, source_session: Path) -> Path | None:
    source_id = _metadata(source_session).get("session_id")
    if not isinstance(source_id, str) or not source_id:
        return None
    for candidate in project_sessions(project):
        if candidate == source_session:
            continue
        metadata = _metadata(candidate)
        frames = metadata.get("frames") if isinstance(metadata.get("frames"), dict) else {}
        linked = metadata.get("linked_session_ids")
        registered_by = str(frames.get("registered_by") or "")
        if (
            isinstance(linked, list)
            and source_id in linked
            and "Point-LIO" in registered_by
            and metadata.get("status") == "complete"
        ):
            return candidate
    return None


def _auto_live_play_rate(session: Path) -> float:
    """Choose conservative Point-LIO playback from the scan's point density.

    The emulated amd64 Point-LIO container processes roughly 13k raw points per
    second on the Mac. Playing a bag faster than that builds a backlog; the
    drain then kills the node before all scans are processed (partial maps).
    """

    metadata = _metadata(session)
    points = metadata.get("point_count")
    timebase = metadata.get("timebase") if isinstance(metadata.get("timebase"), dict) else {}
    start = timebase.get("sensor_start_ns")
    end = timebase.get("sensor_end_ns")
    try:
        points_value = int(points)
        duration = (int(end) - int(start)) / 1e9
    except (TypeError, ValueError):
        return 0.25
    if points_value < 100 or duration <= 0.5:
        return 0.25
    rate = 13000.0 / (points_value / duration)
    return round(max(0.05, min(0.50, rate)), 2)


def _auto_register_live(
    project: Path,
    session: Path,
    *,
    contracts_root: str | os.PathLike[str] | None,
    build_kwargs: dict,
    build_site: bool = True,
) -> dict:
    """Run the offline Point-LIO pipeline for an unposed live packet-log session."""

    existing = _linked_registered_session(project, session)
    if existing is not None:
        return {
            "status": "skipped",
            "reason": "registered_map_exists",
            "project": project.name,
            "session": existing.name,
        }

    report_path = project / layout.PROCESSED_SUBDIR / "lio" / session.name / "report.json"
    previous = _read_json(report_path)
    if isinstance(previous, dict) and previous.get("status") == "failed":
        return {
            "status": "skipped",
            "reason": "previous_point_lio_failure",
            "project": project.name,
            "session": session.name,
        }

    from . import lio

    allowed = {
        "grid", "platform_height", "max_trunks", "max_eccentricity",
        "max_height", "max_base_radius", "trim", "include_canopy",
        "include_planes", "ground_method",
    }
    kwargs = {key: value for key, value in build_kwargs.items() if key in allowed}
    try:
        report = lio.run_reconstruction(
            project.parent.parent,
            session,
            play_rate=_auto_live_play_rate(session),
            drain_seconds=10.0,
            build_site=build_site,
            contracts_root=contracts_root,
            **kwargs,
        )
    except Exception as exc:  # noqa: BLE001 - report failure, keep imported raw data
        return {
            "status": "failed",
            "project": project.name,
            "session": session.name,
            "map": True,
            "error": str(exc),
        }
    site = report.get("site") if isinstance(report.get("site"), dict) else {}
    derived = report.get("derived_session") if isinstance(report.get("derived_session"), dict) else {}
    outcome = {
        "status": "built",
        "project": project.name,
        "session": derived.get("folder") or session.name,
        "source_session": session.name,
        "map": True,
        "map_only": not bool(site),
        "trees": site.get("trees", 0),
        "structures": site.get("structures", 0),
        "ground_faces": site.get("ground_faces", 0),
        "canopy_faces": site.get("canopy_faces", 0),
        "glb": bool(site.get("glb")),
        "skp": Path(site["skp"]).name if site.get("skp") else None,
    }
    if report.get("status") == "warn":
        outcome["warning"] = report.get("site_error") or report.get("skp_error")
    merged = report.get("merged_session")
    if isinstance(merged, dict) and merged.get("status") in ("merged", "partial", "failed", "skipped"):
        if merged.get("status") in ("merged", "partial"):
            outcome["merged"] = {
                "status": merged.get("status"),
                "session": merged.get("session"),
                "placed_count": merged.get("placed_count"),
                "point_count": merged.get("point_count"),
            }
        elif merged.get("status") == "failed":
            outcome["merged"] = {"status": "failed", "error": merged.get("error")}
            outcome["merge_warning"] = merged.get("error")
    return outcome


def _build_site_outcome(
    project: Path,
    session: Path,
    *,
    contracts_root: str | os.PathLike[str] | None,
    build_kwargs: dict,
) -> dict:
    from . import contracts

    try:
        build = build_site_document(
            project.parent.parent, session, **build_kwargs
        )
        errors = contracts.validate("site_geometry", build.document, contracts_root)
        if errors:
            raise SiteError(
                "generated site.json is invalid: " + "; ".join(errors[:4])
            )
        paths = write_site_outputs(build, project, session_name=session.name)
    except Exception as exc:  # noqa: BLE001 - report processing failure, keep import
        return {
            "status": "failed",
            "project": project.name,
            "session": session.name,
            "error": str(exc),
        }
    document = build.document
    outcome = {
        "status": "built",
        "project": project.name,
        "session": session.name,
        "trees": len(document.get("trees", [])),
        "structures": len(document.get("structures", [])),
        "ground_faces": document.get("ground", {}).get("faces", 0),
        "canopy_faces": document.get("canopy", {}).get("faces", 0),
        "glb": bool(paths.get("glb")),
        "skp": paths["skp"].name if paths.get("skp") else None,
    }
    if paths.get("skp_error"):
        outcome["skp_error"] = paths["skp_error"]
    return outcome


def auto_build_site(
    project_dir: str | os.PathLike[str],
    *,
    contracts_root: str | os.PathLike[str] | None = None,
    **build_kwargs,
) -> dict:
    """Auto-register live scans, merge maps and keep the exterior site current.

    New live scans are registered even when a site already exists, the derived
    multi-scan merged session is regenerated, and an exterior site fit is
    rebuilt from the merged map when one exists. Automatic merged refits reuse
    the existing ``site.json`` fitting parameters; single-scan sites keep the
    previous skip-if-exists behaviour. Returns a small status dict.
    """

    project = Path(project_dir)
    project_doc = _read_json(project / layout.PROJECT_FILE)
    if not isinstance(project_doc, dict):
        return {"status": "skipped", "reason": "no_project", "project": project.name}
    site_exists = (project / SITE_FILE).is_file()
    sessions = project_sessions(project)
    pending_live = [
        session
        for session in sessions
        if _is_sensor_frame_live_session(session)
        and _linked_registered_session(project, session) is None
    ]

    if pending_live and not site_exists and len(pending_live) == 1:
        # Keep the original one-scan flow: registration and site build in one
        # Point-LIO run (also the shape covered by existing unit tests).
        return _auto_register_live(
            project,
            pending_live[0],
            contracts_root=contracts_root,
            build_kwargs=build_kwargs,
            build_site=True,
        )

    from .merge import auto_merge_project

    registration_outcomes: list[dict] = []
    if pending_live:
        for session in pending_live:
            outcome = _auto_register_live(
                project,
                session,
                contracts_root=contracts_root,
                build_kwargs=build_kwargs,
                build_site=False,
            )
            if outcome.get("status") in ("built", "failed"):
                registration_outcomes.append(outcome)

    merge_outcome = auto_merge_project(project, contracts_root=contracts_root)

    def merged_payload(outcome: dict) -> dict:
        if merge_outcome.get("status") in ("merged", "partial"):
            outcome["merged"] = {
                "status": merge_outcome.get("status"),
                "session": merge_outcome.get("session"),
                "placed_count": merge_outcome.get("placed_count"),
                "point_count": merge_outcome.get("point_count"),
            }
        elif merge_outcome.get("status") == "failed":
            outcome["merged"] = {
                "status": "failed",
                "error": merge_outcome.get("error"),
            }
            outcome.setdefault("merge_warning", merge_outcome.get("error"))
        return outcome

    if site_exists:
        map_outcome = None
        if registration_outcomes:
            built_maps = [item for item in registration_outcomes if item.get("status") == "built"]
            failures = [item for item in registration_outcomes if item.get("status") == "failed"]
            if built_maps:
                map_outcome = dict(built_maps[-1])
                map_outcome.update(
                    {"status": "built", "map_only": True, "maps": registration_outcomes}
                )
                if failures:
                    map_outcome["failed_maps"] = failures
                    map_outcome["warning"] = (
                        f"{len(failures)} scan(s) failed Point-LIO registration; "
                        "see the Mac watcher log"
                    )
            else:
                map_outcome = dict(failures[-1])
                map_outcome["maps"] = registration_outcomes

        refit = _site_refit_from_merged(
            project, contracts_root=contracts_root, build_kwargs=build_kwargs
        )
        if refit is not None:
            if refit.get("status") == "failed":
                outcome = dict(refit)
                if registration_outcomes:
                    outcome["maps"] = registration_outcomes
                return merged_payload(outcome)
            outcome = dict(refit)
            outcome["map_only"] = False
            if map_outcome is not None:
                outcome["maps"] = registration_outcomes
                outcome["map"] = map_outcome.get("status") == "built"
                if map_outcome.get("failed_maps"):
                    outcome["failed_maps"] = map_outcome["failed_maps"]
                    outcome["warning"] = map_outcome.get("warning")
            return merged_payload(outcome)

        if map_outcome is not None:
            return merged_payload(map_outcome)
        if merge_outcome.get("status") in ("merged", "partial"):
            return merged_payload(
                {
                    "status": "built",
                    "project": project.name,
                    "map_only": True,
                    "session": merge_outcome.get("session"),
                    "source_count": merge_outcome.get("source_count"),
                    "placed_count": merge_outcome.get("placed_count"),
                    "point_count": merge_outcome.get("point_count"),
                    "merged_only": True,
                }
            )
        if merge_outcome.get("status") == "failed":
            return merged_payload(
                {
                    "status": "failed",
                    "project": project.name,
                    "error": merge_outcome.get("error"),
                }
            )
        return {"status": "skipped", "reason": "site_exists", "project": project.name}

    if registration_outcomes:
        scan_type = project_doc.get("scan_type") or next(
            (
                _metadata(session).get("scan_type")
                for session in sessions
                if _metadata(session).get("scan_type")
            ),
            None,
        )
        if scan_type != "interior":
            target: Path | None = None
            if merge_outcome.get("status") in ("merged", "partial"):
                merged_folder = merge_outcome.get("session")
                if isinstance(merged_folder, str) and merged_folder:
                    candidate = project / layout.SCANS_SUBDIR / merged_folder
                    if (candidate / "metadata.json").is_file():
                        target = candidate
            if target is None:
                for item in reversed(registration_outcomes):
                    folder_name = item.get("session")
                    if item.get("status") == "built" and isinstance(folder_name, str):
                        candidate = project / layout.SCANS_SUBDIR / folder_name
                        if (candidate / "metadata.json").is_file():
                            target = candidate
                            break
            if target is not None:
                outcome = _build_site_outcome(
                    project,
                    target,
                    contracts_root=contracts_root,
                    build_kwargs=build_kwargs,
                )
                outcome["map"] = True
                outcome["map_only"] = False
                outcome["maps"] = registration_outcomes
                outcome["source_session"] = registration_outcomes[-1].get("source_session")
                return merged_payload(outcome)
        if registration_outcomes:
            return merged_payload(dict(registration_outcomes[-1]))

    scan_type = project_doc.get("scan_type")
    if scan_type == "interior":
        if not sessions:
            return {"status": "skipped", "reason": "interior", "project": project.name}
        try:
            interior_session = select_site_session(project)
        except SiteError as exc:
            return {"status": "skipped", "reason": str(exc), "project": project.name}
        if _is_sensor_frame_live_session(interior_session):
            return _auto_register_live(
                project,
                interior_session,
                contracts_root=contracts_root,
                build_kwargs=build_kwargs,
            )
        return {"status": "skipped", "reason": "interior", "project": project.name}
    try:
        session = select_site_session(project)
    except SiteError as exc:
        return {"status": "skipped", "reason": str(exc), "project": project.name}
    scan_type = project_doc.get("scan_type") or _metadata(session).get("scan_type")
    if scan_type == "interior":
        if _is_sensor_frame_live_session(session):
            return _auto_register_live(
                project,
                session,
                contracts_root=contracts_root,
                build_kwargs=build_kwargs,
            )
        return {"status": "skipped", "reason": "interior", "project": project.name}
    if scan_type != "exterior":
        return {
            "status": "skipped",
            "reason": "scan_type unset",
            "project": project.name,
        }
    if _is_sensor_frame_live_session(session):
        return _auto_register_live(
            project,
            session,
            contracts_root=contracts_root,
            build_kwargs=build_kwargs,
        )
    if not (session / "raw" / "frames.bin").is_file():
        return {
            "status": "skipped",
            "reason": "no decoded frames.bin",
            "project": project.name,
            "session": session.name,
        }
    return _build_site_outcome(
        project,
        session,
        contracts_root=contracts_root,
        build_kwargs=build_kwargs,
    )


def write_site_outputs(
    build: SiteBuild,
    directory: str | os.PathLike[str],
    *,
    session_name: str,
    label: str | None = None,
) -> dict:
    """Write site.json/site.glb plus the matching site .skp export.

    Registered maps use the same cached scan surface as watch/export.
    GLB and site.json retain CAD fits. A missing/broken openSkp does not
    prevent the site model from being written; the error is reported as
    ``skp_error`` in the returned paths.
    """

    target = Path(directory).expanduser().resolve()
    skp_result = None
    skp_error = None
    try:
        from .skp_export import export_site_build, export_surface, is_registered

        session = target / layout.SCANS_SUBDIR / session_name
        if is_registered(session):
            skp_result = export_surface(session, name=label)
        else:
            skp_result = export_site_build(build, target, session_name=session_name, label=label)
    except Exception as exc:  # noqa: BLE001 - keep core site outputs
        skp_error = f"{type(exc).__name__}: {exc}"
    else:
        build.document.setdefault("exports", {})["skp"] = skp_result.path.name

    paths = write_site(build, target)
    if skp_result is not None:
        paths["skp"] = skp_result.path
    if skp_error:
        paths["skp_error"] = skp_error
    return paths


def _read_json(path: Path) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def _tree_entry(index: int, fit: TrunkFit) -> dict:
    slices = [
        {
            "z": round(item.z, 3),
            "centre": [round(item.centre[0], 3), round(item.centre[1], 3)],
            "radii": [
                round(float(value), 4)
                for value in (item.profile or [item.radius] * 16)
            ],
            "coverage": round(item.coverage, 3),
            "inliers": int(item.inliers),
        }
        for item in fit.measured
    ]
    entry = {
        "id": f"T{index:02d}",
        "centre": [round(fit.centre[0], 3), round(fit.centre[1], 3)],
        "ground_z": round(fit.ground_z, 3),
        "measured_top_z": round(fit.measured_top or fit.ground_z, 3),
        "slices_measured": len(fit.measured),
        "profile": {
            "bins": len(slices[0]["radii"]) if slices else 16,
            "slices": slices,
        },
        "notes": list(fit.notes),
    }
    if fit.radius_at_base:
        entry["diameter_at_base_m"] = round(fit.radius_at_base * 2, 3)
    if fit.measured:
        entry["eccentricity"] = round(
            max(item.eccentricity for item in fit.measured), 3
        )
    if fit.platform_height is not None:
        entry["platform"] = {
            "height_m": round(fit.platform_height, 3),
            "measured": bool(fit.platform_measured),
        }
        if fit.radius_at_platform is not None:
            entry["platform"]["radius_m"] = round(fit.radius_at_platform, 3)
    else:
        entry["platform"] = {"height_m": 0.0, "measured": False}
    return entry


def build_site_document(
    data_root: str | os.PathLike[str],
    session_dir: str | os.PathLike[str],
    *,
    grid: float = 1.0,
    canopy_min: float = 1.0,
    platform_height: float | None = None,
    include_canopy: bool = True,
    include_planes: bool = True,
    ground_method: str = "csf",
    trunk_regions: list[tuple[float, float]] | None = None,
    auto_trunks: bool = True,
    max_trunks: int = 60,
    max_eccentricity: float = 2.0,
    max_height: float = 30.0,
    max_base_radius: float = 2.0,
    trim: float = 0.999,
) -> SiteBuild:
    """Fit everything and assemble the document (no files written yet)."""

    session = Path(session_dir).expanduser().resolve()
    metadata = _metadata(session)
    if not metadata:
        raise SiteError(f"{session.name}: no readable metadata.json")

    from .skp_export import load_points

    points = trim_points(load_points(session), quantile=trim)
    ground: GroundSurface = fit_ground(points, grid=grid, method=ground_method)

    fit_list: list[TrunkFit] = []
    if trunk_regions:
        for cx, cy in trunk_regions:
            fit = fit_trunk(
                points,
                (cx, cy),
                ground_z=ground.z_at(cx, cy),
                platform_height=platform_height,
            )
            if fit is not None and fit.fitted:
                fit_list.append(fit)
    elif auto_trunks:
        fit_list = find_trunks(
            points,
            ground,
            platform_height=platform_height,
            max_eccentricity=max_eccentricity,
            max_height=max_height,
            max_base_radius=max_base_radius,
            limit=max_trunks,
        )

    # Don't let a fitted bare trunk's own returns become a canopy blob.
    trunk_exclude: list[tuple[float, float, float]] = []
    for fit in fit_list:
        radii = [fit.radius_at_base] if fit.radius_at_base else []
        for item in fit.measured:
            if item.profile:
                radii.extend(item.profile)
            elif item.radius is not None:
                radii.append(item.radius)
        radius = (max(radii) if radii else 0.25) + 0.25
        trunk_exclude.append((float(fit.centre[0]), float(fit.centre[1]), float(radius)))
    canopy = build_site(
        points,
        grid=grid,
        canopy_min=canopy_min,
        detect_trunks=False,
        canopy_exclude=trunk_exclude,
    )

    trunk_faces = []
    for fit in fit_list:
        top = (fit.ground_z + platform_height) if platform_height else None
        measured, inferred = trunk_solid(
            fit, top=top, inferred_tail=bool(platform_height)
        )
        trunk_faces.extend(measured)
        trunk_faces.extend(inferred)

    structures = []
    structure_faces = []
    if include_planes and len(points) > 1000:
        above = points[points[:, 2] > ground.z_min + 0.4]
        fitted_planes = filter_structure_planes(
            fit_planes(above, min_inliers=800), ground
        )
        for plane in fitted_planes:
            structures.append(
                {
                    "normal": [round(value, 4) for value in plane.normal],
                    "offset": round(plane.offset, 3),
                    "inliers": plane.inliers,
                    "residual_m": round(plane.residual, 4),
                    "corners": [[round(v, 3) for v in corner] for corner in plane.corners],
                }
            )
            structure_faces.append(plane.corners)

    project = _project_of(session)
    catalog = _read_json(project / layout.PROJECT_FILE) if project else {}

    xs, ys, zs = points[:, 0], points[:, 1], points[:, 2]
    document = {
        "schema_version": 1,
        "site_id": metadata.get("site_id") or "",
        "site_name": catalog.get("site_name") or metadata.get("name") or session.name,
        "units": "m",
        "created_utc": _utc_now(),
        "generator": {"name": "piscan", "version": __version__},
        "sessions": [
            {
                "folder": session.name,
                "session_id": metadata.get("session_id") or "",
                "points": int(len(points)),
            }
        ],
        "ground": {
            "method": ground.method,
            "grid_m": grid,
            "bounds": [
                round(float(xs.min()), 2),
                round(float(ys.min()), 2),
                round(float(zs.min()), 2),
                round(float(xs.max()), 2),
                round(float(ys.max()), 2),
                round(float(zs.max()), 2),
            ],
            "z_range": [round(ground.z_min, 2), round(ground.z_max, 2)],
            "faces": len(ground.faces()),
            "interpolated": round(ground.interpolated, 4),
            "mesh": f"{MESH_FILE}#Ground",
        },
        "canopy": {
            "included": bool(include_canopy),
            "grid_m": grid,
            "faces": len(canopy.canopy_faces) if include_canopy else 0,
            "max_z": round(canopy.canopy_max, 2),
        },
        "fitting": {
            "max_trunks": int(max_trunks),
            "max_eccentricity": round(float(max_eccentricity), 4),
            "max_height_m": round(float(max_height), 3),
            "max_base_radius_m": round(float(max_base_radius), 3),
            "trim": round(float(trim), 5),
            "platform_height_m": None if platform_height is None else round(float(platform_height), 3),
            "include_canopy": bool(include_canopy),
            "include_planes": bool(include_planes),
            "ground_method": ground_method,
            "canopy_min_m": round(float(canopy_min), 3),
        },
        "trees": [_tree_entry(index + 1, fit) for index, fit in enumerate(fit_list)],
        "structures": structures,
        "exports": {"glb": MESH_FILE, "skp": None},
    }
    if metadata.get("scan_type"):
        document["scan_type"] = metadata["scan_type"]

    return SiteBuild(
        document=document,
        ground_faces=ground.faces(),
        canopy_faces=list(canopy.canopy_faces) if include_canopy else [],
        trunk_faces=trunk_faces,
        structure_faces=structure_faces,
    )


def _triangles(faces, precision: int = 6) -> tuple[list, list]:
    """Triangulate and weld by coordinate.

    Trimesh's own merge leaves neighbouring grid faces unshared, which shows up
    downstream as thousands of disconnected shells; a coordinate-keyed cache is
    unambiguous and makes the surface one connected sheet.
    """

    lookup: dict[tuple[float, float, float], int] = {}
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []

    for face in faces:
        ids = []
        for point in face:
            key = (round(point[0], precision), round(point[1], precision), round(point[2], precision))
            index = lookup.get(key)
            if index is None:
                index = len(vertices)
                lookup[key] = index
                vertices.append(key)
            ids.append(index)
        for k in range(1, len(ids) - 1):
            triangles.append((ids[0], ids[k], ids[k + 1]))

    return vertices, triangles


def write_site(build: SiteBuild, directory: str | os.PathLike[str]) -> dict:
    """Write site.json atomically, and site.glb beside it."""

    target = Path(directory).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)

    document = dict(build.document)
    mesh_path = target / MESH_FILE

    try:
        import trimesh

        scene = trimesh.Scene()
        for name, faces in (
            ("Ground", build.ground_faces),
            ("Canopy", build.canopy_faces),
            ("Trunks", build.trunk_faces),
            ("Structures", build.structure_faces),
        ):
            if not faces:
                continue
            vertices, triangles = _triangles(faces)
            if not triangles:
                continue
            mesh = trimesh.Trimesh(
                vertices=np.asarray(vertices, dtype=np.float64),
                faces=np.asarray(triangles, dtype=np.int64),
                process=False,  # already welded by _triangles
            )
            # Consistent winding matters to any downstream solid modeller, and
            # costs nothing here.
            try:
                trimesh.repair.fix_winding(mesh)
            except Exception:  # noqa: BLE001 - winding repair is best effort
                pass
            scene.add_geometry(mesh, geom_name=name, node_name=name)
        # site.json is Z-up metres; glTF is Y-up, so the mesh is rotated on the
        # way out. Viewers then read it without an axis flag.
        scene.apply_transform(
            trimesh.transformations.rotation_matrix(-np.pi / 2, [1.0, 0.0, 0.0])
        )
        scene.export(str(mesh_path))
        document.setdefault("exports", {})["glb"] = MESH_FILE
    except ImportError:  # pragma: no cover - trimesh ships with openskp
        document.setdefault("exports", {})["glb"] = None

    descriptor, temporary = tempfile.mkstemp(prefix=".site-", dir=target)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target / SITE_FILE)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise

    build.document = document
    build.paths = {
        "site": target / SITE_FILE,
        "glb": mesh_path if mesh_path.exists() else None,
    }
    return build.paths
