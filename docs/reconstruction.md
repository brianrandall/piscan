# Reconstruction: measurements in, geometry out

**Status:** trunk, ground and plane fitting work; the selection UI is next.

The scan is measurement data, not geometry. A leafy outdoor scan has three
million points and almost none of them belong in a drawing — what belongs is a
small number of solids, each carrying the evidence for its shape.

```
piscan reconstruct --data-root ~/piScan-data --session <folder> \
  --region=-45.3,-9.0 --platform-height 3.0
```

```
trunk (-45.2, -9.0)  base z -0.97 m
  diameter at base      34 cm
  measured up to        1.43 m (12 slices)
  note: radius grows with height inside the measured zone — foliage or
        branches are probably included; trust the base, not the taper
  diameter at 3.00 m    41 cm (inferred)
```

## The rule: measured vs inferred

A slice is *measured* when a circle actually fits it (RANSAC, default 3 cm
tolerance, ≥30 % inliers, ≥15 % of the arc seen). The measured zone runs from
the ground up and stops after two consecutive failures — which is what happens
under foliage. Anything above that is **inferred** from a taper that is clamped
to be physically plausible and can never widen a trunk upward.

The exporter puts measured trunk faces on `Trunks` and inferred ones on
`Trunks (inferred)`, and `exports/index.json` records the slice count, base
diameter, measured top and the platform reading with its `measured` flag.

That is the point of the whole exercise: a model you can trust is one that says
which parts it measured.

## What the fittings do

| Fitter | Method | Honest limit |
| --- | --- | --- |
| `fit_trunk` | horizontal slices, RANSAC circle, robust taper | stops where foliage starts; above that it is a guess |
| `fit_ground` | lowest return per cell, gap fill, smoothing | 48 % of cells on the park scan were interpolated under canopy |
| `fit_planes` | RANSAC planes with in-plane extents | finds decks/walls/roofs; not furniture |

`find_trunks` proposes candidates from dense, tight clusters in the 0.5–2.5 m
band, but on a leafy park it is suggestive rather than reliable: pointing
`--region` at a tree is the dependable path, and that is what the UI will ask
for. Automation comes after the fits are proven.

## Exporting the site

```
piscan export --data-root ~/piScan-data --project <project> --mode site \
  --trunk=-45.3,-9.0 --trunk=-54.3,-5.0 --platform-height 3.0
```

Layers: `Ground`, `Canopy`, `Trunks`, `Trunks (inferred)`, and optionally
`Scan` (hidden construction points) with `--points N`. At a 1 m grid the park
costs 20 821 ground faces, 15 483 canopy faces and 452 trunk faces.

## Measured behaviour on the vendor park scan

- Registration is **not** the problem: a single frame's floor is 3.9 cm thick
  (median), the accumulated map's is 6.5 cm at the median and 17.5 cm at p90
  over a 196 m walk. Do not smooth a geometry problem away.
- Trunks are cleanly measured to **1.2–1.4 m** before foliage takes over;
  base diameters came out at 22–34 cm, and every fit flagged the foliage
  contamination it saw.
- The platform reading at 3 m is therefore reported as inferred, not measured.

## The operator answers one question, once

There is no selection UI. When a project is created, the dialog asks
**Exterior** or **Interior** and the answer is stored in the session metadata,
so it travels with the scan to the Mac. `piscan export` reads it and picks the
path — exterior → site model with automatic trunk detection, interior → block
model until plane fitting replaces it. A scan started inside a project inherits
its type.

## Next

1. Platform-height scoring: fit quality judged where the hardware attaches.
2. Interior plane export (walls/floors as real rectangles).
3. Tighten automatic trunk detection on a real bare-trunk scan.
