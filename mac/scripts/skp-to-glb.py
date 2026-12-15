#!/usr/bin/env python3
"""Convert a legacy SketchUp .skp to glTF (.glb) through openSkp.

Used to bring hand-built SketchUp layout models (the five-trees fixture) into
tools that read glTF. Only the legacy SketchUp 2013-2020 format can be read by
openSkp; newer files raise a clear error.

Usage::

    python3 mac/scripts/skp-to-glb.py IN.skp OUT.glb
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "mac"))


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2

    try:
        import numpy as np
        import openskp
        import trimesh
    except ImportError as exc:
        print(f"ERROR openskp and trimesh are required: {exc}", file=sys.stderr)
        return 2

    source = Path(args[0]).expanduser()
    target = Path(args[1]).expanduser()
    if not source.is_file():
        print(f"ERROR not found: {source}", file=sys.stderr)
        return 1

    try:
        scene = openskp.SkpFile(str(source)).build_scene()
    except Exception as exc:  # noqa: BLE001 - openSkp raises its own types
        print(f"ERROR cannot read {source.name}: {exc}", file=sys.stderr)
        return 1

    out = trimesh.Scene()
    count = 0
    for index, primitive in enumerate(scene.surface_primitives):
        positions = np.asarray(primitive.positions, dtype=np.float64).reshape(-1, 3)
        indices = np.asarray(primitive.indices, dtype=np.int64).reshape(-1)
        if len(indices) < 3:
            continue
        faces = indices[: (len(indices) // 3) * 3].reshape(-1, 3)
        name = str(primitive.geom_name or f"part_{index}")
        # The openSkp scene is already Y-up metres; keep it as glTF expects.
        out.add_geometry(
            trimesh.Trimesh(vertices=positions, faces=faces, process=False),
            geom_name=name,
            node_name=name,
        )
        count += 1

    if count == 0:
        print(f"ERROR no surface geometry in {source.name}", file=sys.stderr)
        return 1

    target.parent.mkdir(parents=True, exist_ok=True)
    out.export(str(target))
    print(f"{source.name}: {count} mesh(es) -> {target} ({target.stat().st_size / 1e3:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
