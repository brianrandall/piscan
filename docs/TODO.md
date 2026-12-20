# piScan master to-do list

_Updated 2026-12-15._ Single running list for the Pi appliance, Mac project
backend and Mac-hosted web app. Keep it honest: mark an item **done** only with
a check (tested on real data or a named fixture), and keep tested / simulated /
untested labels in the status docs.

## Roles (settled)

- **Pi UI stays in place** as the capture appliance UI: start / stop / new scan
  / add to existing scan. Eventually it runs on a small touchscreen attached to
  the Pi; until a real screen exists it remains usable as a web page on the iPad.
- **Mac web app is the ecosystem main UI** (working name piScan Studio):
  project browser, viewer shell, 3D/2D workspaces, measurements/corrections,
  registration review and exports. It is Mac-hosted and localhost-only by
  default; no app hosting on the Pi. The Pi keeps its current always-on
  cumulative preview.
- **Capture source is not a workspace restriction.** Both Pi/L2 and 3D Model
  Anything can supply interiors or exteriors, and overlapping coverage is
  useful. Workspaces are Overview/combined, Exterior/site, Interior/building,
  Registration/review, Exports — separated by workspace/object/layer, not by
  capture device, with context-specific tools hidden elsewhere.
- **All views and exports come from one canonical project model** (metres
  internally, explicit axis/handedness, stable object IDs, provenance and edit
  history). Three.js 3D, 2D plans/elevations/sections and exports are derived
  views, not independent redraws. Preserve raw captures untouched; distinguish
  observed / fitted / inferred / manually verified.

## Done (recent foundations)

- [x] Mac data root at `~/Dropbox/PROJECTS/piScan/app` (git-ignored); local
  reference PDFs live in git-ignored `PDF_instructions/`.
- [x] Every project folder has `inbox/` with source subfolders
  `piscan/`, `3d-model-anything/`, `photos/` (created by catalog/import/migrate;
  existing Mac projects updated).
- [x] Existing indoor demo projects (`l2_sample_indoor_unitree`,
  `lio_map_indoor_point_lio`, `lio_map_indoor_full_point_lio`) classified
  `interior`; `piscan catalog --set-type PROJECT=TYPE` backfills the Mac-owned
  `project.json` without touching sealed session metadata.
- [x] **Mac web app slice 1:** `piscan serve --data-root app [--port 5199]`
  (stdlib server, binds 127.0.0.1 only); offline UI under `mac/piscan/ui/`
  with vendored three.js 0.169.0; `GET /api/health`, `/api/projects`,
  `/api/projects/<folder>`, session `points` preview reusing the
  `piscan_pi.points` binary codec. UI: project list/filter, project detail
  (sessions, site model + tree summary with measured/inferred platform flags,
  inbox entries, exports), Three.js point-cloud preview with truthful
  world-frame / registered / unregistered badges. Read-only; tests in
  `mac/tests/test_web.py`, live smoke check done.
- [x] Exterior pipeline: Pi capture (synthetic/replay verified; live L2
  untested), Mac import/catalog, Point-LIO maps, trunk profiles, CSF terrain,
  `site.json` + `site.glb`, openSkp export (web viewer + SKP export is the
  chosen path; Sculta intermediary dropped).
- [x] Interior is **not** 3D Model Anything-only: existing indoor L2 / LIO
  demo data is classified interior; the project `inbox/` accepts other sources.

## Proposed timeline (from the architecture handoff)

Use the handoff's six phases as gates; do not rewrite working interfaces.

1. **Phase 01 · Audit + protect (largely done).** Existing Pi capture, transfer,
   catalog, reconstruction and export audited; review findings recorded in
   `docs/deferred-review-findings.md` (deferred until L2 attached); test
   baseline green. Keep preserving existing Pi workflow.
2. **Phase 02 · Project foundation (in progress).** Keep current project
   directory as the organizing unit and extend compatibly: inbox subfolders,
   browser/folder upload + dropped-file scan + registry with capture IDs/
   content hashes/detected source-version/import status (done); immutable
   `raw/<capture_id>/` promotion with hash re-verification and duplicate
   preservation (done, first pass); canonical `model/scene.json`,
   `transforms.json`, `measurements.json` schemas + validation (done, first
   pass). Remaining: registry schema migration/validation, editable
   corrections with edit history, promotion/import UI refinements. No raw
   data moves except hash-verified atomic move into the raw store.
