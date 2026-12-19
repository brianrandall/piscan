# SketchUp export for registered scans

For a map with `frames.map_source` equal to `point-lio-registered` or
`merged-registered`, the watcher and `export --mode auto` write one
file per map. Exterior scans get `<session>-ground.skp` and interiors get
`<session>-surface.skp`. The merge retains
its own registered coordinates. A project-level surface export selects only
these derived maps. The explicit command regenerates each file.

```bash
~/.venvs/piscan-mac/bin/piscan export --data-root app --project site_2026_12_18 --mode surface
```

Exterior maps use repeated circular arcs to distinguish likely trunks
from the surrounding surfaces. There is no selection step. The input is
the registered point cloud. Session scan type takes precedence over project
type. Unknown types use the surface path.

- Search 60 cm bands for local circle votes across multiple heights. Fit
  every 20 cm with overlapping three-band windows of 20 cm each. The robust
  fit discounts points away from the bark, penalizes solid-interior returns
  and checks coverage across 24 angular sectors. Require stronger evidence
  on short sections. The search radius range is 0.105 to 3 m.
- Smooth XY centres, fill short gaps and pool radius increases into a
  non-increasing taper. Simplify the fitted path within 12 mm of the smoothed
  samples. This is a mesh tolerance, independent of survey accuracy.
- Loft 32-sided rings with smooth sides and close both ends. Each
  `Tree T01`, `Tree T02` etc. is a separate group and tag. IDs are local
  to the exported map. The stats in exports/index.json include reduced
  ring data as [Z, X, Y, radius] in metres for each tag.
- Remove nearby triangles in the fitted height range. Hide `Scan context`
  to see trunks and grade. Hide `Ground` too for trunks alone. A scan without confident trunks keeps the grey surface.
  Both sides use the same grey material.

A circle completes unseen sides. Fitted sections can end above the ground
or below the crown. Missing arcs, forked stems,
poles, registration drift and dense foliage can cause misses or false fits.
Verify measurements in the field.

## Ground tag on exterior maps

The automatic export adds a single smoothed terrain sheet on its own
`Ground` tag when there is enough support. The original mapped surface
stays independently visible on `Scan context`, including its raw ground
patches. The model contains no route overlays or contour lines.

The estimator selects low returns in 42 cm cells, rejects isolated samples
and looks for a connected surface. If Point-LIO trajectories are available,
it estimates scanner height from nearby low returns and uses the path as
additional support. For a merged session it applies each recorded source
transform to the corresponding route. Stationary and poorly supported paths
are skipped. The algorithm penalizes sharp changes in slope on a nominal
1.25 m grid. It trims the perimeter near supported locations. Expect broad
slopes, with less detail at abrupt drops, retaining walls and steps.

Where the full lower ring is over terrain, an optional vertical extension
of up to 3.5 m carries its radius down to the low side of the slope plus
5 cm of overlap. Extensions are part of their tree groups and remain visible
when the Ground tag is off. The stats include extension lengths by tag,
ground triangle count, sample count, grid interval and scanner height
estimates. Existing observations are unchanged. Terrain near sparse returns
and at the outer edge is approximate. The algorithm assumes one ground
height per XY location and a roughly constant carry height on each walk.

## Scan context

The algorithm estimates local tangent planes near observations, connects
supported crossings and reduces triangles, preferring contractions within
flat patches. Holes and open arcs are expected. Local interpolation can
extend past a scan edge or bridge small gaps. Registration errors may show
up as duplicate or fuzzy surfaces. Check critical dimensions against the site.

The sampling step starts at 8 cm and increases for sparse or large maps.
The nominal budget is 71,000 faces and 15,000,000 bytes per file. An oversize
model gets up to two lower-budget retries before an error is reported.
The previous file stays in place if surface generation fails. Automatic
exports reuse a matching revision, source metadata, optional trajectory and frame file sizes and
timestamps, and output byte count. Increase SURFACE_REVISION in skp_export.py
after changing surface behaviour to invalidate the automatic cache.

The site build still creates fitted geometry for site.json and site.glb.
Registered SKPs use the underlying map independently of the CAD controls.
Use explicit `--mode site` on a selected session for the fitted CAD model,
or `--mode voxel` for the block model. Existing site and voxel files remain
available. Non-registered sessions keep the earlier automatic routing.

## Earlier voxel workflow

### SketchUp export (first pass)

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
