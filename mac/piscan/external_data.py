"""Reserved interfaces for external, non-LiDAR project datasets.

External data (drone/ground photos, photogrammetry outputs, Gaussian splats,
orthophotos and elevation models) is a companion visualization/reference layer.
The LiDAR project model (``scans/``, ``site.json``, ``model/``) remains the
authority for physical geometry and measurements. This module reserves the
names and descriptor validation those future adapters share; it does not run
photogrammetry, splat training or rendering.

Proposed per-capture layout (original source stays immutable in ``raw/``)::

    raw/<capture_id>/...                         original downloaded/dropped data
    processed/<capture_id>/external/dataset.json  piscan external-dataset/1 manifest
    processed/<capture_id>/external/registration.json  optional project-frame transform
    processed/<capture_id>/external/assets/...   normalized viewable derivatives

Ingestion starts in the existing project inbox (available for interior and
exterior projects alike): raw image sets in ``inbox/photos/`` and tool outputs
in ``inbox/other/``. The inbox already hashes/registers them and detects formats;
adapters are added later without changing the capture registry or raw store.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import contracts, layout

EXTERNAL_INTERFACE_VERSION = 1
EXTERNAL_DIR_NAME = "external"
MANIFEST_NAME = "dataset.json"
REGISTRATION_NAME = "registration.json"
ASSETS_DIR_NAME = "assets"

#: Normalized dataset kinds accepted by contracts/external-dataset.schema.json.
DATASET_KINDS = (
    "photo-set",
    "photogrammetry",
    "point-cloud",
    "mesh",
    "gaussian-splat",
    "orthophoto",
    "elevation-model",
)

#: Inbox ``detected_format`` -> reserved descriptor kind. Formats not listed
#: here (HouseCapture, piScan sessions) are not external companion datasets.
KIND_BY_DETECTED_FORMAT = {
    "photo": "photo-set",
    "photo-set": "photo-set",
    "opendronemap": "photogrammetry",
    "colmap": "photogrammetry",
    "point-cloud": "point-cloud",
    "mesh": "mesh",
    "gaussian-splat": "gaussian-splat",
    "geotiff": "orthophoto",  # adapter later distinguishes orthophoto vs DEM
}

_CAPTURE_ID = re.compile(r"^cap_[0-9a-f]{12}$")


def kind_for_detected_format(detected_format: str | None) -> str | None:
    """Reserved kind for an inbox entry, or None when not an external dataset."""

    if not isinstance(detected_format, str):
        return None
    return KIND_BY_DETECTED_FORMAT.get(detected_format)


def external_dir(
    project_dir: str | Path, capture_id: str
) -> Path:
    """Reserved directory for an external capture's normalized derivatives."""

    if not isinstance(capture_id, str) or not _CAPTURE_ID.match(capture_id):
        raise ValueError(f"invalid capture id: {capture_id!r}")
    return (
        Path(project_dir)
        / layout.PROCESSED_SUBDIR
        / capture_id
        / EXTERNAL_DIR_NAME
    )


def manifest_path(project_dir: str | Path, capture_id: str) -> Path:
    return external_dir(project_dir, capture_id) / MANIFEST_NAME


def registration_path(project_dir: str | Path, capture_id: str) -> Path:
    return external_dir(project_dir, capture_id) / REGISTRATION_NAME


def assets_dir(project_dir: str | Path, capture_id: str) -> Path:
    return external_dir(project_dir, capture_id) / ASSETS_DIR_NAME


def validate_manifest(document: object) -> list[str]:
    """Validate a reserved external-dataset descriptor (empty means valid)."""

    return contracts.validate("external_dataset", document)