3. **Phase 03 · HouseCapture / 3D Model Anything importer (first pass done,
   synthetic-verified).** Single-room `house-capture/N` bundles are promoted,
   safely extracted to `processed/<capture_id>/bundle/`, parsed for RoomPlan
   walls/openings/floor/furniture, and written to canonical `model/` files;
   Capture card lists rooms/assets and the 3D model tab renders the room.
   **Real single-room iPad export tested (2026-12-16):** `house-project/1`/
   `house-capture/5` kitchen bundle imported to model/scene.json (3 walls, 4
   openings, 13 objects, 14.59 m²) and rendered in 3D/2D; nested session
   layout + manifest detection fixed. Still untested: multi-room bundles,
   photos/depth display, generic inbox adapters for L2 interior and other point-cloud/mesh exports remain
   — 3D Model Anything is one source, not the definition of interiors.
4. **Phase 04 · Companion viewer workspaces (slice 1 done, expand next).**
   Project browser + Three.js viewer with layer controls, provenance and
   registration status (read-only slice done). Next: canonical project model
   feeding workspace views — Exterior/site 2D plan with toggleable trunk
   dimensions, Interior/building dimensioned floor plans/elevations, room/
   level selectors, scan overlay, measurement/correction tools with edit
   history, save/reopen. Tree-specific controls only in exterior/site when
   trunk geometry exists.
5. **Phase 05 · Registration + site tools.** Reference-point registration
   (≥3 non-collinear 3D correspondences) with manual selection/review,
   residuals and rejection of dubious fits; shared tracking transforms for
   same-session rooms; unregistered captures viewable but cross-capture
   measurements invalid until accepted. Exterior trunk section tool: elevation
   slider/entry with explicit datum, 2D slice + optional 3D clipping plane,
   profiles/centres/taper/lean, center-to-center spacing and minimum
   bark-to-bark clearance, exported section with datum/elevation/measurements.
   Trunk profiles measured, not assumed cylinders; unknown when data is
   insufficient; no default extrapolation.
6. **Phase 06 · Exports + interoperability.** Generate SKP via openSkp,
   printable 2D PDFs/DXF where feasible, Three.js/GLB presentation, and PyMuz
   existing-condition geometry/measurements from the same model revision;
   mark stale exports after edits. Verify dimensions/transforms across
   outputs; optional private Tailscale Serve HTTPS on the Mac (no public
   Funnel/cloud dependency).

### Settled decisions

- **Sculta is not in the pipeline.** Dropped by user decision (2026-12-15): the
  Mac web app viewer plus a Three.js-driven openSkp `.skp` exporter from the
  shared model is all the pipeline needs; Sculta is not an intermediary. The
  old trial and script remain historical only.

## Pi-native studio UI + touchscreen kiosk (2026-12-17, tested)

- [x] Shared Mac web UI served natively on Pi loopback `5199` (`piscan-web.service`,
  `piscan_pi.studio`) over a read-only Mac-published project mirror; Mac
  `com.piscan.publish` LaunchAgent syncs every 10 s over existing SSH/rsync.
- [x] 1024x600 touchscreen kiosk: XDG autostart `piscan-kiosk.desktop`, desktop
  launcher `piscan.desktop`, responsive CSS; compact `Capture` iframe + `⌂ Desktop`
  dock. Loopback-only `/api/kiosk/desktop` closes Chromium to labwc desktop;
  reopen from desktop icon; reboot verified. Read-only mirror rejects mutations.
- [x] Multi-touch (5-point hardware verified) + built-in touch keyboard:
  labwc mouse-emulation disabled / output mapped to HDMI-A-2; Chromium
  `--touch-events=enabled`; explicit touch handlers for pan/pinch; custom
  HTML keyboard for inputs in both studio and capture UIs (mounted in open
  modal dialogs; verified with Pi CDP touch injection on 2026-12-18).
- [x] Touchscreen usability: big `-10/-1/+1/+10` frame-step buttons replace
  the raw-frame slider; large ▲/▼ scroll rails on session/project/studio project
  lists; larger touch cards/buttons.
- [ ] Tailscale Serve `/` switch from Pi capture UI `8787` to studio `5199`;
  bidirectional action queue for Pi-side uploads/import/refits/section exports;
  integrated capture controls instead of iframe; prune mirror raw payloads/SSD.
  See `docs/pi-studio-kiosk.md`.

## External / companion data (drone photogrammetry, splats, orthophotos/DEM)

