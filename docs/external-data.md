# External data: drone photogrammetry, photos, meshes and Gaussian splats

_Status: **reserved interface + roadmap** — documented and detected in the
inbox on 2026-12-17; no external-data reconstruction, registration UI or splat
renderer is implemented yet. LiDAR capture, Point-LIO/SLAM and hardware
validation remain the active priorities._

## Why this exists

The L2 gives reliable geometry and measurements. A drone or ground camera can
supply **photorealistic context** (textured surfaces, roofs, distant foliage,
orthophotos, terrain rasters) and Gaussian splats can supply immersive
walkthrough imagery. The goal is a shared project where measured LiDAR
geometry and imported visual layers can be toggled together for review and
eventual SketchUp/PyMuz design work — without confusing photographs with
measured geometry.

## Existing entry point (both interior and exterior)

The inbox is **project-level**, not scan-type-specific. `layout.ensure_inbox()`
creates `inbox/piscan/`, `inbox/3d-model-anything/`, `inbox/photos/` and
`inbox/other/` for every project (interior and exterior alike), and the Mac
web project page always shows the Inbox card. Files can be dropped into those
folders or uploaded from the browser; `scan_inbox` hashes them and records a
`cap_<sha12>` capture ID in `inbox/.imports.json`.

Recommended routing for external data:

| Input | Inbox folder | Inbox `detected_format` | Reserved dataset `kind` |
| --- | --- | --- | --- |
| Single camera image (JPG/PNG/HEIC/WebP) | `photos/` | `photo` | `photo-set` |
| Folder/ZIP of camera images (drone/ground) | `photos/` | `photo-set` | `photo-set` |
| OpenDroneMap project/output (`odm_texturing/`, `odm_orthophoto/`, `odm_dem/`, …) | `other/` | `opendronemap` | `photogrammetry` |
| COLMAP model (`cameras/images/points3D` `.bin`/`.txt`) | `other/` | `colmap` | `photogrammetry` |
| Point cloud (`.ply` without splat attributes, `.pcd`, `.e57`, `.las`, `.laz`) | `other/` | `point-cloud` | `point-cloud` |
| Textured/geometric mesh (`.glb`, `.gltf`, `.obj`, `.stl`, `.fbx`, `.usdz`, `.dae`) | `other/` | `mesh` | `mesh` |
| Gaussian splat (`.ply` with `f_dc_0`/`f_rest_0`, `.splat`, `.ksplat`, `.spz`, `.sog`) | `other/` | `gaussian-splat` | `gaussian-splat` |
| GeoTIFF orthophoto or DEM/DSM/DTM | `other/` or `photos/` (raw accepted now) | `photo` until a geospatial adapter exists | `orthophoto` / `elevation-model` (reserved) |

Current limits, stated honestly:

- Detection/labels exist; **only HouseCapture has a full importer/visualization
  adapter today**. External entries stay `queued` in the inbox registry after
  scanning; nothing is deleted or overwritten.
- The raw source is never modified. Original archives/folders remain in
  `inbox/` until promoted (hash-verified) to `raw/<capture_id>/`.
- No photogrammetry tool, camera-EXIF parser, GeoJSON/GeoTIFF reader, splat
  trainer or splat renderer is installed or invoked by piScan yet.

## Reserved layout and contract

Original data stays immutable in the existing raw store; derived or normalized
display data lives separately under that capture:

```text
projects/<project>/
  raw/<capture_id>/...                              original files, immutable
  processed/<capture_id>/external/dataset.json      piscan external-dataset/1 manifest
  processed/<capture_id>/external/registration.json optional project-frame transform
  processed/<capture_id>/external/assets/...        normalized viewable derivatives
```

The descriptor contract is
[`contracts/external-dataset.schema.json`](../contracts/external-dataset.schema.json)
(registered in `mac/piscan/contracts.py` as `external_dataset`, with a fixture
in `contracts/fixtures/external-dataset.sample.json`). Reserved path helpers and
the detected-format → kind map live in `mac/piscan/external_data.py`. A future
adapter writes no canonical LiDAR files; it promotes the inbox capture,
extracts/copies originals to raw, writes derived assets and a validated
descriptor, and records the capture as ready/failed in the registry.

