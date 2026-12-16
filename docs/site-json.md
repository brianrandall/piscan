# site.json — the structured site

**One file that describes the site. Every tool downstream reads it; none of them
refits anything.**

Written by `piscan site build` into the project folder, beside `project.json`
(which is the catalog: membership and revision). `site.json` is the geometry.
For exterior projects, a missing site is also generated automatically after
Mac import/catalog (`piscan watch`/`pull`) and when first opened in the web
app; an existing file is never overwritten. One fit uses one session (existing
site session → project anchor → largest raw payload); combining multiple
stationary captures is future registration work.

```bash
piscan site build --data-root ~/Dropbox/PROJECTS/piScan/app --project <slug> --platform-height 3
piscan site show  --data-root ~/Dropbox/PROJECTS/piScan/app --project <slug>     # human summary
piscan site show  --data-root ~/Dropbox/PROJECTS/piScan/app --project <slug> --json
```

Outputs `site.json` (47 KB for the whole park) and `site.glb` — the same
geometry, one named mesh per layer: Ground, Canopy, Trunks, Structures.

## What it contains

| Section | Why it is there |
| --- | --- |
| `ground` | method (csf/lowest), resolution, faces, **interpolated share**, z range |
| `trees[]` | centre, ground z, **measured_top_z**, base diameter, eccentricity, `profile.slices[].radii`, `platform {height, radius, measured}`, notes |
| `structures[]` | plane normal/offset, inliers, residual, four corners |
| `canopy` | included or not, resolution, faces, max z |
| `sessions[]` | which capture this came from |
| `fitting` | parameters used for this fit (`max_trunks`, `max_eccentricity`, `max_height_m`, `max_base_radius_m`, `trim`, `platform_height_m`, `include_canopy`, `include_planes`, `ground_method`, `canopy_min_m`); lets the web UI reproduce/refine a build |
| `exports` | the `.glb` and the matching `.skp` (written from the same `SiteBuild` faces and recorded in `exports/index.json`) |

The key design rule: **a tool with no knowledge of us can rebuild the solids.**
Trunk cross-sections are carried as per-slice radial profiles (16 bins), not as
a mesh, so anything can loft the same stem. And everything inferred says so —
`platform.measured: false`, `ground.interpolated: 0.18` — so a downstream tool
never mistakes a guess for a measurement.

Schema: `contracts/site-geometry.schema.json` (draft 2020-12,
`additionalProperties: false`). `piscan site build` validates before writing.

## Downstream trial: Sculta (dropped from pipeline)

**Dropped by user decision (2026-12-15).** The Mac web app viewer plus
openSkp `.skp` export from the same shared model is the path; Sculta is not an
intermediary. This trial is kept as historical reference only.

`wrong-nebula/sculta` 0.4.6 (GPL-3.0, pure Rust). Built natively in 41 s
(`cargo build --release`, 3.1 MB binary) because the npm/WASM sandbox disables
filesystem import.

| Check | Result |
| --- | --- |
| Import `site.glb` (24 k triangles) | **21 ms**, 14 397 verts, 530 components |
| Render 4 views, export GLB | works; PNG in ~150 KB |
| Strict mode (`--strict`) | rejects: our site is *open surfaces*, not solids |
| Non-strict (`--no-strict`) | imports; warns "use `\| solidify(t)` to give it thickness" |
| Axis handling | needs `load("site.glb", yup=false)` — our GLB is Z-up |
| Authoring | a 0.15 m post with a 0.3 m saddle cut placed `\| on(trunk)`: watertight, 32 faces, **1.15 ms** |

Two findings worth keeping:

- **The first GLB was 9 593 disconnected islands.** Per-cell quads sit at
  different heights, so no corner is shared. Fixed by sampling the heightfield at
  *nodes* and welding by coordinate: 530 components now. The remainder are the
  four layers, trunk solids and ground holes — expected.
- **Site geometry is a reference surface, not a solid.** That is correct for
  terrain and canopy; Sculta can solidify it if it needs a boolean operand.

## Framing test

`mac/scripts/skp-to-glb.py` converts the hand-built `avi_redwood_five_trees.skp`
(2 880 verts) to `five-trees.glb` (42 KB, 5 named meshes). Sculta imports it in
strict mode: **watertight, 960 verts / 1 900 faces, size 8.79 × 6.36 × 9.14 m,
no warnings**.

`mac/scripts/sculta-frame-demo.py site.json > framing.pipe` then emits a
Sculta-Pipe script from the site document, taking every dimension from `site.json`:
trunk radius at the platform (0.51 m), platform height (3.0 m), ground z, tree
centre. It builds:

| Part | Result |
| --- | --- |
| trunk | cylinder at the measured platform radius; watertight, 50 faces |
| post | 0.20 m timber with a cylindrical saddle notch; watertight, 24 faces |
| beam | 0.20 × 0.18 m, notched to clear the trunk; watertight, 40 faces |
| rafter | 0.12 × 0.18 m at 28°, with a birdsmouth cut; watertight, 28 faces |

Sculta's `--critique` then reports `beam <-> rafter: parts volumetrically
interpenetrate` — the birdsmouth is rough, and the geometry check catches it.

## Next

1. Keep openSkp for the field `.skp` model; the web viewer and SKP exporter
   both derive from the shared model.
2. Use the site document as the input to framing: a real generator takes the
   per-slice profile, not just the platform radius.