Architecture and reserved interfaces: `docs/external-data.md`. Priority rule:
**LiDAR remains primary for measurements/construction geometry**; external data
is a separately toggleable visualization/reference layer. Do not divert from
LiDAR capture, SLAM or hardware validation for these.

- [x] **Project inbox exists for both interior and exterior** (`inbox/photos/`,
  `inbox/other/`, `piscan/`, `3d-model-anything/`); verified on real interior
  and exterior projects. Inbox copies are never overwritten/deleted; raw store
  remains immutable.
- [x] **Reserved detection/manifest interface (2026-12-17, tested):**
  `contracts/external-dataset.schema.json` (`external_dataset`, fixture),
  `mac/piscan/external_data.py` reserved paths/kind map; inbox detects
  `photo-set`, `opendronemap`, `colmap`, `mesh` (incl. USDZ/FBX/DAE),
  `point-cloud`, `gaussian-splat` (`.splat/.ksplat/.spz/.sog` and PLY with
  `f_dc_0`/`f_rest_0` attributes) and preserves raw source. UI source labels
  mention drone photos and photogrammetry/splat/mesh/DEM. Detection only —
  no external importer or viewer exists yet.
- [ ] External dataset portal: promote queued external captures to raw, write
  validated `external/dataset.json`, read-only independently toggleable layer
  cards in the Mac UI; LiDAR model untouched.
- [ ] EXIF/GPS photo sidecars and geospatial GeoTIFF (orthophoto vs DEM/DSM/DTM)
  detection/adapter; original bytes retained.
- [ ] Evaluate/pin local Apple-Silicon toolchain after LiDAR priorities:
  OpenDroneMap (external CLI/container), COLMAP + Brush, and Spark (or another
  vendored splat renderer) for Three.js-compatible display; license/GPU checks
  first; no cloud dependency.
- [ ] Registration/review: manual anchors, bounded ICP or CRS georeference from
  native frame to shared project Z-up metres; persist transform + residuals;
  unregistered layers preview separately and never enter LiDAR measurements.
- [ ] Photorealistic combined walkthroughs/export alongside proposed
  SketchUp/PyMuz geometry, stale-derivative tracking and explicit measurement
  promotion only if reviewed.

## Master checklist

### Mac web app (ecosystem main UI)

- [x] App skeleton: `piscan serve`, localhost-only stdlib server, static
  offline UI, reads the data root `app/`, vendored three.js.
- [x] Project browser: list all projects with type, sessions, inbox entries
  by source folder, exports and `site.json` status.
- [x] Read-only project detail: sessions table, site ground/canopy/tree
  summary, inbox and exports lists.
- [x] Viewer modes per project: **Point cloud** (raw selected session sample,
  Three.js points; truthful world-frame / registered / unregistered state) and
  **3D model** (Three.js meshes from `site.glb` via GLTFLoader, Z-up corrected
  from glTF Y-up, layer toggles Ground/Canopy/Trunks/Structures). Legacy
  vendor-bag sessions missing `frames.point_frame` are detected by decoder as
  sensor-frame instead of mislabelled world-frame; unposed ones say
  "unregistered preview — sensor frames stacked at origin".
- [x] **Point-cloud frame inspection:** sensor-frame sessions with >1 raw
  revolution show a Raw frame slider + All frames button; each frame is one
  raw sensor revolution (`?frame=N` sample_frame), badge reports single
  revolution vs stacked/registered; opening a project prefers a registered
  map session (`map_source`) when present.
- [x] Inbox upload/list: source select, multi-file browser upload, Scan
  dropped button, per-entry status/format/capture-ID/error display.
- [ ] Inbox importer portal: turn queued HouseCapture/piScan/photo bundles
  into visible rooms/assets and canonical project captures (Phase 03).
- [ ] Workspace shell: Overview/combined, Exterior/site, Interior/building,
  Registration/review, Exports. Layer/visibility controls, selection/inspect,
  provenance, edit history, save/reopen. (Project browser, point-cloud /
  3D-model / exterior 2D site-plan tabs exist; views are not yet tied to a
  canonical editable model revision.)
- [x] **Exterior/site 2D plan (first pass):** `GET /api/projects/<folder>/site`
  returns `site.json`; UI tab renders an SVG site plan with scale bar, north,
  tree profile polygons (lowest measured slice), IDs, **toggleable trunk
  dimensions** panel (base Ø, measured top, platform height/r + measured vs
  inferred, profile z) and optional fitted-plane overlay.
