"""Synthetic single-room HouseCapture/5 ZIP for importer tests."""

from __future__ import annotations

import io
import json
import math
import zipfile


def wall_transform(center, angle):
    """Column-major 4x4 for a Y-up wall with local +X along *angle* in X/Z."""
    cx, cy, cz = center
    x0, x1, x2 = math.cos(angle), 0.0, math.sin(angle)
    y0, y1, y2 = 0.0, 1.0, 0.0
    z0, z1, z2 = -math.sin(angle), 0.0, math.cos(angle)
    return [
        x0, x1, x2, 0.0,
        y0, y1, y2, 0.0,
        z0, z1, z2, 0.0,
        cx, cy, cz, 1.0,
    ]


def translation_transform(center):
    return [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        float(center[0]), float(center[1]), float(center[2]), 1.0,
    ]


def room_payload() -> dict:
    """4 x 3 m room, 2.5 m walls, door + window, one sofa, floor polygon."""
    walls = [
        {
            "identifier": "W-south",
            "category": {"wall": {}},
            "confidence": {"high": {}},
            "transform": wall_transform([0.0, 1.25, -1.5], 0.0),
            "dimensions": [4.0, 2.5, 0.0],
            "parentIdentifier": None,
        },
        {
            "identifier": "W-north",
            "category": {"wall": {}},
            "confidence": {"high": {}},
            "transform": wall_transform([0.0, 1.25, 1.5], 0.0),
            "dimensions": [4.0, 2.5, 0.0],
            "parentIdentifier": None,
        },
        {
            "identifier": "W-west",
            "category": {"wall": {}},
            "confidence": {"medium": {}},
            "transform": wall_transform([-2.0, 1.25, 0.0], math.pi / 2),
            "dimensions": [3.0, 2.5, 0.0],
            "parentIdentifier": None,
        },
        {
            "identifier": "W-east",
            "category": {"wall": {}},
            "confidence": {"medium": {}},
            "transform": wall_transform([2.0, 1.25, 0.0], math.pi / 2),
            "dimensions": [3.0, 2.5, 0.0],
            "parentIdentifier": None,
        },
    ]
    doors = [
        {
            "identifier": "D1",
            "category": {"door": {"isOpen": False}},
            "confidence": {"high": {}},
            "transform": translation_transform([0.0, 1.0, -1.5]),
            "dimensions": [0.9, 2.0, 0.0],
            "parentIdentifier": "W-south",
        }
    ]
    windows = [
        {
            "identifier": "Win1",
            "category": {"window": {}},
            "confidence": {"medium": {}},
            "transform": translation_transform([0.0, 1.5, 1.5]),
            "dimensions": [1.2, 1.2, 0.0],
            "parentIdentifier": "W-north",
        }
    ]
    objects = [
        {
            "identifier": "O1",
            "category": {"sofa": {}},
            "confidence": {"medium": {}},
            "transform": translation_transform([-0.8, 0.4, 0.4]),
            "dimensions": [1.8, 0.8, 0.8],
        }
    ]
    floors = [
        {
            "identifier": "F1",
            "category": {"floor": {}},
            "confidence": {"high": {}},
            "transform": translation_transform([0.0, 0.0, 0.0]),
            "dimensions": [4.0, 0.1, 3.0],
            "polygonCorners": [
                [-2.0, 0.0, -1.5],
                [2.0, 0.0, -1.5],
                [2.0, 0.0, 1.5],
                [-2.0, 0.0, 1.5],
            ],
        }
    ]
    return {
        "version": 1,
        "walls": walls,
        "doors": doors,
        "windows": windows,
        "openings": [],
        "objects": objects,
        "floors": floors,
        "sections": [],
        "rooms": [],
    }


def make_house_zip(*, room_index: int = 0, room: dict | None = None, format_string: str = "house-capture/5", include_manifest: bool = True) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if include_manifest:
            archive.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": format_string,
                        "rooms": [{"index": room_index, "name": "Test Room"}],
                    }
                ),
            )
        archive.writestr(
            f"rooms/room-{room_index}.json",
            json.dumps(room if room is not None else room_payload()),
        )
        archive.writestr("photos/photos.json", "[]")
        archive.writestr("depth/frames.json", "[]")
        archive.writestr("mesh/room-0.ply", "ply\nformat ascii 1.0\n")
    return buffer.getvalue()


def make_house_project_zip(*, room_name: str = "Kitchen") -> bytes:
    """Real 3D Model Anything house-project layout: one zip wrapping a
    house.json + per-session folder with manifest/rooms/photos/depth/mesh."""

    session = "2026-12-16 14.07.31"
    base = f"{session}"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            f"{base}/house.json",
            json.dumps(
                {
                    "format": "house-project/1",
                    "name": "kitchen",
                    "rooms": [
                        {"id": "room-uuid", "name": room_name, "active": {"session": session, "index": 0}}
                    ],
                    "sessions": [{"id": session, "rooms": [0]}],
                }
            ),
        )
        archive.writestr(
            f"{base}/sessions/{session}/manifest.json",
            json.dumps(
                {
                    "format": "house-capture/5",
                    "session": session,
                    "rooms": [{"index": 0, "name": room_name, "file": "rooms/room-0.json"}],
                    "photoCount": 2,
                    "depthFrameCount": 1,
                }
            ),
        )
        archive.writestr(
            f"{base}/sessions/{session}/rooms/room-0.json",
            json.dumps(room_payload()),
        )
        archive.writestr(
            f"{base}/sessions/{session}/photos/photos.json",
            json.dumps([{"file": "photos/0000.jpg"}, {"file": "photos/0001.jpg"}]),
        )
        archive.writestr(
            f"{base}/sessions/{session}/depth/frames.json",
            json.dumps([{"file": "depth/0000.f16z"}]),
        )
        archive.writestr(
            f"{base}/sessions/{session}/mesh/room-0.ply",
            "ply\nformat ascii 1.0\n",
        )
    return buffer.getvalue()