Descriptor fields reserve the decisions every external source needs:

- `capture_id` / `dataset_id` / `title` / `description`
- `kind` — `photo-set`, `photogrammetry`, `point-cloud`, `mesh`,
  `gaussian-splat`, `orthophoto`, `elevation-model`
- `role` — `visualization` or `reference`
- `measurement_authority` — defaults to `none`; LiDAR stays authoritative for
  physical measurements and construction geometry. External data becomes
  usable as a measurement only through a future explicit review/promotion path,
  never silently.
- `source` — importer, tool/version and original files inside `raw/`
- `native_frame` — units, CRS, up axis, handedness, origin (local vs
  georeferenced) so registration is explicit rather than guessed
- `assets[]` — project-relative paths, formats, roles and byte sizes
- `registration` — `unregistered`/`registered`/`failed`, method, transform file
  and optional residual; a registered descriptor must carry a transform path

The registration transform is always **external native frame → shared project
frame** (Z-up, metres, same datum as `site.json` and `model/`). Unregistered
external datasets may be previewed in their native frame with a clear badge,
but are not overlaid with the LiDAR model and cannot be used for cross-dataset
measurements until registration is accepted. Each imported dataset is keyed
separately so UI layers can be toggled independently.

## Ingestion / processing boundaries (future adapters)

Keep the boundaries generic so each source is a separate local tool run:

1. **Photo set / EXIF + GPS** — preserve raw images; extract capture time,
   camera intrinsics/EXIF and GPS into sidecar metadata; never rewrite raw
   photos. An unposed photo set is a reference layer only until photogrammetry
   or registration places it.
2. **Photogrammetry** — evaluate OpenDroneMap as an external local CLI/container
   (AGPL/tool boundary, not linked into piScan) for orthophoto, DSM/DTM, point
   cloud and textured OBJ. Evaluate COLMAP + Brush as a local Apple-Silicon
   path for sparse/dense reconstruction and Gaussian-splat training; confirm
   license, Metal/WebGPU support and runtime first. All tools run locally and
   are pinned like the existing Point-LIO container; no cloud dependency.
3. **Display assets** — normalize to viewable derivatives without touching
   originals: GLB/OBJ (with `NORMAL`s or viewer normal fallback), PLY/LAS point
   cloud, GeoTIFF orthophoto/DEM, Gaussian splat (`.ply`/`.splat`/`.spz`).
   Proposed viewer support: Three.js layers for meshes/point clouds/orthophoto
   rasters/DEM surfaces; evaluate Spark (or another maintainable local
   WebGPU/WebGL splat renderer) alongside Three.js so splats share the same
   camera/transform toggles. Vendor/pin any renderer after license review.
4. **Registration / review** — match to the LiDAR datum via manual anchors,
   bounded ICP, or georeferencing using the declared CRS; store the accepted
   transform + residuals separately from raw data. Show provenance, registration
   state and source toggle per dataset. Reject silent edits to `site.json` or
   `model/`.
5. **Combination and handoff** — photorealistic visual layers plus measured
   LiDAR geometry feed future walkthroughs/exports; proposed SketchUp/PyMuz
   design geometry stays a separate, editable layer. Stale derived assets are
   flagged when source/registration changes.

## Roadmap (deferred behind LiDAR / site-visit work)

- **Reserved now (done):** project inbox works for interior and exterior;
  photo-set, ODM, COLMAP, mesh, point-cloud and splat detection; external
  dataset schema/fixture/helpers; architecture and routing documented.
- **Next, read-only external portal:** promote external inbox items to raw,
  write descriptor, show independent layer cards; render GLB/OBJ/PLY/GeoTIFF
  previews with registration status; no splat training or registration solver
  yet.
- **After real walking/LiDAR priorities:** implement EXIF/GPS extraction, ODM
  adapter, COLMAP+Brush experiment and Spark evaluation; add manual-anchor
  registration + residuals; add orthophoto/DEM support.
- **Then:** registered photorealistic walkthroughs and PyMuz/SketchUp handoff;
  measurement promotion only if explicitly reviewed.

Nothing in this rollout should add cloud services, public listeners, Pi OS
changes or heavy runtime dependencies on the Pi. Large external datasets are
processed on the Mac; raw originals are never deleted or overwritten.
