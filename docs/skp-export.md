# SketchUp export (first pass)

**Date:** 2026-12-10 · **Status:** works, and deliberately coarse.

`piscan export` writes a scan into a `.skp` using openSkp, next to the project
it came from:

```
projects/<slug>--<uuid8>/
  exports/
    <session>-voxel50.skp
    index.json            provenance: points, faces, voxel, bounds, units
```

```bash
piscan export --data-root ~/Dropbox/PROJECTS/piScan/app --project lio_map_indoor_full --voxel 0.5
piscan export --data-root ~/Dropbox/PROJECTS/piScan/app --session <folder> --voxel 1.0
```

## What it is

SketchUp has no point-cloud primitive, and a cloud is useless to draw over
because there is nothing to snap to. So the exporter:

1. reads the session's points (composing poses when the session declares
   `frames.point_frame: sensor`);
2. drops the far tail radially (0.1 % by default) so a few stray returns cannot
   stretch the model across the county;
3. bins points into cubes of `--voxel` metres;
4. turns every cube face with an empty neighbour into a quad, merging coplanar
   neighbours into the largest rectangle that fits;
5. writes those quads on one layer, one material, in inches.

Measured on the two vendor recordings:

| Export | Points | Cells | Faces | Size | Time |
| --- | --- | --- | --- | --- | --- |
| indoor full, 0.5 m | 2.13 M | 14 815 | 8 555 | 2.3 MB | 3 s |
| indoor full, 0.25 m | 2.13 M | 62 307 | 38 853 | 10.9 MB | 5 s |
| park full, 1.0 m | 3.32 M | — | 20 690 | 5.4 MB | 5 s |

## What it is not

**A block model, not a reconstruction.** Three honest limitations:

- **Quantised.** Surfaces land within one voxel of the data, so at 0.5 m a
  doorway is only resolved to ±0.5 m. Fine for orienting and tracing, useless
  for millimetre dimensions.
- **Stepped.** Lidar noise means a "flat" floor occupies two or three voxel
  layers, so the shell is stair-stepped rather than planar. Greedy merging
  therefore produces many small quads: 8 555 faces for a building floor, not 50.
- **Solid shell.** It follows the occupancy boundary, so it includes both sides
  of thin partitions and the ceiling — the indoor map totals ~6 500 m² of face
  area for a ~1 000 m² floor.

The unit test that pins this down is not decorative: an early version
transposed two axes in the mesher, which produced faces up to 65 m outside a
5 m tall scan. A symmetric cube test would have passed.

## Units

openSkp stores inches. The exporter multiplies metres by
`INCHES_PER_METRE = 1/0.0254`, and a test re-opens the file, reads the geometry
back in metres and checks a known 3 × 4 × 5 block, so a skipped or doubled
conversion cannot pass silently.

## What comes next

For geometry you can actually dimension, the surface has to be reconstructed
rather than voxelised:

1. **Mesh backend** (Poisson or similar) behind the same `voxel_surface`
   interface, so `piscan export` keeps its shape. Open3D installs on the Mac
   but currently needs `libusb` at import; a lighter mesher is worth trying
   first.
2. **Plane fitting** for architectural scans: floors and walls as real
   rectangles with real dimensions, which is what a block model is standing in
   for.
3. **Per-site output** rather than per-session, once multiple sessions of one
   site can be aligned (that is Multi-Mapcher's job).