- [x] **Trunk section elevation tool (first pass):** in 2D site plan choose
  datum (project z or any tree base) + elevation slider or imperial numeric
  entry (ft-in to 1/16"), see horizontal section per tree: measured slice vs
  interpolated between slices vs no data (never extrapolated), equivalent /
  major / minor Ø, centre, coverage/inliers; select two trees for
  centre-to-centre spacing and minimum bark-to-bark clearance; optional
  translucent section plane in the 3D model (syncs with slider).
- [x] **Taper / lean / centre drift + section export:** per-tree profile panel
  lists every measured slice (z, eq Ø, centre drift, coverage) and summarises
  measured span, bottom→top eq Ø + taper, total centre drift and bearing from
  +Y; `Export section` POSTs the chosen section to
  `exports/sections/section-<datum>-<z>-<stamp>.json` with datum, project/
  relative elevation, per-tree status/geometry (inches) + measurements and
  spacing/clearance, listed in Exports (duplicate names refuse overwrite).
- [ ] Trunk section refinement: configurable elevation band fit,
  structure/proposed-floor relationships, optional geometry clipping at the
  section plane, and printable/DXF section geometry alongside the JSON.
- [ ] Interior/building dimensioned floor plans/elevations with room/level
  selection derived from the canonical model; generic sections/elevations
  reusable across workspaces; tree controls only in exterior/site context.
- [ ] Single processing path for exports: choose scope/layers/units/detail;
  `export skp`, `export glb`, 2D PDF/DXF, Three.js presentation and PyMuz
  handoff all generated from the same reviewed geometry/model revision;
  exports marked stale after edits.
- [x] **Site build also exports SKP from the shared geometry:** automatic
  site build, web refit, `piscan site build` and LIO site output write
  `exports/<session>-site<grid>.skp` from the same `SiteBuild` faces and
  record it in `exports/index.json` + `site.json.exports.skp`; Exports card
  lists it. Canopy detection now requires top-surface support and excludes
  fitted trunk columns, so sparse noise/bare trunks do not create phantom
  canopy (dense bushy crowns still weld into a blob). Real-canopy tuning
  remains a field check.
- [x] **Auto-generated site models for exterior projects:** `piscan watch`/
  `pull` auto-builds missing `site.json`/`site.glb` after catalog; opening an
  exterior project in the web UI auto-builds it if absent. Session selection
  is deterministic (existing site session → project anchor → largest raw).
  Existing sites are never overwritten. Interior/unset projects and
  multi-session fusion/stitching remain separate work (one selected session
  per site fit).
- [x] **Redwood fitting controls in the web app:** the Site model card posts
  `POST /api/projects/<folder>/site/build` to refit `site.json`/`site.glb`
  with max trunks, max eccentricity, max height, max base radius, ground grid,
  platform height, canopy min, trim quantile, canopy/structure toggles and
  ground method. Length inputs accept/display imperial feet-inches to 1/16"
  (API stays metric); `site.json.fitting` records the parameters; validated
  schema and HTTP tests plus headless-Chrome form render.
- [x] **Imperial display in the web app:** every visible length/coordinate is
  shown as feet-inches rounded to the nearest 1/16" (formatFraction reduces
  fractions; negatives signed), including site tree table, plan labels,
  scale bar, grid/voxel sizes and hints. Stored model/API remain metres per
  contract; conversion happens at the display boundary only.
- [ ] Plan-scale and measurement tools with snapping (imperial display).
- [ ] Optional private Mac access over Tailscale Serve HTTPS; localhost/LAN
  only by default, no public Funnel. PWA/offline cached processed project view
  only if useful later.

### Canonical project foundation

- [ ] Compatible extended project storage while keeping existing
  `projects/<slug>--<uuid8>/{project.json, scans/, exports/}` working:
  source inbox folders (done), capture registry / immutable raw capture store,
  processed outputs, canonical `model/scene.json`, `model/transforms.json`,
  `model/measurements.json`, export destinations. No raw-data moves without
  explicit migration + verification.
- [x] **Inbox ingestion first pass:** upload via browser or drop in
  `inbox/<source>/` (`piscan`, `3d-model-anything`, `photos`, `other`);
  streaming upload (no overwrite, hidden temp, 8 GB cap); `Scan dropped`
  hashes/registers filesystem drops; Mac-owned `inbox/.imports.json` registry
  records capture ID (`cap_<sha12>`), sha256, bytes, detected format/version
  from metadata/archive inspection (HouseCapture, piScan session, RoomPlan
  JSON, photo, point cloud, mesh, other), duplicate content flags, and status
  (`unregistered` → `queued`, or `failed` with actionable error); archive path
  traversal rejected. UI lists states and errors.
