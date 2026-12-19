"""Native piScan packet log -> Point-LIO registered map/trajectory pipeline.

Raw capture is never modified. Work happens under
``projects/<project>/processed/lio/<session>/``:

1. the container's ``packet_to_bag.py`` turns ``raw/packets.bin`` into a ROS1
   bag preserving native timestamps, full-rate IMU, per-point timing and
   calibration;
2. the pinned Point-LIO container runs offline and writes a registered map
   PCD plus full 6-DOF odometry;
3. this module records quality/missing-data/error reports, writes a derived
   registered-map session (never overwriting the original capture), and feeds
   the existing exterior site reconstruction (``site.json`` / ``site.glb``)
   and optionally an openSkp export.

The backend is unitreerobotics/point_lio_unilidar at a pinned commit, run as
an external Docker image (GPL-2.0; never linked into piScan).
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path

import numpy as np

from . import __version__, contracts, layout, manifest
from .paths import slugify

PACKET_LOG_RELATIVE = "raw/packets.bin"
POINT_LIO_COMMIT = "18ed5976d8fab2bd8a5148c26a40692bd3c0dc91"
PACKET_LIO_IMAGE = "piscan-lio:noetic"
LIO_SUBDIR = "lio"
RAW_MAGIC = b"PISCANFR"
RAW_VERSION = 1

#: Mono-repo root: mac/piscan/lio.py -> repo root
REPO_ROOT = Path(__file__).resolve().parents[2]


class LioError(RuntimeError):
    """A reconstruction step failed (raw capture is never deleted)."""


def _utc_now() -> str:
    return (
        _datetime.datetime.now(_datetime.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _read_json(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _atomic_write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def find_packet_log(session: Path) -> Path:
    metadata = _read_json(session / "metadata.json") or {}
    for item in metadata.get("raw_files", []) if isinstance(metadata.get("raw_files"), list) else []:
        if isinstance(item, dict) and str(item.get("path", "")).endswith("packets.bin"):
            candidate = session / str(item["path"])
            if candidate.is_file():
                return candidate
    candidate = session / PACKET_LOG_RELATIVE
    if candidate.is_file():
        return candidate
    raise LioError(
        f"{session.name}: no native packet log ({PACKET_LOG_RELATIVE}) — "
        "the pipeline requires Pi packet recordings, not preview frames"
    )


# ---------------------------------------------------------------------------
# PCD reader (PCL DATA binary/ascii, x/y/z field lookup)
# ---------------------------------------------------------------------------


def read_pcd_points(path: str | os.PathLike[str]) -> tuple[np.ndarray, dict]:
    """Return (N,3) float32 points and a small metadata dict."""

    pcd_path = Path(path)
    header: dict[str, list[str]] = {}
    data_offset = None
    with pcd_path.open("rb") as handle:
        while True:
            line = handle.readline()
            if not line:
                break
            try:
                text = line.decode("ascii").strip()
            except UnicodeDecodeError as exc:
                raise LioError(f"invalid PCD header in {pcd_path.name}") from exc
            if not text or text.startswith("#"):
                continue
            parts = text.split()
            key = parts[0].upper()
            header.setdefault(key, []).extend(parts[1:])
            if key == "DATA":
                data_offset = handle.tell()
                break
    if data_offset is None or "DATA" not in header:
        raise LioError(f"{pcd_path.name}: PCD header has no DATA line")
    fields = header.get("FIELDS", [])
    sizes = [int(v) for v in header.get("SIZE", [])]
    types = header.get("TYPE", [])
    counts = [int(v) for v in header.get("COUNT", ["1"] * len(fields))]
    points = int(header.get("POINTS", ["0"])[0])
    if not fields or "x" not in fields or "y" not in fields or "z" not in fields:
        raise LioError(f"{pcd_path.name}: PCD has no x/y/z fields (FIELDS={fields})")
    data_mode = header["DATA"][0].lower()
    raw = pcd_path.read_bytes()[data_offset:]

    if data_mode == "ascii":
        if not raw.strip():
            return np.zeros((0, 3), dtype=np.float32), {"fields": fields, "points": 0}
        table = np.loadtxt(raw.splitlines(), dtype=np.float64, ndmin=2)
        column = 0
        indices = {}
        for name, count in zip(fields, counts):
            if name in ("x", "y", "z"):
                indices[name] = column
            column += count
        return (
            np.column_stack([table[:, indices["x"]], table[:, indices["y"]], table[:, indices["z"]]]).astype(np.float32),
            {"fields": fields, "points": int(len(table)), "data": "ascii"},
        )
    if data_mode != "binary":
        raise LioError(
            f"{pcd_path.name}: unsupported PCD DATA mode {data_mode!r} (need binary or ascii)"
        )
    if len(sizes) != len(fields) or len(types) != len(fields) or len(counts) != len(fields):
        raise LioError(f"{pcd_path.name}: incomplete PCD field metadata")
    offsets = []
    cursor = 0
    type_map = {
        ("F", 4): "<f4", ("F", 8): "<f8",
        ("I", 1): "<i1", ("I", 2): "<i2", ("I", 4): "<i4", ("I", 8): "<i8",
        ("U", 1): "<u1", ("U", 2): "<u2", ("U", 4): "<u4", ("U", 8): "<u8",
    }
    for size, kind, count in zip(sizes, types, counts):
        offsets.append(cursor)
        cursor += size * count
    point_step = cursor
    if len(raw) < points * point_step:
        points = len(raw) // point_step
    if points <= 0:
        return np.zeros((0, 3), dtype=np.float32), {"fields": fields, "points": 0, "data": "binary"}
    wanted = {}
    cursor = 0
    for name, size, kind, count in zip(fields, sizes, types, counts):
        if name in ("x", "y", "z"):
            key = (kind.upper(), size)
            if key not in type_map:
                raise LioError(f"{pcd_path.name}: unsupported field type {kind}{size} for {name}")
            wanted[name] = (cursor, type_map[key])
        cursor += size * count
    dtype = np.dtype({
        "names": list(wanted),
        "formats": [fmt for _off, fmt in wanted.values()],
        "offsets": [off for off, _fmt in wanted.values()],
        "itemsize": point_step,
    })
    table = np.frombuffer(raw, dtype=dtype, count=points)
    xyz = np.column_stack([table["x"], table["y"], table["z"]]).astype(np.float32)
    finite = np.isfinite(xyz).all(axis=1)
    dropped = int((~finite).sum())
    xyz = xyz[finite]
    info = {
        "fields": fields,
        "points": int(len(xyz)),
        "raw_points": int(points),
        "dropped_nonfinite": dropped,
        "data": "binary",
    }
    if len(xyz):
        info["bounds_m"] = [
            float(xyz[:, 0].min()), float(xyz[:, 1].min()), float(xyz[:, 2].min()),
            float(xyz[:, 0].max()), float(xyz[:, 1].max()), float(xyz[:, 2].max()),
        ]
    return xyz, info


# ---------------------------------------------------------------------------
# container orchestration
# ---------------------------------------------------------------------------


def build_image(image: str = PACKET_LIO_IMAGE, *, lio_dir: Path | None = None) -> None:
    docker = shutil.which("docker")
    if docker is None:
        raise LioError("docker is not installed or not on PATH")
    directory = lio_dir or (REPO_ROOT / "mac" / "lio")
    result = subprocess.run(
        [docker, "build", "--platform", "linux/amd64", "-t", image, str(directory)],
        check=False,
    )
    if result.returncode != 0:
        raise LioError(f"docker build failed with exit code {result.returncode}")


def _image_exists(image: str) -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    result = subprocess.run(
        [docker, "image", "inspect", image],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0


def _run_container(
    session: Path,
    work_dir: Path,
    *,
    image: str,
    play_rate: float,
    scan_packets: int,
    range_limit: float,
    drain_seconds: float,
    timeout: float | None = None,
) -> tuple[int, str]:
    docker = shutil.which("docker")
    if docker is None:
        raise LioError("docker is not installed or not on PATH")
    if not _image_exists(image):
        raise LioError(
            f"Docker image {image!r} is not built. Run: "
            f"docker build --platform linux/amd64 -t {image} mac/lio"
        )
    log_path = work_dir / "container.log"
    container_name = f"piscan-lio-{uuid.uuid4().hex[:12]}"
    command = [
        docker, "run", "--rm", "--platform", "linux/amd64",
        "--name", container_name,
        "-v", f"{REPO_ROOT}:/opt/piscan:ro",
        "-v", f"{session}:/input-session:ro",
        "-v", f"{work_dir}:/work",
        "-e", f"SCAN_PACKETS={int(scan_packets)}",
        "-e", f"RANGE_LIMIT={float(range_limit)}",
        "-e", f"PLAY_RATE={float(play_rate)}",
        "-e", f"LIO_DRAIN_SECONDS={float(drain_seconds)}",
        "--entrypoint", "/bin/bash",
        image,
        "/opt/piscan/mac/lio/entrypoint.sh",
    ]
    with log_path.open("wb") as log_handle:
        try:
            completed = subprocess.run(
                command,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
            )
            return completed.returncode, log_path.read_text(encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            subprocess.run(
                [docker, "rm", "-f", container_name],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            log_handle.write(b"\nERROR pipeline timed out\n")
            log_handle.flush()
            return 124, log_path.read_text(encoding="utf-8", errors="replace")


# ---------------------------------------------------------------------------
# derived registered-map session
# ---------------------------------------------------------------------------


def _find_project(session: Path) -> Path:
    project = session.parent.parent
    if not (project / layout.PROJECT_FILE).is_file():
        raise LioError(
            f"{session.name}: session is not inside a Mac project "
            f"(missing {layout.PROJECT_FILE} in {project})"
        )
    return project


def _write_registered_session(
    project_dir: Path,
    original_session: Path,
    *,
    points: np.ndarray,
    poses: list[dict],
    input_report: dict,
    report_relpath: str,
    quality: dict,
    contracts_root: str | os.PathLike[str] | None = None,
) -> tuple[Path, dict]:
    original_meta = _read_json(original_session / "metadata.json") or {}
    project_doc = _read_json(project_dir / layout.PROJECT_FILE) or {}
    original_id = str(original_meta.get("session_id") or "")
    if not original_id:
        raise LioError(f"{original_session.name}: metadata has no session_id")
    derived_id = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"piscan:{original_id}:point-lio-registered")
    )
    original_name = str(original_meta.get("name") or original_session.name)
    derived_name = f"{original_name} (Point-LIO registered)"
    folder = layout.session_folder_name(derived_name, derived_id)
    scans_dir = project_dir / layout.SCANS_SUBDIR
    scans_dir.mkdir(parents=True, exist_ok=True)
    final_dir = scans_dir / folder
    if final_dir.exists():
        old = _read_json(final_dir / "metadata.json") or {}
        if "Point-LIO" not in str(old.get("frames", {}).get("registered_by", "")) or (
            original_id not in (old.get("linked_session_ids") or [])
        ):
            raise LioError(
                f"refusing to replace {final_dir}: it is not a Point-LIO derived session for {original_id}"
            )

    now = _utc_now()
    frame_ts = int(poses[0]["timestamp_ns"]) if poses else 0
    count = int(len(points))
    staging = Path(tempfile.mkdtemp(prefix=f".{folder}.", dir=scans_dir))
    try:
        raw_dir = staging / "raw"
        raw_dir.mkdir(parents=True)
        raw_path = raw_dir / "frames.bin"
        digest = hashlib.sha256()
        with raw_path.open("wb") as handle:
            header = RAW_MAGIC + struct.pack("<I", RAW_VERSION)
            handle.write(header)
            digest.update(header)
            frame_header = struct.pack("<QI", frame_ts, count)
            handle.write(frame_header)
            digest.update(frame_header)
            chunk = 250_000
            for start in range(0, count, chunk):
                data = np.asarray(points[start : start + chunk], dtype="<f4").tobytes()
                handle.write(data)
                digest.update(data)
            handle.write(b"\x00")  # flags: no pose, no attached imu
            digest.update(b"\x00")
            handle.flush()
            os.fsync(handle.fileno())
        raw_sha = digest.hexdigest()
        raw_bytes = raw_path.stat().st_size

        scan_type = project_doc.get("scan_type") or original_meta.get("scan_type")
        metadata = {
            "schema_version": 1,
            "session_id": derived_id,
            "site_id": original_meta.get("site_id") or project_doc.get("site_id"),
            "name": derived_name,
            "created_utc": now,
            "started_utc": now,
            "ended_utc": now,
            "linked_session_ids": [original_id],
            "source": "replay",
            **({"scan_type": scan_type} if scan_type else {}),
            "device": original_meta.get("device") or {"model": "unitree-l2"},
            "firmware": original_meta.get("firmware"),
            "driver_version": "piscan-point-lio",
            "calibration": {
                "note": "derived registered map; original packet calibration preserved in source capture",
                "packet_log_sha256": input_report.get("source_sha256"),
                "packet_calibration": input_report.get("calibration", {}).get("values"),
                "point_lio_commit": POINT_LIO_COMMIT,
                "registration_report": report_relpath,
            },
            "frames": {
                "map": "map",
                "sensor": "lidar",
                "imu": "imu",
                "raw": "raw/frames.bin",
                "layout": "piscan-frames-v1",
                "frame_count": 1,
                "map_source": "point-lio-registered",
                "registered_by": f"Point-LIO (unitreerobotics/point_lio_unilidar {POINT_LIO_COMMIT[:12]})",
                "registration_report": report_relpath,
            },
            "units": "m",
            "timebase": {
                "sensor_clock": "lidar_epoch_ns",
                "host_clock": "utc",
                "sensor_start_ns": int(input_report.get("timestamps", {}).get("first_ns") or 0),
                "sensor_end_ns": int(input_report.get("timestamps", {}).get("last_ns") or 0),
            },
            "point_count": count,
            "imu_count": 0,
            "packet_gaps": int(input_report.get("packets", {}).get("sequence_gaps") or 0),
            "status": "complete",
            "raw_format": "piscan-frames-v1",
            "raw_files": [
                {
                    "path": "raw/frames.bin",
                    "sha256": raw_sha,
                    "bytes": raw_bytes,
                    "content_type": "application/octet-stream",
                }
            ],
        }
        errors = contracts.validate("metadata", metadata, contracts_root)
        if errors:
            raise LioError("derived session metadata is invalid: " + "; ".join(errors[:4]))
        metadata_text = json.dumps(metadata, indent=2) + "\n"
        (staging / "metadata.json").write_text(metadata_text, encoding="utf-8")
        notes = (
            f"# {derived_name}\n\n"
            f"Derived by piScan from `{original_session.name}` using Point-LIO "
            f"(`{POINT_LIO_COMMIT}`) over the native packet log.\n"
            f"Registered points: {count}.  Pose count: {len(poses)}.  "
            f"Quality: {quality.get('status')}.\n"
            f"Trajectory: processed/lio/{original_session.name}/trajectory.json\n"
            "This is a derived registered artifact; the original capture stays untouched.\n"
        )
        (staging / "notes.md").write_text(notes, encoding="utf-8")
        meta_sha = hashlib.sha256(metadata_text.encode("utf-8")).hexdigest()
        (staging / "manifest.sha256").write_text(
            manifest.render({"metadata.json": meta_sha, "raw/frames.bin": raw_sha}),
            encoding="utf-8",
        )
        (staging / "COMPLETE").write_text("", encoding="utf-8")
        if final_dir.exists():
            shutil.rmtree(final_dir)
        os.replace(staging, final_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return final_dir, metadata


# ---------------------------------------------------------------------------
# quality metrics
# ---------------------------------------------------------------------------


def _trajectory_quality(poses: list[dict], input_report: dict, map_points: np.ndarray, map_info: dict) -> dict:
    timestamps = [int(p.get("timestamp_ns") or 0) for p in poses]
    positions = [p.get("position_m") for p in poses]
    quats = [p.get("orientation_quat_wxyz") for p in poses]
    monotonic = all(b >= a for a, b in zip(timestamps, timestamps[1:]))
    path_length = 0.0
    max_gap_s = 0.0
    for index in range(1, len(positions)):
        a, b = positions[index - 1], positions[index]
        if all(isinstance(v, (int, float)) for v in (*a, *b)):
            path_length += math.dist(a, b)
        gap = (timestamps[index] - timestamps[index - 1]) / 1e9
        if math.isfinite(gap) and gap > max_gap_s:
            max_gap_s = gap
    start_end = 0.0
    if len(positions) >= 2 and all(isinstance(v, (int, float)) for v in (*positions[0], *positions[-1])):
        start_end = math.dist(positions[0], positions[-1])
    norms = [math.sqrt(sum(float(v) ** 2 for v in q)) for q in quats if q]
    scan_count = int(input_report.get("scans", {}).get("count") or 0)
    odom_count = len(poses)
    ratio = round(odom_count / scan_count, 4) if scan_count else None
    failures: list[str] = []
    warnings: list[str] = []
    if odom_count == 0:
        failures.append("no odometry poses produced by Point-LIO")
    if len(map_points) == 0:
        failures.append("Point-LIO produced an empty map")
    if scan_count == 0:
        failures.append("no input scans converted")
    if ratio is not None and ratio < 0.8:
        warnings.append(f"only {odom_count}/{scan_count} scans produced poses")
    if not monotonic:
        warnings.append("odometry timestamps are not monotonic")
    if max_gap_s > 1.0:
        warnings.append(f"odometry gap {max_gap_s:.2f} s between poses")
    if norms and (min(norms) < 0.99 or max(norms) > 1.01):
        warnings.append("quaternion norm outside 0.99..1.01")
    missing = list(input_report.get("missing") or [])
    warnings.extend(input_report.get("warnings") or [])
    if odom_count == 0:
        status = "failed"
    elif failures:
        status = "failed"
    elif warnings:
        status = "warn"
    else:
        status = "ok"
    return {
        "status": status,
        "input_scans": scan_count,
        "input_points": int(input_report.get("scans", {}).get("points") or 0),
        "imu_samples": int(input_report.get("imu", {}).get("count") or 0),
        "odom_poses": odom_count,
        "tracked_scan_ratio": ratio,
        "path_length_m": round(path_length, 4),
        "start_end_displacement_m": round(start_end, 4),
        "max_odom_gap_s": round(max_gap_s, 4),
        "timestamps_monotonic": monotonic,
        "quaternion_norm_min": round(min(norms), 6) if norms else None,
        "quaternion_norm_max": round(max(norms), 6) if norms else None,
        "map_points": int(len(map_points)),
        "map_bounds_m": map_info.get("bounds_m"),
        "map_dropped_nonfinite": int(map_info.get("dropped_nonfinite", 0)),
        "missing_data": missing,
        "tracking_failures": failures,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# main reconstruction entry point
# ---------------------------------------------------------------------------


def run_reconstruction(
    data_root: str | os.PathLike[str],
    session: str | os.PathLike[str] | Path,
    *,
    image: str = PACKET_LIO_IMAGE,
    play_rate: float = 0.5,
    scan_packets: int = 18,
    range_limit: float = 100.0,
    drain_seconds: float = 5.0,
    timeout: float | None = None,
    build_site: bool = True,
    grid: float = 1.0,
    platform_height: float | None = None,
    max_trunks: int = 60,
    max_eccentricity: float = 2.0,
    max_height: float = 30.0,
    max_base_radius: float = 2.0,
    trim: float = 0.999,
    include_canopy: bool = True,
    include_planes: bool = True,
    ground_method: str = "csf",
    export_skp: bool = False,
    contracts_root: str | os.PathLike[str] | None = None,
    site_title: str | None = None,
) -> dict:
    session_path = Path(session).expanduser().resolve()
    root = Path(data_root).expanduser().resolve()
    if not session_path.is_dir():
        raise LioError(f"session directory not found: {session_path}")
    metadata = _read_json(session_path / "metadata.json")
    if not metadata:
        raise LioError(f"{session_path.name}: no readable metadata.json")
    project_dir = _find_project(session_path)
    packet_log = find_packet_log(session_path)
    packets_sha_before = _sha256_file(packet_log)
    packets_bytes = packet_log.stat().st_size

    out_dir = project_dir / layout.PROCESSED_SUBDIR / LIO_SUBDIR / session_path.name
    out_dir.mkdir(parents=True, exist_ok=True)
    known_outputs = (
        "input.bag", "odom.bag", "input-report.json", "trajectory.json",
        "trajectory.csv", "map.pcd", "report.json", "lio.log", "play.log",
        "record.log", "roscore.log", "container.log",
    )
    for name in known_outputs:
        (out_dir / name).unlink(missing_ok=True)

    report: dict = {
        "schema_version": 1,
        "generated_utc": _utc_now(),
        "status": "running",
        "pipeline": "native packet log -> Point-LIO registered map/trajectory -> project reconstruction",
        "original": {
            "session_id": metadata.get("session_id"),
            "session_name": metadata.get("name"),
            "folder": session_path.name,
            "packets_path": packet_log.relative_to(session_path).as_posix(),
            "packets_bytes": packets_bytes,
            "packets_sha256": packets_sha_before,
            "immutable": True,
        },
        "lio": {
            "backend": "unitreerobotics/point_lio_unilidar",
            "commit": POINT_LIO_COMMIT,
            "image": image,
            "play_rate": float(play_rate),
            "scan_packets": int(scan_packets),
            "range_limit_m": float(range_limit),
            "license": "GPL-2.0 (external container; never linked)",
        },
        "outputs": {
            "work_dir": str(out_dir),
            "map_pcd": "map.pcd",
            "trajectory_json": "trajectory.json",
            "trajectory_csv": "trajectory.csv",
            "input_report": "input-report.json",
            "lio_log": "lio.log",
        },
    }
    report_path = out_dir / "report.json"

    def fail(message: str, *, details: dict | None = None) -> None:
        report["status"] = "failed"
        report["error"] = message
        if details:
            report.update(details)
        if packet_log.is_file():
            report["original"]["packets_sha256_after"] = _sha256_file(packet_log)
            report["original"]["immutable"] = (
                report["original"]["packets_sha256_after"] == packets_sha_before
            )
        _atomic_write_json(report_path, report)
        raise LioError(message + f" (report: {report_path})")

    code, container_log = _run_container(
        session_path,
        out_dir,
        image=image,
        play_rate=play_rate,
        scan_packets=scan_packets,
        range_limit=range_limit,
        drain_seconds=drain_seconds,
        timeout=timeout,
    )
    report["lio"]["container_exit_code"] = code

    input_report = _read_json(out_dir / "input-report.json")
    report["conversion"] = input_report
    if input_report is None:
        fail(
            "packet-to-bag conversion produced no report",
            details={"lio": {**report["lio"], "container_log_tail": container_log[-2000:]}},
        )
    if not input_report.get("ok"):
        missing = "; ".join(input_report.get("missing") or [])
        fail(
            f"packet-to-bag conversion failed: {input_report.get('error') or missing or 'incomplete'}"
            + f" (log: {out_dir / 'container.log'})",
            details={"quality": {"status": "failed", "input_report": input_report}},
        )
    if code != 0:
        fail(
            f"Point-LIO container exited with code {code} (see {out_dir / 'container.log'})"
            + ("; " + container_log.strip().splitlines()[-1] if container_log.strip() else ""),
        )

    map_path = out_dir / "map.pcd"
    if not map_path.is_file():
        fail("Point-LIO produced no map.pcd")
    try:
        points, map_info = read_pcd_points(map_path)
    except LioError as exc:
        fail(str(exc))
    trajectory_doc = _read_json(out_dir / "trajectory.json")
    if trajectory_doc is None:
        fail("Point-LIO trajectory.json is missing or unreadable")
    poses = trajectory_doc.get("poses") if isinstance(trajectory_doc.get("poses"), list) else []
    quality = _trajectory_quality(poses, input_report, points, map_info)
    report["quality"] = quality
    report["map"] = map_info
    report["map"]["file_bytes"] = map_path.stat().st_size
    report["map"]["sha256"] = _sha256_file(map_path)
    report["trajectory"] = {
        "frame_id": trajectory_doc.get("frame_id"),
        "position_units": trajectory_doc.get("position_units"),
        "orientation_representation": trajectory_doc.get("orientation_representation"),
        "poses": len(poses),
        "first_timestamp_ns": int(poses[0]["timestamp_ns"]) if poses else None,
        "last_timestamp_ns": int(poses[-1]["timestamp_ns"]) if poses else None,
    }
    log_text = (out_dir / "lio.log").read_text(encoding="utf-8", errors="replace") if (out_dir / "lio.log").is_file() else ""
    warning_lines = [line for line in log_text.splitlines() if "WARN" in line or "ERROR" in line]
    report["lio"]["log_warnings"] = len(warning_lines)
    report["lio"]["log_tail"] = warning_lines[-10:] if warning_lines else log_text.splitlines()[-5:]
    report["original"]["packets_sha256_after"] = _sha256_file(packet_log)
    report["original"]["immutable"] = report["original"]["packets_sha256_after"] == packets_sha_before
    if not report["original"]["immutable"]:
        fail("original packet log changed during processing (should be impossible)")

    if quality["status"] == "failed":
        fail(
            "Point-LIO registration failed: " + "; ".join(quality["tracking_failures"]),
        )
    # success: remove intermediate bags to keep processed storage lean
    # (they can be regenerated from the immutable packet log).
    (out_dir / "input.bag").unlink(missing_ok=True)
    (out_dir / "odom.bag").unlink(missing_ok=True)

    # Derived registered-map session for existing reconstruction/viewers.
    report_relpath = f"processed/{LIO_SUBDIR}/{session_path.name}/report.json"
    derived_dir, derived_metadata = _write_registered_session(
        project_dir,
        session_path,
        points=points,
        poses=poses,
        input_report=input_report,
        report_relpath=report_relpath,
        quality=quality,
        contracts_root=contracts_root,
    )
    report["derived_session"] = {
        "folder": derived_dir.name,
        "path": str(derived_dir),
        "session_id": derived_metadata["session_id"],
        "point_count": derived_metadata["point_count"],
    }

    # Keep the project's multi-scan merged map up to date whenever a new
    # registered scan becomes available. Failure here must not fail the
    # single-scan registration; it is recorded on the report.
    try:
        from .merge import auto_merge_project

        merge_outcome = auto_merge_project(
            project_dir, contracts_root=contracts_root
        )
        if merge_outcome.get("status") in ("merged", "partial", "failed"):
            report["merged_session"] = merge_outcome
        elif merge_outcome.get("reason") == "previous_merge_failure":
            report["merged_session"] = merge_outcome
    except Exception as exc:  # noqa: BLE001 - optional derived aggregate
        report["merge_error"] = f"{type(exc).__name__}: {exc}"

    project_doc = _read_json(project_dir / layout.PROJECT_FILE) or {}
    scan_type = derived_metadata.get("scan_type") or project_doc.get("scan_type")
    if build_site and scan_type != "interior":
        try:
            from .site_document import build_site_document, write_site_outputs

            build = build_site_document(
                root,
                derived_dir,
                grid=grid,
                canopy_min=1.0,
                platform_height=platform_height,
                include_canopy=include_canopy,
                include_planes=include_planes,
                ground_method=ground_method,
                auto_trunks=True,
                max_trunks=max_trunks,
                max_eccentricity=max_eccentricity,
                max_height=max_height,
                max_base_radius=max_base_radius,
                trim=trim,
            )
            errors = contracts.validate("site_geometry", build.document, contracts_root)
            if errors:
                raise LioError("site.json invalid: " + "; ".join(errors[:4]))
            paths = write_site_outputs(
                build, project_dir, session_name=derived_dir.name
            )
            report["site"] = {
                "json": str(paths.get("site")),
                "glb": str(paths["glb"]) if paths.get("glb") else None,
                "skp": str(paths["skp"]) if paths.get("skp") else None,
                "skp_error": paths.get("skp_error"),
                "ground_faces": build.document["ground"]["faces"],
                "ground_method": build.document["ground"]["method"],
                "canopy_faces": build.document["canopy"]["faces"],
                "trees": len(build.document["trees"]),
                "structures": len(build.document["structures"]),
                "grid_m": grid,
                "platform_height_m": platform_height,
                "trunk_params": {
                    "max_trunks": max_trunks,
                    "max_eccentricity": max_eccentricity,
                    "max_height": max_height,
                    "max_base_radius": max_base_radius,
                    "trim": trim,
                },
            }
        except Exception as exc:  # noqa: BLE001
            report["status"] = "warn"
            report["site_error"] = f"{type(exc).__name__}: {exc}"
    elif scan_type == "interior":
        report["site_note"] = "interior project: exterior site reconstruction skipped"
    else:
        report["site_note"] = "site reconstruction skipped (--no-site)"

    if export_skp:
        try:
            from .skp_export import export_site

            tree_centres = None
            site_doc = _read_json(project_dir / "site.json") if (project_dir / "site.json").is_file() else None
            if site_doc and isinstance(site_doc.get("trees"), list):
                tree_centres = [
                    (float(tree["centre"][0]), float(tree["centre"][1]))
                    for tree in site_doc["trees"]
                    if isinstance(tree, dict) and isinstance(tree.get("centre"), list) and len(tree["centre"]) == 2
                ] or None
            export_result = export_site(
                root,
                derived_dir,
                grid=grid,
                platform_height=platform_height,
                trunk_regions=tree_centres,
                include_canopy=include_canopy,
                include_planes=include_planes,
                ground_method=ground_method,
                trim=trim,
            )
            report["skp"] = {
                "path": str(export_result.path),
                "bytes": export_result.bytes,
                "stats": export_result.stats,
            }
        except Exception as exc:  # noqa: BLE001
            report["status"] = "warn"
            report["skp_error"] = f"{type(exc).__name__}: {exc}"

    if report["status"] == "running":
        report["status"] = quality["status"]
    report["finished_utc"] = _utc_now()
    _atomic_write_json(report_path, report)
    return report
