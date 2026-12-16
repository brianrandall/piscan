# Reconstruction: measurements in, geometry out

**Status:** trunk, ground and plane fitting work; the selection UI is next.

The scan is measurement data, not geometry. A leafy outdoor scan has three
million points and almost none of them belong in a drawing — what belongs is a
small number of solids, each carrying the evidence for its shape.

```
piscan reconstruct --data-root ~/Dropbox/PROJECTS/piScan/app --session <folder> \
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
| `fit_trunk` | 20 cm slices, RANSAC circle for the centre, **radial profile** per slice (16 angular bins, 75th percentile), centres and profiles smoothed across z, clamped taper above the measured zone | stops where foliage starts; a redwood buttress is captured, a leaning trunk still is not |
| `fit_ground` | **CSF** cloth-simulation ground classification (python `CSF`), then a heightfield from ground points only | 18 % of the park's cells had no ground return and are interpolated |
| `fit_planes` | RANSAC planes with in-plane extents, corners snapped to the plane | finds decks/walls/roofs; not furniture |

Cross-sections are **profiles, not circles**. A circle fit gives the centre, then
the radius is sampled in 16 angular bins around it and smoothed, so an elliptical
or buttressed stem lofts as what it is. Bands between rings are triangulated:
with a profile the four-point band is twisted, and openSkp refuses non-planar
faces. On a partial arc the centroid would be biased, so the centre refinement
only runs when at least 70 % of the ring is seen.

Measured on a synthetic ellipse (0.34 × 0.20 m): fitted eccentricity 1.50,
profile 0.213–0.318 m. A 45 % arc of a circle stays circular at 1.01.

`find_trunks` proposes candidates from dense, tight clusters in the 0.5–2.5 m
band, but on a leafy park it is suggestive rather than reliable: pointing
`--region` at a tree is the dependable path, and that is what the UI will ask
for. Automation comes after the fits are proven.

## Automatic generation (workflow)

Importing a session into the Mac project does **not** make geometry by itself:
`project.json` catalogs membership, and `site.json`/`site.glb` are derived.
For an exterior project the Mac now fills that gap automatically: after
`piscan watch`/`pull` catalogs an import it runs the same fit as
`piscan site build` when `site.json` is missing, and the web UI does the
equivalent when you first open an unfitted project. Refitted/observed sites
are never overwritten automatically. Pick/refit parameters in the Site model
card or with `--session`; one fit uses one session. Each site build also writes
the matching `.skp` from the same geometry and lists it under Exports.

Canopy meshes are emitted only where cells have real top-surface support;
sparse stray high returns and fitted bare-trunk columns do not invent
foliage. Dense bushy crowns are still welded into a single canopy blob.

## Exporting the site

```
piscan export --data-root ~/Dropbox/PROJECTS/piScan/app --project <project> --mode site \
  --trunk=-45.3,-9.0 --trunk=-54.3,-5.0 --platform-height 3.0
```

Layers: `Ground` (CSF terrain), `Canopy`, `Trunks`, `Trunks (inferred)`,
`Structures` (fitted planes) and `Scan` (hidden construction points, 20 000 by
default). Flags: `--no-canopy`, `--no-planes`, `--ground csf|lowest`,
`--points N`.

At a 1 m grid the park is 5 350 ground faces, 4 957 canopy faces, 12 trunks and
6 structures — 5.5 MB.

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
3. Tighten automatic trunk detection on a real bare-trunk scan — on this leafy
   park it still proposes 12+ candidates for what are mostly shrubs.