- [x] **Capture promotion / immutable raw store:** hash-verified atomic move
  from inbox into `raw/<capture_id>/` (duplicates under `raw/<capture_id>/
  duplicates/...`, never deleted); state `queued → processing → ready/failed`;
  failures keep raw bytes; explicit re-import retry for promoted failures.
- [x] **Canonical model contracts first pass:** `contracts/scene.schema.json`,
  `transforms.schema.json`, `measurements.schema.json` registered in
  `contracts.py`; importer validates documents before writing atomically.
- [ ] Capture registry schema + migration/versioning, editable model
  corrections with edit history and stale-export tracking, processing of
  piScan/photos/generic inbox sources.
- [ ] Versioned JSON schemas + fixture tests for Project/Capture/Transform/
  Object-surface/Measurement; stable object IDs, geometry method, quality,
  edit history, confidence/coverage, verification state; coordinate convention
  and explicit conversions.
- [ ] Inbox source/version detection from metadata (not filenames); archive
  validation (path traversal, size, structure); stage complete uploads before
  promotion.

### Interior sources + companion

- [ ] Conventions decision after inspecting `site.json`, openSkp and PyMuz;
  interior schema lives separately unless exterior schema genuinely fits.
- [x] **3D Model Anything (`house-capture/5`) single-room importer first pass:**
  bundle ZIP/folder -> raw store -> safe extract to processed -> RoomPlan
  walls/doors/windows/openings/floors/object boxes -> canonical `scene.json`
  (Z-up metres, provenance/geometry method/confidence), `transforms.json`
  (native Y-up → project Z-up rigid transform, first-capture room alignment)
  and `measurements.json` (wall length/height, opening width/height/sill,
  floor area). Original assets kept; room index/name preserved; extra rooms
  listed as unplaced; optional missing floor polygon labelled inferred.
  Schema-validated against synthetic 4×3 m fixture; **untested on a real iPad
  export**; multi-room placement/registration refused for now.
- [x] **Interior 3D viewer:** `GET /api/projects/<folder>/model`; 3D model tab
  renders canonical interior scene (floor, walls, openings, furniture boxes
  with layer toggles) in Three.js; Captures card shows rooms/assets/status.
- [x] **Interior 2D floor plan (first pass):** `GET /api/projects/<folder>/
  measurements`; 2D plan tab renders canonical `model/scene.json` floors,
  walls, openings (door/window/opening colours) and furniture bounds with
  imperial wall/opening dimensions to 1/16", scale bar, room schedule legend
  (wall length/height, opening width/height/sill, furniture W×D×H), geometry
  method + confidence and an explicit `unverified — field-check before
  construction` note; Dimensions toggle hides/shows dimensions + legend.
  Verified headless Chrome on synthetic room.
- [ ] Interior scan overlay/photos depth assets serving, editable wall/opening
  geometry with per-field provenance and edit history, saved corrections and
  stale export tracking.
- [ ] Refinement workflow: use Wes Bos's `scan-to-threejs` agent workflow on
  the real bundle after basic import works, with matched-camera evidence.
- [ ] Prove scale/orientation on one tape-checkable real room: wall length,
  door opening, ceiling height across plan, 3D and SketchUp; report actual
  discrepancies and scan gaps.
- [ ] Two connected rooms: reuse upstream placement transforms where present;
  flag separate visits with unresolved placement for review.
- [ ] Other interior sources: L2 interior sessions from Pi, generic inbox
  point-cloud/mesh exports, same editable model handoff where they fit.
- [ ] Narrow handoff to ingest reviewed interior geometry into the project
  master model alongside exterior site data.

### Exterior / L2 next steps

- [x] **Repeatable Mac path from native Pi packet log → offline registration →
  site model (synthetic-tested; real L2 pending):** `mac/lio/` pins Point-LIO
  (commit `18ed5976…`, external Docker container, GPL-2.0), converts
  `raw/packets.bin` to a ROS1 bag preserving native timestamps / full-rate
  IMU / per-point timing / calibration, runs Point-LIO, writes full-quaternion
  trajectory + map + quality report, creates a derived registered session
  (source capture untouched) and feeds site reconstruction (`piscan lio
  reconstruct`, optional `--skp`). Docker synthetic smoke test tracks 2 m
  motion end to end; real hardware capture still required.
