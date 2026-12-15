from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "mac" / "scripts" / "skp-to-glb.py"


def test_converts_a_skp_to_glb(tmp_path: Path) -> None:
    openskp = pytest.importorskip("openskp")
    trimesh = pytest.importorskip("trimesh")

    source = tmp_path / "cube.skp"
    builder = openskp.create()
    material = builder.add_material("m", [200, 120, 80], 1.0)
    layer = builder.add_layer("L")
    h = 0.5 * openskp.INCHES_PER_METRE if hasattr(openskp, "INCHES_PER_METRE") else 19.685
    corners = [
        (-h, -h, -h), (h, -h, -h), (h, h, -h), (-h, h, -h),
        (-h, -h, h), (h, -h, h), (h, h, h), (-h, h, h),
    ]
    for face in [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]:
        builder.add_face([corners[i] for i in face], material=material, layer=layer)
    builder.save(str(source))

    target = tmp_path / "cube.glb"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(source), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert target.is_file()

    scene = trimesh.load(str(target))
    assert len(scene.geometry) >= 1
    mesh = next(iter(scene.geometry.values()))
    assert len(mesh.faces) > 0
    span = mesh.bounds[1] - mesh.bounds[0]
    assert all(abs(float(v) - 1.0) < 0.05 for v in span), span