- [ ] Physical L2 field test once connected: decode correctness, timestamps/IMU
  sync, full-rate capture, registration drift, trunk/terrain geometry, openSkp
  measured in SketchUp.
- [ ] Site/export consistency: deterministic session selection for
  `site build --project`; SKP and GLB consume the same `site.json` geometry,
  origin and tree IDs instead of separate fits. SKP site export surface still
  grid-based (use `--grid 0.5` for finer detail); consider smoothing/cleanup
  pass or export straight from site.glb with shared tree IDs.
- [ ] Interior plane export for L2 interior scans if it complements the
  canonical interior model.
- [x] **Trunk detection tuning first pass:** `find_trunks` gained
  `max_eccentricity` (default 2.0) to reject foliage/partial candidates,
  `--max-trunks` default raised to 60 (`site build`, `export`, `find_trunks`),
  `--max-eccentricity` exposed on `piscan site build`; terrain-like fitted
  planes filtered from Structures (`filter_structure_planes`: huge/near-ground
  horizontal planes dropped). Park site rebuilt from 8 capped trees to 27
  candidates / 0 structures, and `site100.skp` regenerated (27 detected,
  26 solids). Still leafy-park ambiguous — validate on a real bare redwood.
- [ ] Platform-height scoring; refine trunk detection on a real bare-trunk
  redwood scan (leafy park candidates still include saplings/foliage).
- [ ] Deferred review bugs until L2 attached — `docs/deferred-review-findings.md`
  (capture finalize deletes staged data, transport quarantine, replay
  `point_frame`/`--repeat`, redwood limits/measured labels, clean-install
  deps). Not fixed yet; re-check before fixing.

### Blocked / awaiting real input

- [ ] Real L2 sensor connected: UDP decode, IMU/timestamp sync, full-rate
  capture, Point-LIO on real data, field accuracy.
- [ ] First real HouseCapture bundle in a project inbox + tape-measured room.
- [x] First real exterior L2 capture with trees (2026-12-16, stationary
  single-view front house): imported/registered/site+SKP built; 75,099 map
  points; fixed black site 3D rendering (missing GLB normals). Initial
  trunk fit found only 1 of 5 foreground redwoods because the 3 m fit box
  swallowed neighbours; tight-radius adaptive fit + wide-blob rejection now
  finds all 5 trunks (base Ø 0.46–1.04 m, measured tops 6.2–12.1 m), 155
  canopy faces, 236 ground faces, 6 structure planes. [ ] Needs
  panned/walked multi-view capture, canopy smoothing, structure-plane
  outlier filtering and field tape check; real bare-trunk validation open.

- [x] First multi-walk site scan (`avi_th1`, 10.14M raw points, 3 walks):
  batch-import grouping bug fixed; dense-scan adaptive Point-LIO playback;
  3 maps merged and exterior site/GLB/4 SKPs rebuilt; power/thermal clean.
  [ ] Verify walk 2 Z behavior and loop/merge drift in the field.
- [x] Merged map is the default fitted-site source (`site.json`, 2D plan,
  `site.glb`, linked site SKP); auto-refit preserves existing `fitting`
  parameters and skips when current. Old legacy site SKPs remain on disk.
- [x] Automatic SKP exports per project for every `point-lio-registered` and
  `merged-registered` session (`auto_export_registered`, watcher listener),
  skipping unchanged files, recording `exports/index.json`; walk project has
  three SKPs (two LIO + merged).
- [x] Auto-generated **Merged scans** derived session for projects with 2+
  Point-LIO registered maps (`mac/piscan/merge.py`): FFT/3D map registration,
  overlap quality report, auto-refresh after new registrations/watcher polls,
  Mac+Pi UI row; walking pair merged to 647,428 points. [ ] Loop closure/global
  adjustment, merged-cloud site refit/exports, multi-room registration open.

## Reference

- Status: `docs/status-mac.md`, `docs/status-pi.md`
- Review findings (deferred): `docs/deferred-review-findings.md`
- External companion data architecture: `docs/external-data.md`
- Site document: `docs/site-json.md`; reconstruction: `docs/reconstruction.md`
- Transfer: `docs/transfer-runbook.md`; Mac setup: `mac/README.md`
- Local reference PDFs (git-ignored): `PDF_instructions/`
