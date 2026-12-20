# piScan — Mac status

**Machine:** Mac (M1 Pro / Apple Silicon), macOS 15.7.9 (arm64)
**Workspace:** `/Users/brianrandall/Dropbox/PROJECTS/piScan`
**Date:** 2026-12-09
**Role:** Mac owns offline processing, imports, Multi-Mapcher, site datum, and openSkp/Three.js exports (per README-MAC.md).

## Inventory (tested)
- [x] Tools present: `git 2.39.5 (Apple)`, `python3 3.15.1`, `node/npm`, `docker`, `tailscale`, `ssh`, `shasum`, `brew`.
- [x] `rsync` upgraded to Homebrew **rsync 3.5.2** (`/opt/homebrew/bin/rsync`); macOS openrsync 2.6.9 was also present at `/usr/bin/rsync`.
- [x] Project scaffold created in repo root; machine READMEs kept in `machine-READMEs/` (root README is the repo overview).
- [x] Git repo initialized in `/Users/brianrandall/Dropbox/PROJECTS/piScan` (branch `main`).
- [x] `contracts/` v1 scaffold created (metadata/site JSON Schemas, schema_version, synthetic fixture session). `shasum -a 256 -c manifest.sha256` passes on the synthetic fixture (tested).
- [x] Python 3.12.15 venv at `~/.venvs/piscan-mac` (outside Dropbox), `piscan` installed editable.
- [x] **92 tests pass** (`~/.venvs/piscan-mac/bin/pytest mac/tests`); the Pi
  package adds 103 more (`PYTHONPATH=pi pytest pi/tests`).

## OpenSkp / SketchUp integration (first pass working)
- [x] **Tested:** `piscan export` writes `.skp` files via openskp 1.8.0 — the
  indoor full map at 0.5 m (8 555 quads, 2.3 MB) and 0.25 m (38 853 quads,
  10.9 MB), the park at 1.0 m (20 690 quads, 5.4 MB). Every file re-opens
  through openskp with no warnings, and a unit test re-reads the geometry in
  metres to prove the inch conversion. See `docs/skp-export.md`.
- [ ] **Caveat:** this is a voxel block model — quantised to the voxel, stepped
  by lidar noise, and a solid shell rather than planar surfaces. Good for
  tracing over, not for dimensioning.
- [ ] Untested: opening the files in SketchUp itself (no Desktop on this
  machine); openskp's own parser is the only check.

### Earlier note

- [x] **Located:** `openskp` **1.3.0** (`pip show openskp`) in
  `~/Dropbox/PROJECTS/BIMSKP/venv`, Python `>=3.10`, depends on numpy/trimesh/
  shapely. It publishes `SkpBuilder` (`add_face`, `add_group`, `add_material`,
  `add_layer`, `add_instance`, `save`). Units are **inches**
  (`INCHES_TO_M = 0.0254`), so any exporter must convert metres explicitly.
  The loose `BIMSKP/*.py` scripts are rough prior art, not the API.
- [ ] **Deferred by user decision until real L2 scans exist.** A site has no
  geometry yet (`project.json` is a membership record), and real frames will carry
  no poses until LIO runs, so a combined model cannot be built honestly today.
  Plan on resume: voxel point-cloud proxy under `projects/<slug>/exports/`, with a
  mesh backend behind the same interface later.
- [ ] Untested: any `.skp` output (no exporter written yet).

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Tested: directory scaffold + `.gitignore` + config examples created.
- [x] Tested: synthetic session fixture manifest verifies with `shasum -a 256 -c`.
- [x] Tested: JSON Schema validation via `jsonschema` (draft 2020-12, strict UUID/date-time checkers) in `mac/piscan/contracts.py`.
- [x] Tested: `piscan verify` validates schema, `COMPLETE`, sorted manifest, manifest coverage, file hashes, and the `metadata.raw_files ↔ manifest ↔ disk` cross-check.
- [x] Tested: rejection paths — traversal/absolute/NUL paths, symlinks, unsorted/duplicate/self-referencing manifests, tampered raw bytes, missing `COMPLETE`, in-progress status, undeclared raw files, mutable files listed in the manifest.

### rsync / import
- [x] Tested: Homebrew rsync 3.5.2 installed; Pi has rsync 3.5.0.
- [x] Tested: `piscan import --session` (local fixture) with staging, verification, atomic promotion, idempotent re-import, note-preservation, hash-mismatch quarantine, and destination-conflict quarantine.
- [x] Tested: **real Pi import** — fixture copied Mac → Pi, listed over SSH, pulled back with `piscan import --host piscan --remote-root /home/brain/piscan-test-data`, hashes verified, second import `UNCHANGED`.
- [x] Tested: `piscan import --host/...` preflight `COMPLETE` check and rsync command assembly, including SSH-failure and rsync-failure reporting.
- [ ] Untested: partial-resume after an interrupted transfer.
- [x] Pi side: `pi/scripts/install-rsync.sh --check` passed on the Pi (rsync 3.5.0); no install was needed.

### Pi-generated sessions
- [x] Tested: `mac/tests/test_pi_recorder.py` records with the Pi package and
  asserts the Mac verifier and importer accept it (import → `already-imported`,
  interrupting session → quarantined, tampered raw → rejected).
- [x] Tested: **real Pi recording** (`519ddd17-…`, 40 frames / 10 000 points)
  imported over SSH, verified, cataloged as a new site, re-import `UNCHANGED`.
- [x] Tested: **real Pi replay** (`3b32c39b-…`, 6 frames × 2 repeats) imported,
  verified, and confirmed bit-identical to its source points; timestamps stay
  monotonic across repeats.
- [x] Tested: `pi/config.toml` drives the Pi recorder (data root + source), with
  CLI flags overriding it.
- [x] Tested: the Pi's own verifier and the Mac verifier agree on valid and
  tampered sessions (counts and failures match).
- [x] Tested: sessions recorded through the Pi's loopback API imported on the
  Mac; reusing a `site_id` grouped two sessions under one site
  (`0f7b5c56`, revision 2).
- [x] Tested: the 180 000-point session recorded for the UI demo
  (`c84e2388`, 2 167 575 bytes) imported, verified, and cataloged.
- [x] Simulated: the touch UI was exercised in headless Chrome (WebGL via
  SwiftShader) through an SSH tunnel to the **real Pi server** — 7 sessions
  listed, 180 000 points drawn, `#<folder>` deep link honoured. Not yet opened
  on an iPad or on a physical touchscreen.
- [x] Tested: `https://raspberrypi.tail02ee1d.ts.net/` (Tailscale Serve → Pi
  loopback) serves the UI and API from the Mac; `POST /sessions` through it
  created `daf6b5af`, which imported and verified on the Mac.
- [ ] Untested: real L2 capture, sustained capture throughput, touch input on
  real hardware.

### Auto-import (`pull` / `watch`)
- [x] Tested: `piscan pull` lists completed sessions with the read-only Pi helper
  over SSH (arguments quoted; names are never shell-interpolated), diffs by
  `session_id` then folder, imports only new sessions through the normal
  staging/verify/quarantine path, and rebuilds the catalog. A second pass is
  `UNCHANGED`.
- [x] Tested: `piscan watch` polls every 15 s, backs off to 120 s when SSH
  fails, and resets on recovery (`mac/tests/test_pull.py`, 11 tests).
- [x] Tested: known-bad sessions are recorded in `.pull-state.json` and skipped
  by later polls (`--retry-quarantined` re-tries), so polling cannot rsync and
  re-quarantine the same payload forever.
- [x] Tested end to end: the launchd agent `com.piscan.watch` imported a session
  created through the Pi's tailnet API (`avi_redwood_watch_test--0543a6aa`)
  within ~15 s, verified it, and cataloged it as
  `avi_redwood_watch_test--b7931a65`.
- [ ] Untested: restart across a Mac logout/reboot (the agent is per-user and
  was not observed across a logout), and Mac sleep (expected: polls resume on
  wake; sessions simply queue on the Pi).

### Data layout (projects)
- [x] Tested: `piscan migrate` moved the real data root from flat `scans/` +
  `sites/` to `projects/<slug>--<uuid8>/{project.json, scans/}`: **12 scans in
  10 projects, all 12 re-verified after the move**, legacy directories removed
  only because they were empty.
- [x] Tested: the launchd watcher re-read the new layout without importing
  anything again (`12 on the Mac, nothing new`), so identity really is the
  session_id and not the path.
- [x] Tested: `piscan catalog --check` is stable afterwards; `project.json`
  carries absolute-order paths `projects/<project>/scans/<session>`.
- [x] Tested: import places a new session in its existing project folder by
  `site_id`, creates the project when there is none, and `already-imported`
  still matches after a project folder is renamed (7 migration tests).
- [ ] Untested: migrating a data root large enough to make the rename slow
  (the move is per-session `os.replace`, so it is bounded by directory count).

### Catalog
- [x] Tested: `piscan catalog` derives valid `project.json`, stable revisions, incremental revision on new sessions, archived membership for missing scans, `--check` without writes.

### Live capture (Pi-side, exercised from the Mac)
- [x] Tested: the capture daemon was started, observed and stopped over the
  tailnet from the Mac (`19.99 Hz` measured), and `piscan watch` imported the
  result within 16 s.
- [x] Tested: `piscan watch` imported a session that the Pi finalized during a
  `systemctl restart` (SIGTERM mid-capture, 41 frames) and it verified.
- [ ] Untested: importing a very large live capture (the test sessions are
  seconds long); throughput at real L2 rates is unmeasured.

## Real L2 data (vendor sample)
- [x] Tested: `L2 Indoor Point Cloud Data.bag` (520 MB, 234.9 s, 2 807 clouds,
  ~5 295 points each, 11.95 Hz, IMU 496 Hz) downloaded and converted with
  `mac/scripts/bag-to-session.py` (needs `rosbags`, pure Python, no ROS).
- [x] Tested: a 20 s slice became a real session (239 clouds, 1 272 635 points,
  15.3 MB), verified, imported into
  `projects/l2_sample_indoor_unitree--16218c30/`, cataloged, and rendered in
  the UI. Bounding box 4.6 × 29.4 × 14.7 m — plausible indoor geometry.
- [x] Tested: the same session copied onto the Pi was recognised by the watcher
  as already present (`13 on the Mac, nothing new`), so dedupe by `session_id`
  works across the two layouts and there is exactly one Mac copy.
- [x] Tested: the park dataset too — 333.4 s, 3 985 clouds, **16.13 M points**,
  194 MB, converted whole in one pass and imported in 0.4 s. Height histogram
  shows a real scene: a heavy ground plane (37k points at z=0) tapering into
  canopy at z≈14 m.
- [ ] Untested: bag → session for recordings longer than the park one
  (conversion holds the slice in memory).

## Reconstruction (scan-to-CAD)
- [x] **Tested:** `piscan reconstruct` fits trunks per slice (RANSAC circle),
  reports the measured zone, and marks anything above it as inferred. On the
  park scan it measures 1.2–1.4 m up before foliage wins, with base diameters
  22–34 cm and an explicit note when radius grows with height (foliage in the
  zone).
- [x] **Tested:** `piscan export --mode site` writes Ground/Canopy/Trunks/
  Trunks(inferred) layers plus `exports/index.json` provenance; ground 20 821
  faces, canopy 15 483, two trunks, 12.9 MB at a 0.5 m grid.
- [x] **Tested:** registration quality — a single frame's floor is 3.9 cm thick
  (median), the map's 6.5 cm / 17.5 cm p90 over 196 m. The mess was geometry,
  not SLAM.
- [ ] Untested: a real redwood or bare-trunk scan (the park is leafy).
- [x] **Tested:** `piscan export --mode auto` follows the project's
  exterior/interior type: exterior exports a site model (ground + canopy +
  automatically detected trunks, 39 of 40 candidates on the park at a 1 m grid:
  5 883 ground faces, 4 957 canopy, 4.7 MB); interior falls back to the voxel
  block model until plane fitting replaces it.
- [x] **Tested:** trunk cross-sections are radial profiles, not circles: a
  synthetic 0.34 × 0.20 m ellipse fits at eccentricity 1.50 (profile
  0.213–0.318 m), while a 45 % arc stays circular at 1.01. Centres and profiles
  are smoothed across slices before lofting.
- [x] **Tested:** terrain uses **CSF** (`pip install cloth-simulation-filter`):
  on the park it reports 18 % interpolated cells and a ground range of
  −2.6…3.9 m, against −2.5…12.1 m with lowest-per-cell (bushes became terrain).
- [x] **Tested:** the export carries fitted structures on a `Structures` layer,
  20 000 scan points on a hidden `Scan` layer, and can omit the canopy
  (`--no-canopy`) or the planes (`--no-planes`).
- [x] **Tested (park scan):** trunk detection quality/limits tuned:
  `find_trunks(max_eccentricity=2.0)` rejects foliage-ish irregular candidates,
  default `max_trunks` raised to 60, CLI exposes `--max-eccentricity`; park
  `site build` rebuilt to **27 trees, 0 structures** (up from an accidental
  `--max-trunks 8` cap; terrain-like fitted planes filtered from Structures).
  `site100.skp` regenerated (27 detected / 26 solids, 6.4 MB). Unit test for
  `filter_structure_planes`.
- [ ] **Open:** leafy park candidates still include saplings/foliage and the
  SKP site export still refits separately from `site.json`; validate/tune on a
  real bare redwood scan and share one model between SKP/GLB.
- [x] **UI copy:** interior L2 scans with no `model/scene.json` now say that
  L2 interior plane/wall reconstruction is not built and HouseCapture bundles
  import into `model/scene.json` (instead of implying a missing site.json).
- [ ] Not built: platform-height scoring, interior plane export.

## site.json (single source of truth)
- [x] **Tested:** `piscan site build` writes `site.json` (47 KB for the park)
  plus `site.glb`, validated against `contracts/site-geometry.schema.json`:
  ground method/resolution/interpolation, per-tree radial profiles (16 bins per
  slice) with measured top and platform flag, structures, canopy, sessions.
- [x] **Tested:** `piscan site show` prints the human summary and `--json` the
  document.
- [x] **Tested:** a tool with no knowledge of us can rebuild a trunk from
  `profile.slices[].radii`; a platform below `measured_top_z` reports
  `measured: true`, above it `false`.
- [x] **Tested (Sculta 0.4.6, native build):** imports `site.glb` in 21 ms
  (`yup=false`, `--no-strict`), renders and re-exports; a saddle-cut post placed
  on a trunk is watertight in 1.15 ms.
- [x] **Fixed:** `site.glb` was 9 593 disconnected islands (per-cell quads at
  different heights); node-sampled, coordinate-welded surfaces now give 530.
- [x] **Tested:** `mac/scripts/skp-to-glb.py` converted `avi_redwood_five_trees.skp`
  to a 5-mesh GLB; Sculta imports it strict-clean (watertight, 960 verts,
  8.79 × 6.36 × 9.14 m).
- [x] **Tested:** framing demo built from `site.json` dimensions (trunk, notched
  post, notched beam, 28° rafter with a birdsmouth): all watertight; Sculta's
  critique caught the rough birdsmouth interpenetrating the beam.
- [ ] **Dropped (user decision 2026-12-15):** Sculta is not part of the
  pipeline; the web viewer + openSkp SKP export from the shared model replaces
  it. Trial above is historical only.

## Multi-Mapcher
- [ ] Untested: Multi-Mapcher clone/build (ARM64 Linux container/VM) and upstream sample run.
- [ ] Untested: synthetic overlapping sessions, no-overlap rejection, repetitive-tree rejection.
- [ ] Untested: real L2 / field scan alignment.

### Exports
- [x] Tested: openSkp `.skp` export of a registered map (see above).
- [ ] Untested: a mesh (Poisson) or plane-fitted backend; `.glb`/`.ply`/measurement JSON.
- [ ] Untested: `.glb`/`.ply`/measurement JSON export.

## Environment notes / risks
- Python 3.15.1 is very new; Open3D wheel availability for this version/arm64 must be verified before pinning. The Mac venv therefore uses Homebrew Python **3.12.15**.
- Dropbox + Git: repo is initialized inside Dropbox (per user request). README warns not to use Dropbox as a live Git DB; avoid simultaneous Git operations across machines on this copy.
- No Pi hardware/L2 data yet; all capture/mapping work must be labeled simulated/fixture until physically tested.
- `piscan import` resolves `rsync` from PATH. Confirm it resolves to `/opt/homebrew/bin/rsync` (3.5.2) before real transfers.
- Pi access: `ssh piscan` uses `~/.ssh/piscan_ed25519`. The Pi's LAN port 22 is filtered; SSH goes over Tailscale. Tailscale SSH is set to **accept** for this account so unattended rsync/import works. LAN IP 192.168.50.211 responds to ping but not SSH.
- The launchd agent `com.piscan.watch` runs only while the user is logged in
  (`~/Library/Logs/piScan/watch.log`). It is a per-user LaunchAgent; there is no
  root daemon and no listener on the Mac.
- Pi checkout lives at `/home/brain/Documents/piScan` (user-chosen). It has no GitHub deploy key, so source is pushed with `mac/scripts/sync-to-pi.sh` (one-way, no `--delete`, refuses a dirty Pi checkout).

## Local Mac web app (2026-12-15)

- [x] **Tested:** viewer displays all measurements in imperial feet-inches to
  the nearest 1/16" (no metric lengths shown in the UI): tree table, 2D plan
  labels/scale bar/legend, grid and voxel sizes, plan title/hints. Internal
  `site.json`/API model remains metres; conversion is display-only.
- [ ] Untested: plan-scale/measurement tools and snapping, trunk section
  elevation tool, interior plans.

- [x] **Tested:** `piscan serve --data-root app` serves the local project
  browser on `127.0.0.1:5199` (offline static UI + vendored three.js 0.169.0).
  API routes: `/api/health`, `/api/projects`, `/api/projects/<folder>`,
  `/api/projects/<folder>/sessions/<session>/points`; the last reuses the
  `piscan_pi.points` codec. Live smoke check over the 15 Mac projects: 15
  listed, site summary on the park project (8 trees, 3 exports), point previews
  200 for indoor/park maps. Unit tests cover summary, inbox-by-source,
  exports, site summary, static assets, JSON 404s, path traversal refusal and
  no-write behavior (`mac/tests/test_web.py`).
- [x] **Tested:** read-only UI: project list/filter, project detail (sessions,
  site ground/canopy/tree summary with measured/inferred platform flags, inbox
  entries, exports), three.js point preview with truthful
  world-frame/registered/unregistered badges; checked visually in headless
  Chrome against a real project. Inbox source subfolders
  `piscan/`, `3d-model-anything/`, `photos/` created by `layout.ensure_inbox`.
- [x] **Tested:** exterior 2D site plan tab in the web app: `GET
  /api/projects/<folder>/site` serves `site.json`; SVG plan draws fitted tree
  profile polygons at the lowest measured slice, IDs, scale bar, north arrow,
  optional fitted-plane overlay and a **toggleable trunk dimensions** panel
  (base Ø, measured top, platform height/radius with measured vs inferred,
  profile z). Visually checked in headless Chrome on the park project; route
  and 404 covered by tests.
- [x] **Tested:** viewer has three modes — **Point cloud** (raw session
  sample), **3D model** (`site.glb` loaded in Three.js with GLTFLoader, glTF
  Y-up converted to Z-up, layer toggles Ground/Canopy/Trunks/Structures), and
  **2D site plan**. `GET /api/projects/<folder>/site.glb` serves the model
  (404 when missing). Verified in headless Chrome on the park project (ground
  + canopy + trunks render; structures toggleable).
- [x] **Tested:** legacy vendor-bag sessions whose metadata predates
  `frames.point_frame` are classified `sensor` by their `bag-to-*` decoder
  (`effective_point_frame` in `piscan_pi.points`) instead of being shown as
  world-frame; unposed samples report as unregistered/stacked rather than a
  mislabelled world frame. Point preview route accepts `?frame=N` for a single
  raw revolution (UI slider still queued).
- [x] **Tested:** point-cloud Raw frame slider + All frames for sensor-frame
  sessions; single-revolution badge; project open prefers registered map
  sessions. Verified with unposed `l2_sample_park_unitree` (honest stacked
  warning + 3,985-frame slider) and headless Chrome.
- [x] **Tested:** trunk section tool in 2D site plan: datum select (project z
  or tree base), slider + imperial input parsed to 1/16", section at exact
  elevation reports measured slice vs interpolated vs no data (no
  extrapolation), eq/major/minor Ø, centre, coverage/inliers, tree pair
  centre spacing + minimum bark-to-bark clearance, and optional section plane
  in the 3D model. Verified visually in headless Chrome on the park project
  and with Node checks of imperial format/parse round-trips.
- [x] **Tested:** trunk profile panel (taper/lean/centre drift across measured
  slices per tree with slice table) and section export: POST
  `/api/projects/<folder>/exports/section` writes
  `exports/sections/<name>.json` via atomic replace, refuses different-content
  overwrite (409), rejects traversal names (400), and the Exports list includes
  saved sections. Unit test covers save/list/idempotent/conflict/bad-name;
  rendered DOM verified in headless Chrome (profile panel + spacing + export
  button present on park plan).
- [ ] Untested: HouseCapture importer/room view, editable
  measurements/corrections, interior floor plans, PNG/DXF section outputs
  (next phases in `docs/TODO.md`).

## Phase 02/03: raw store, canonical model, HouseCapture import (2026-12-15)

- [x] **Tested (synthetic bundle):** inbox promotion moves validated items
  atomically into `raw/<capture_id>/` (hash re-verified; duplicates under
  `raw/<capture_id>/duplicates/`), transitions `queued → processing →
  ready/failed`; failures retain raw bytes; primary processing/ready/failed
  states visible in the Captures card.
- [x] **Tested (synthetic 4×3 m room):** `mac/piscan/housecapture.py` imports a
  `house-capture/5` ZIP/folder: safe extraction to
  `processed/<capture_id>/bundle/`, RoomPlan parsing (4 walls, door + window
  openings with offsets/sills, floor polygon, sofa box), canonical
  `model/scene.json`, `model/transforms.json` (native Y-up → project Z-up
  rigid matrix, walls axis-aligned, floor z=0) and `model/measurements.json`
  (wall lengths [3,3,4,4] m, opening sizes/sills, floor area 12 m²), all
  validated against new `scene`/`transforms`/`measurements` schemas.
  Inferred-floor fallback, unsupported capture rejection, failure keeping raw
  bytes, idempotent re-import, and refusal of a second capture without
  registration are tested. **Untested on a real iPad export.**
- [x] **Tested:** web endpoints `GET /api/projects/<folder>/model`,
  `POST /api/projects/<folder>/captures/<capture_id>/import`; UI Captures card
  shows room/asset counts and status, queued HouseCapture inbox items get an
  Import button, 3D model tab renders the canonical interior model from
  `model/scene.json` with Floors/Walls/Openings/Objects toggles (headless
  Chrome screenshot verified).
- [x] **Tested (synthetic room):** interior 2D floor plan tab from the same
  canonical `model/scene.json` + `model/measurements.json` (new GET
  `/measurements` route): floor polygon, walls, opening colours/labels,
  furniture bounds, imperial dimensions to 1/16", room schedule legend with
  geometry method/confidence and unverified measurement warning; verified in
  headless Chrome (13'-1 1/2" x 9'-10 1/8" room, 8'-2 7/16" walls, door/window
  widths, 129.2 ft²). 156 Mac / 139 Pi tests pass.
- [x] Tested on a real single-room HouseCapture export (2026-12-16); [ ] not built:
  multi-room placement, photo/depth asset viewing, editable corrections/provenance editing.

## External data ingestion — reserved interfaces (2026-12-17)

- [x] **Verified:** the project inbox exists for **both interior and exterior**
  projects (`inbox/piscan`, `3d-model-anything`, `photos`, `other`) and the
  Mac project page always renders its Inbox card/upload controls; checked
  real exterior `front_house_12_16--21a7a248` and interior `kitchen_test_12_16--3d6b67d9`
  folders plus `/api/projects/...` summary. Only HouseCapture currently has a
  full importer; all other formats register as `queued`.
- [x] **Reserved/tested:** `docs/external-data.md` architecture (LiDAR remains
  measurement authority; external drone photos, photogrammetry, Gaussian
  splats, orthophotos/DEMs become separate toggleable visualization/reference
  layers registered later to shared project frame; raw source immutable;
  OpenDroneMap / COLMAP+Brush / Spark evaluation explicitly deferred).
  Added `contracts/external-dataset.schema.json` (`external_dataset` schema +
  fixture, registered in `contracts.py`) and `mac/piscan/external_data.py`
  (reserved `processed/<capture_id>/external/dataset.json` /
  `registration.json` / `assets/` paths, kind map, validation helper).
  Inbox detection now distinguishes photo sets (folder/zip of camera images),
  OpenDroneMap (`opendronemap`), COLMAP (`colmap`), splat files
  (`.splat/.ksplat/.spz/.sog` and PLY with `f_dc_0`/`f_rest_0`) from plain
  point-cloud PLY and expands mesh extensions (STL/FBX/USDZ/DAE); UI source
  labels mention drone photos and photogrammetry/splat/mesh/DEM. Unit tests
  cover schema/fixture/path helpers and all detection cases.
- [ ] Not built / deferred behind LiDAR/SLAM/hardware work: external capture
  promotion/normalization adapters, EXIF/GPS extraction, geospatial
  orthophoto/DEM adapter, OpenDroneMap or COLMAP+Brush invocation, Spark/GLB/
  splat layer viewer and toggles, registration solver/UI, combined
  photorealistic walkthrough/export. No new dependencies installed.

## Real HouseCapture import — 3D Model Anything kitchen bundle (2026-12-16)

- [x] **Tested on a real iPad export:** user dropped
  `kitchen.zip` (108,953,748 bytes, 1,272 members, `house-project/1` wrapper
  with `house.json`, session manifest `house-capture/5`, room-0).
  `scan_inbox` now prefers the session `manifest.json` over `house.json`
  (detects `house-capture` v5). Importer fixes: unwrap the top-level project
  folder when it contains `house.json`/`sessions`/`zones`; discover RoomPlan
  JSON under `sessions/<name>/rooms/room-N.json` with the session manifest for
  room name; nested asset counting (`photos.json`/`frames.json` may be JSON
  arrays); regression test with a real-style nested zip fixture.
- [x] **Imported result (`cap_8ff47c569003`, model_revision 1):**
  **Kitchen** room, 3 walls (lengths 4.778 m / 6.501 m / 2.244 m, heights
  2.49 / 3.09 / 1.95 m), 4 openings (door 0.821×1.968 m; windows
  0.608×1.075 m and 2.510×1.192 m; opening 0.591×1.900 m), floor polygon
  area **14.5908 m² (157.1 ft²)**, 13 RoomPlan objects (storage/cabinet,
  table, chairs, sink, stove, oven, sofa; low/medium confidence), 19
  measurements (all `unverified` pending field check). Assets preserved:
  58 photos, 400 depth frames, one 8.0 MB `room-0.ply` mesh, 3 USDZ packages,
  1,272 files extracted under `processed/cap_8ff47c569003/bundle/`.
- [x] **Tested:** `/api/projects/kitchen_test_12_16--3d6b67d9/model` and UI
  `3D model` / interior `2D plan` render the real imported room (headless
  Chrome DOM + plan screenshot; walls, openings, furniture bounds, imperial
  dimensions and unverified-measurement warning). `scene`, `transforms`,
  `measurements` validate against contracts.
- [x] **Fixed/tested — furniture at 45°:** furniture renderer treated a
  forward component of `0` as missing (`|| 1`), turning every wall-aligned
  axis-aligned object into a 45° diagonal in both the 2D interior plan and
  Three.js interior model (all forward vectors came from importer as
  `[±1, 0]` / `[0, ±1]`). Added `furnitureAxes()` vector fallback/normalization;
  counters/storage/stove/oven/sink now align with walls in the rendered plan.
  Remaining two diagonal objects (sofa ~33.7°, one table ~25.9°) are rotated
  in the raw RoomPlan transforms.
- [ ] Not built/untested: multi-room/multi-session placement/fusion (only
  first room imported, extras listed unplaced), viewing/using the raw photos
  and depth frames, photo-textured mesh/PLY in the viewer, editable
  corrections/provenance history, and field tape verification of RoomPlan
  dimensions. RoomPlan object boxes are approximate and some overlap.

## Inbox ingestion (2026-12-15)

- [x] **Tested:** inbox upload/scan registry (`mac/piscan/inbox.py`,
  `inbox/.imports.json`): browser upload streams files into
  `inbox/<source>/` (sources `piscan`, `3d-model-anything`, `photos`,
  `other`) without overwriting existing names (409) or leaving temp files;
  `Scan dropped` registers filesystem drops. Each registered item gets a
  capture ID `cap_<sha12>`, sha256, bytes, detected format/version from
  archive/manifest inspection (house-capture/5, piscan-frames-v1, RoomPlan
  JSON, photo, point cloud, mesh, zip/other), duplicate-content flags and
  status `queued` or `failed` with an error; unsafe archive paths are rejected.
  Tested with unit fixtures (zip/zip-slip/bad zip/directory bundle/photo/
  duplicates/upload conflict/short stream) and HTTP POST tests; UI upload
  controls and per-entry badges present in headless Chrome.

## Master to-do + project inbox (2026-12-15)

- [x] **Tested:** `docs/TODO.md` is the master to-do list.
- [x] **Tested:** every project folder now has an `inbox/` for dropped
  capture exports (created by catalog/import/migrate; 15 existing projects
  updated). It is data-only, under the git-ignored `app/` root.
- [x] **Tested:** `piscan catalog --set-type PROJECT=exterior|interior` sets
  the Mac-owned project type without touching sealed session metadata (refuses
  to contradict a session that already states a type). Existing indoor demo
  projects (`l2_sample_indoor_unitree`, `lio_map_indoor_point_lio`,
  `lio_map_indoor_full_point_lio`) classified `interior`, so `export --mode
  auto` now routes them to the interior/voxel path instead of exterior site
  fitting.

## Deferred review findings (2026-12-15; updated 2026-12-16)

- [x] **Fixed for field readiness:** capture finalize no longer deletes staged
  frames/packet log; replay preserves `point_frame` and accumulates repeat
  timestamps; redwood radius (3 m) / height (30 m) / base-radius (2 m) limits
  and measured-slice tolerance (3 cm) fixed with tests.
- [ ] **Still open until L2 attached:** transport-failure pull quarantine,
  site/export one-session selection & SKP-from-site fit, clean-install
  numpy/scipy dependencies, real-hardware decode/timestamps/IMU/thermal/power
  tests. Full details: `docs/deferred-review-findings.md` and
  `docs/field-readiness.md`.

## Native packet log → Point-LIO → site pipeline (2026-12-16)

- [x] **Tested (synthetic, no-physical-L2):** `mac/lio/` committed with a pinned
  Dockerfile (`unitreerobotics/point_lio_unilidar` commit
  `18ed5976d8fab2bd8a5148c26a40692bd3c0dc91`, GPL-2.0, external container
  only), `unilidar_l2.yaml`/`mapping.launch`, `packet_to_bag.py`,
  `bag_to_trajectory.py`, `entrypoint.sh`, and `make_synthetic_session.py`.
- [x] **Tested (synthetic container end-to-end):** `mac/tests/test_lio.py`
  includes a Docker smoke test (skipped when the image is absent): a synthetic
  45-scan / 243 000-point / 461-IMU packet log with native timestamps converts
  to 45 scans with per-point timing, Point-LIO produces 41 poses, 4 522 map
  points and a 2.03 m displacement for the known 2.0 m sensor motion; the
  derived registered session passes `piscan verify`, and `site.json` /
  `site.glb` build from it. Raw `raw/packets.bin` hash is unchanged before and
  after, and a failure keeps the raw capture and writes a `failed` report.
- [x] **Tested:** `piscan lio build` / `piscan lio reconstruct` CLI and
  `piscan.lio.run_reconstruction` unit/fake-container tests cover original
  immutability, derived-session replacement only, failure reports, and missing
  packet-log errors. Trajectory output keeps full quaternion `wxyz` and
  linear/angular velocity alongside timestamped positions.
- [x] **Tested:** `packet_to_bag.py` conversion report records counts,
  malformed/CRC/sequence gaps, native timestamp range, IMU rate, calibration
  consistency, missing data and warnings; logs missing IMU/timestamps fail
  loudly rather than inventing values.
- [ ] **Untested on hardware:** real L2 packet log conversion/Point-LIO
  registration, actual drift, pitch/roll handheld motion, stops, and full
  walk. Mechanical validation used the synthetic fixture only; no claim is
  made yet for real L2 data.
- [ ] Not started: native Pi 5 LIO benchmark, live registered map, contract v2
  quaternion motion compensation.

## Web UI redwood fitting controls (2026-12-16)

- [x] **Tested (HTTP + headless Chrome render):** Site model card on the Mac
  web app now includes "Redwood fitting & site build": max trunks, max
  eccentricity, max height / max base radius / ground grid / platform height /
  canopy min in imperial feet-inches (1/16" rounding), trim quantile,
  canopy/structure toggles and ground method. Submit calls
  `POST /api/projects/<folder>/site/build`; backend validates metric values,
  selects the session deterministically (existing site's session, else largest
  raw payload), rebuilds via `site_document.build_site_document`, validates
  against `contracts/site-geometry.schema.json`, writes `site.json`/`site.glb`
  atomically and returns the refreshed site summary.
- [x] **Tested:** new `site.json.fitting` block records the parameters used
  (schema updated additively; old site.json files without it remain valid) and
  the web app pre-fills controls from it. HTTP tests cover refit persistence,
  tree detection change with `max_eccentricity`, invalid values/unknown keys
  and interior-project rejection; existing server restarted on port 5199 and
  form verified in rendered DOM.
- [ ] Untested: manual clicking in a real browser session after a refit, and
  real redwood scan tuning through the UI (needs physical L2 data).

## Auto-generated site model + workflow (2026-12-16)

- [x] **Tested:** importing a new exterior session now auto-generates the
  missing `site.json`/`site.glb` on the Mac: `piscan watch`/`pull` runs
  `auto_build_site` after cataloging (all exterior project dirs, missing site
  only), and the web app lazily triggers `POST /site/build` when a project
  with sessions and no site is opened. Existing `site.json` is never
  overwritten (so user-refit parameters are kept); interior/unset projects,
  projects without `raw/frames.bin`, and projects without sessions are
  skipped. Outcomes appear in pull/watch JSON and logs.
- [x] **Tested:** deterministic session selection now prefers an explicit
  request, then the session recorded in existing `site.json`, then the
  project's `anchor_session_id` (first scan), then the largest raw payload.
  CLI `site build --project`, the HTTP endpoint, and auto-build all share
  `select_site_session`; the old tie on directory `st_size` is gone.
- [x] **Tested:** on the 3-session synthetic project
  (`site_2026_12_16_13_40--1ea2e428`), auto anchor selection built 1 tree
  (`T01` at origin, base Ø 0.682 m, 29 measured slices, measured top 5.79 m),
  0 structures, 245 ground faces and 218 canopy faces; the 3D model tab loads
  `site.glb` and the 2D plan renders `T01`. A fresh temp copy with no
  `site.json` auto-built from the browser (POST 200) and rendered `T01` in the
  plan; headless Chrome verified both.
- [ ] Not built / deliberate limit: one site fit uses **one session**. If a
  project has several captures (e.g. the two 40-frame and one 400-frame
  synthetic sessions), only the selected/anchor session feeds `site.json`;
  other sessions remain available as separate captures. Multi-station scan
  registration/stitching and multi-session fusion are future work; a newly
  added session does **not** silently overwrite an existing site fit.

## Site SKP export + honest canopy detection (2026-12-16)

- [x] **Tested:** every site build now writes a matching `.skp` into
  `projects/<project>/exports/<session>-site<grid>.skp` from the **same
  `SiteBuild` faces** as `site.json`/`site.glb` (no second refit), records it
  in `exports/index.json` and sets `site.json.exports.skp`. The Exports card
  lists it. Auto-build, web refit, `piscan site build` and `piscan lio
  reconstruct` site output all use this path; missing openSkp degrades to a
  reported `skp_error` without losing site.json/glb.
- [x] **Tested — no phantom foliage:** canopy cells now require several
  returns near their top surface (top-band support), scaled by grid area and
  scan density, and fitted trunk columns are excluded from canopy evidence.
  On the bare synthetic single-tree project all three sessions build **0
  canopy faces** (`max_z: 0.0`, no Canopy layer in GLB or SKP); a dense
  bushy-crown synthetic blob still builds a welded canopy (124 faces at
  0.5 m grid; 30 at 1 m). The current project was rebuilt: 1 tree, 0 canopy
  faces, 245 ground faces, 0 structures, SKP 207 KB.
- [x] **Tested:** project `exports/site_2026_12_16_13_40--f035cf4d-site100.skp`
  reopened through openskp with layers `Ground`, `Trunks` (no `Canopy`);
  `site.glb` geometry names are `Ground`, `Trunks`; the web API and rendered
  page list the SKP under Exports.
- [x] First real leafy L2 scan tested (2026-12-16 front house/trees): sparse
  single-view foliage produced 176 patchy canopy faces and 1 contaminated
  trunk fit; [ ] density threshold/grid tuning on a panned or walked real
  leafy scan remains.

## First real exterior live scan — front house + trees (2026-12-16)

- [x] **Tested on hardware:** live Pi capture `front_house_12_16--c0622b9e`
  (20.7 s, 4,445 point packets, 360,314 points, 5,201 IMU samples, 0 CRC /
  malformed / gaps) imported as project `front_house_12_16--21a7a248`;
  watcher auto-ran Point-LIO and auto-built site + SKP. Report: 247 scans,
  **75,099 registered map points**, 98.38% tracked, path 3.31 m,
  start/end 0.09 m, 0 missing/failures, 2 minor warnings (1 short scan,
  3 non-monotonic event timestamps). Trajectory range is only 14 cm and yaw
  spans 2.3°: this capture was **stationary from one viewpoint**, not panned
  or walked, so the cloud is single-sided and sparse.
- [x] **Fixed/tested — 5 foreground trees now fitted (was 1):** the first
  build found only 1 trunk because `find_trunks` passed
  `region_radius = max(1.5, max_base_radius + 1.0)` = **3 m** to
  `fit_trunk`. In a row of redwoods that box held several stems, diluting
  each slice's inlier ratio and letting RANSAC latch onto neighbours. It now
  tries tight radii ascending (1.0 … `max_base_radius + 0.5`) and takes the
  first passing fit; it also rejects low wide blobs shorter than their own
  diameter (a 2.25 m-wide, 1.5 m-tall blob near the house was a false T01)
  and dedupes final fit centres within 0.8 m. Rebuilt site now has **5
  trees** matching the photo:
  `T01 (-1.10, 9.08)` base Ø 1.043 m / top 8.94 m;
  `T02 (2.49, 8.55)` Ø 0.864 / 12.09 m;
  `T03 (-4.51, 9.83)` Ø 0.567 / 6.42 m;
  `T04 (4.36, 9.12)` Ø 0.631 / 8.27 m;
  `T05 (1.50, 11.25)` Ø 0.463 / 6.23 m.
  Some profiles still warn foliage/branches are included (T03/T04/T05);
  trust base diameters, not upper taper. Regression tests cover 4 closely
  spaced trunks with between-stem clutter (old 3 m box fails, new finds all
  4) and a wide low blob rejected. Verified Mac 2D plan lists 5 trunk
  sections and 3D shows 5 trunks.
- [x] **Site result (`site.json`, `site.glb`, 1.06 MB SKP):** 236 ground
  faces (CSF, 75% interpolated from sparse ground — patchy checkerboard),
  155 canopy faces (1 m grid, max z 15.57 m, still patchy columns/blobs),
  5 fitted trunks (5,989 trunk faces in SKP), 6 structure planes. Structure
  planes include the front façade (15,443 inliers / 3.5 cm, ~12.5×3.8 m)
  plus parallel façade layers, two near-parallel tilted roof planes, and a
  12 m-tall vertical plane through the tree/trunk row; corner bounds are
  inflated by distant outlier points (16–19 m rectangles). Canopy smoothing
  and structure-plane outlier filtering are still needed.
- [x] **Fixed/tested — site 3D rendering was black:** `site.glb` omits NORMAL
  attributes; Three.js `MeshStandardMaterial` lit the meshes with zero
  normals so every site 3D model rendered near-black. `loadModel` now calls
  `computeVertexNormals()` when normals are absent. Verified in headless
  Chrome (SwiftShader WebGL) on this project: Ground/Canopy/Trunks now show
  colours (2D plan renders canopy blob + `T01`; Structures is off by
  default). No GLB format change.
- [ ] Untested / next: panned or walked multi-view exterior capture
  (5–10 s dwell per direction, more than 20 s total) to fill the cloud;
  canopy smoothing on real foliage; robust structure-plane bounds /
  rejecting foliage planes; denser ground coverage; visual inspection of
  the generated SKP outside the Exports list; verifying trunk diameters on
  the real redwoods with a tape.

## Live L2 scan workflow readiness (2026-12-16)

- [x] **Implemented/tested (background processing wiring):** when the Mac
  watcher imports a live sensor-frame session (`frames.point_frame = "sensor"`
  with `raw/packets.bin`), `auto_build_site` now invokes the pinned offline
  Point-LIO pipeline (`lio.run_reconstruction`) automatically, producing the
  derived registered-map session and (for exterior projects) `site.json` /
  `site.glb` / SKP. Interior live sessions get the registered map/session
  without an exterior site. A failed report is not retried on every watcher
  poll; raw capture is kept. Pull/watch logs report `MAP REGISTERED` /
  `SITE GENERATED` or a warning.
- [x] **Tested:** live-pending UI state: when a live packet-log project is
  opened before registration finishes, the Site card shows "registering with
  Point-LIO…" and refreshes itself; a failed Point-LIO report shows the error
  instead of an empty model. `project_summary` exposes `live_registration`
  status from `processed/lio/<session>/report.json`; JS syntax checked.
- [x] **Tested:** Mac↔Pi capture path unit tests now cover multi-frame UDP
  datagrams (coalesced IMU+point), raw packet-log verbatim preservation and
  recovery decode, real 80-byte IMU frames, independent 10-bit point/IMU
  sequence wrap, and auto-LIO dispatch from `auto_build_site`. Pi local config
  switched to live capture default. Real L2 session capture/registration is
  the next hardware test.

## Next commands (planned)
```bash
source ~/.venvs/piscan-mac/bin/activate
piscan verify contracts/fixtures/session-synthetic
piscan import --data-root ~/Dropbox/PROJECTS/piScan/app --host piscan \
  --remote-root /home/brain/piscan-test-data --scan <folder> --json
piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app
piscan pull --data-root ~/Dropbox/PROJECTS/piScan/app --host piscan \
  --remote-root /home/brain/piscan-test-data
mac/scripts/install-agent.sh --remote-root /home/brain/piscan-test-data
mac/scripts/sync-to-pi.sh            # push source changes Mac -> Pi
```

## First real walking exterior scan (2026-12-18)

- [x] **Tested on real handheld walking data:** `site_2026_12_18_20_10--7ac5bc42`
  imported; auto Point-LIO at default 0.5x playback processed 385/464 scans
  (82.97%, tail ~3.4 s missing due emulated qemu throughput). Rerun
  `piscan lio reconstruct --play-rate 0.3 --drain-seconds 10 --skp` recovered
  **460/464 poses (99.14%)**, 19.35 s trajectory, 21.05 m path, 16.03 m
  start/end displacement, map **316,738 points** (bounds ~41×29.5×23.6 m),
  no odom gaps >0.051 s, quaternion norms 1.0; warnings only 1 partial scan
  + 9 non-monotonic sensor event timestamps. Full 6DOF roll/pitch/yaw tracked
  (sensor held rolled ~-16°; yaw turned 0→125°); gravity-aligned z, yaw
  relative start.
- [x] **Tested site/SKP regeneration:** ground 647 faces (49.8% interpolated),
  canopy 262 faces max z 19.21 m, 6 trees, 6 structure planes, SKP 288 KB.
  Tree candidates still need model redesign: only T03/T06 are strong full
  stems; T02 only high slices; T04 (Ø2.12 m, top 3.3 m) and T05 (Ø1.45 m,
  top 1.6 m) are likely low blobs; structures are giant foliage/building-like
  planes. 3D still shows canopy columns/checkerboard ground.
- [ ] Untested/next: loop-closure measurement (walk did not return to start),
  multi-scan alignment, canopy/trunk/structure redesign on this richer walking
  dataset.

## Take-two walking scan (2026-12-18)

- [x] **Tested on real handheld walking data:** `take_two_walk_test--5cd3f3b0`
  in project `site_2026_12_18_20_10--7ac5bc42` imported + manifest verified
  (819,648 pts, 7,779 frames, 36.5 s capture, 0 gaps/CRC). LIO rerun at
  `--play-rate 0.3 --drain-seconds 10 --no-site` tracked **429/433 scans
  (99.08%)**, 18.11 s trajectory, **18.64 m path**, 14.55 m displacement,
  map **330,690 points**; only warnings 1 partial scan + 8 non-monotonic
  event timestamps. Roll −27.4..−8.6° (start −9.2, end −19.4), pitch
  −11.8..+2.1°, yaw −16.9..+55.6° (end +16.2°). Z ended **1.97 m below start**
  (map bounds z −6.19..19.21 m) — notable vertical drift.
- [x] Manual map-overlap check (not a built-in registration feature): take-two
  map aligns to scan-one map best near yaw ~15–20°, translation ~(4.5, −7.5) m,
  z shift ~+1.0 m (local start patch 57–68% within 0.25 m), which is near
  where scan one passed at ~9 s (4.9, −6.5, z 0.96), not scan one's final pose
  (14.1, −7.6, z 0.63). Either scan one drifted there or take two started
  ~10 m back along the path — needs proper registration/visual check.
- [x] In-memory scan-two site fit (not written over project `site.json`):
  ground 588 faces (55.4% interpolated, z −4.77..−0.43), canopy 365 faces
  max z 18.13 m, 6 structure planes, 4 tree candidates; only T02 is a strong
  full stem (Ø0.72 m, top 7.46 m). Project `site.json` remains the scan-one
  model; no multi-scan merge/registration yet.

## Multi-scan merged session (2026-12-18)

- [x] **Tested (synthetic + real walking pair):** `mac/piscan/merge.py` aligns
  multiple `point-lio-registered` map sessions in a project into a derived
  session named **Merged scans** (`frames.map_source = "merged-registered"`,
  deterministic session/folder id from site_id). Registration is rigid Z-up
  yaw + XYZ translation: 2D occupancy FFT over yaw/XY, 3D nearest-neighbour
  Z-offset candidates, Nelder-Mead refinement, accepted only when both
  forward and backward 25 cm overlap clear thresholds; report at
  `processed/merge/report.json` carries transforms, quality and unplaced scans.
- [x] **Real project:** `site_2026_12_18_20_10--7ac5bc42` -> `merged_scans--7486463c`
  with **647,428 points** (316,738 + 330,690), scan-two transform yaw
  **17.19°**, t **(4.56, -7.53, 1.11) m**, combined 25 cm overlap 0.749.
  Manifest verified; default point-cloud selection prefers merged; UI row shows
  `merged 2 scans · 7.4 MB`. Source scans remain untouched; project `site.json`
  stays the anchor-scan fit (not yet rebuilt from merged).
- [x] **Auto-processing:** `lio reconstruct` regenerates the merged session
  after a new registered map; `auto_build_site` now also Point-LIO registers
  newly imported live sessions even when `site.json` already exists, and
  creates/updates merged maps on watcher polls; failed merges are recorded and
  not retried every poll for the same source set. Added `piscan merge
  --data-root --project [--force]` and 4 tests (full Mac suite passed).
- [ ] Not built yet: loop closure/global bundle adjustment for large drift
  (walking scan two z drift ~2 m remains), per-scan ground alignment beyond
  rigid transform, and refitting/site exports from the merged cloud.

## Automatic SKP exports for LIO + merged sessions (2026-12-18)

- [x] **Tested:** `skp_export.auto_export_registered()` finds every project
  session whose `frames.map_source` is `point-lio-registered` or
  `merged-registered`. Exterior projects write the shared site-model geometry
  (`<session>-site100.skp`, same layers/fit as `site.json` via
  `build_site_document` + `export_site_build`); interior projects write a
  voxel SKP (`<session>-voxel50.skp` via `export_session`). Existing files
  newer than the session `metadata.json` are skipped unless `force=True`;
  per-session failures are reported without stopping other exports, and every
  write is recorded in `exports/index.json`.
- [x] **Wired into watcher/pull listener:** after `auto_build_site` on each
  project each poll, the watcher calls the exporter and logs exported SKPs
  (plus per-scan failures) in `skp_exports`; `piscan pull` JSON/prints include
  the same list.
- [x] **Walk project now has 3 SKPs:** existing scan-one
  `site_2026_12_18_20_10_point_lio_registered--f6bfe97c-site100.skp` (reused),
  `take_two_walk_test_point_lio_registered--3d20e84f-site100.skp` (761 KB),
  `merged_scans--7486463c-site100.skp` (1.1 MB). Added SKP auto-export test;
  full Mac suite passes.
- [ ] Not yet: per-scan site.json/SKP tuning or exporting non-registered raw
  sessions automatically.

## Registered scan surface SKP (December 18, 2026)

- **Tested on the Mac in a separate checkout based on 316d73a.** Reopened
  nine surface SKPs via openSkp 1.8.0. The nine maps cover both Dec 18 walks
  and their merge, front house, kitchen pair and merge, and two power tests.
  Each is one two-sided grey group with softened edges. Files range from
  2.58 to 13.53 MB. No changes to capture or alignment.
- **Tested** with simulated inputs for partial trunk arcs, separate sheets,
  disconnected points, cached exports and invalid map lengths. The measured
  map is the sole input for the surface. CAD profiles use the corrected
  angular origin on rebuild. See docs/skp-export.md for the two workflows.
- **Untested** in SketchUp Desktop, on-device and against surveyed distances.
  The actual running watcher was left alone. The test sandbox denied loopback
  binds in ten HTTP tests. One Docker integration test skipped.

## Automatic exterior trunks (December 18, 2026)

- **Tested offline** with the same four registered exterior maps. Walk 1
  produced 9 closed trunk groups, Walk 2 produced 13, their merge produced
  13 and front house produced 6. Counts describe each map independently.
  OpenSkp readback verified per-group tags, two uses per edge, Euler
  characteristic 2, finite triangles and 32 vertices per fitted ring.
- **Tested** with synthetic partial arcs, a noisy wall, taper and lean,
  sparse rings, a 2.8 m diameter trunk and cached LIO and merged exports.
- **Untested** in SketchUp Desktop, in the running watcher or against a
  field inventory. The patch changes Mac exports only.

## Ground tag on exterior SKPs (December 18, 2026)

- **Tested on the Mac in an isolated checkout.** The two registered walks
  and their merge reopened in openSkp with 630, 590 and 749 ground triangles.
  The exported triangles face up. The terrain covers both saved routes.
  Every previously fitted ring and scan context triangle was preserved.
  Each trunk reaches the surface. All three files are under 13 MB.
- **Tested** on a simulated hill with missing returns, a stationary stop,
  missing and malformed tracks, cache invalidation and a rotated merge.
  The non-web Mac suite passed 189 tests with one Docker test skipped.
- **Unverified** in SketchUp Desktop, against surveyed grades or in a live
  watcher restart. The ground is interpolated and the preview uses the
  same trajectories that helped fit the surface.

## Three.js registered scan view (December 18, 2026)

- **Tested offline on Mac**, based on 90176f4. Generated the two Dec 18
  walks, their merge, front house and the kitchen merge. Compared all
  returned XYZ coordinates to the decoded maps. Verified triangle indices
  and path XY against the placed trajectories. The exterior merge contains
  372,735 local surface triangles, 13 trunk groups, 749 ground triangles
  and two walks. Front house becomes one stationary marker.
- **Tested in Firefox** using an offline preview with the same Three.js
  model builder, controls and scene data. Checked source changes, layer
  visibility, the two path colours, overhead camera, the previous fitted
  site and trunk sections. The preview embeds data in place of HTTP calls.
- **Simulated** the GET handler in memory, including an unregistered input,
  cache invalidation, missing observations, motion gaps and fixture poses.
- **Untested** in the running Mac service, on iPad or against survey control.
  No live listener was started. See docs/3d-model.md for layer semantics.

## Merged map drives fitted site/plan/GLB (2026-12-19)

- [x] **Tested:** `select_site_session` now prefers the generated
  `merged-registered` map when a project has one (explicit `--session` /
  request still overrides). `auto_build_site` automatically refits an
  existing exterior `site.json` from the merged map when its source is stale
  or not the merged session, preserving the existing `fitting` parameters
  (trunks/eccentricity/height/base radius/trim/platform/canopy/planes/grid/
  ground method/canopy min). Site 2D plan, `site.glb`, and the site's linked
  `exports.skp` now rebuild from the same merged fit; single-scan projects
  keep the old skip-if-exists behaviour and old `-site100.skp` files remain
  untouched on disk.
- [x] **Real walking project refit:** `site.json` sessions now
  `merged_scans--7486463c` (646,780 trimmed points), 10 trees, 6 structure
  planes, 722 ground faces (52.9% interpolated, z −4.20..0.40), 343 canopy
  faces (max z 19.37), `site.glb` 143 KB, `exports.skp` →
  `merged_scans--7486463c-ground.skp`; second auto poll is a cheap
  `site_exists` skip. Mac web restarted; `/site` plan endpoint and site
  summary report the merged source.
- [x] Added/updated tests for merged source selection, auto-refit from merged
  (including preserving custom fitting params and skip-on-up-to-date), CLI
  site-refit logging and UI source label; full Mac suite passes (207 tests).

## Site scan `avi_th1` — 3 walks, 10.14M points (2026-12-19/20)

- [x] **Imported and verified 3 real live walks** in one project
  (`avi_th1--e4ebbc7d`, site `e4ebbc7d-…`): raw points 1,207,142 + 2,627,049 +
  6,304,746 = **10,138,937**, all `COMPLETE`/manifest verified with 0
  CRC/malformed/gaps. First watcher pass exposed a batch-import grouping bug:
  `layout.project_for_site` only matched `project.json`, so three same-site
  sessions imported before cataloging landed in three project dirs. Fixed by
  also matching verified scan metadata inside an uncatalogued project dir;
  added regression test; moved sessions into one project and recataloged
  (revision 3, 7 sessions: 3 raw + 3 LIO + merged).
- [x] **Point-LIO tracking (manual reruns at 0.15x, drain 10 s):**
  - walk 1: **323/327 scans (98.78%)**, 13.55 s, path 10.05 m, disp 3.46 m,
    map **484,793** pts, z −0.05..0.25 m, roll −22..−9°, pitch −4.5..28.1°,
    yaw −90..27°.
  - walk 2: **678/682 scans (99.41%)**, 28.49 s, path 23.49 m, disp 17.72 m,
    map **955,014** pts, z −7.21..0.01 m (ends **−7.18 m**), roll −42..−10°,
    pitch −11.5..13.7°, yaw −33..98°.
  - walk 3: **1531/1535 scans (99.74%)**, 64.46 s, path 58.96 m, disp **2.04 m**
    (near loop), map **1,895,159** pts, z −1.34..6.28 m, roll −51..−12°,
    pitch −22..20°, yaw wraps −356..41° (full turn).
  Warnings were only 1 partial scan / non-monotonic sensor event stamps
  (10/17/32); no tracking failures, max odom gaps ≤0.045 s.
- [x] **Auto-LIO throughput fix:** the first watcher pass at default 0.5x
  playback recovered only ~50% of scans because this site's raw stream is
  ~88–97k pts/s (2× the previous walks). `_auto_register_live` now picks
  playback from point density targeting ~13k pts/s (clamped 0.05–0.5) with a
  10 s drain, so future dense site scans complete automatically.
- [x] **3-map merge:** merged session `merged_scans--cfbad007`, **3,334,966**
  points, 3/3 placed: walk 2 transform yaw 85.70°, t (9.063, −5.160, 3.839) m,
  combined 25 cm overlap 0.357; walk 3 yaw 328.10°, t (−0.918, 6.116, −0.886) m,
  overlap 0.420. Overlaps are moderate (drift/tilted acquisition); report in
  `processed/merge/report.json`.
- [x] **Merged site refit + SKP exports:** `site.json` now fitted from
  `merged_scans--cfbad007` (3,331,631 trimmed pts), preserving fitting params:
  **8 trees**, **6 structure planes**, 897 ground faces (66.7% interpolated,
  z −6.56..−0.19), 25 canopy faces (max z 18.17), `site.glb` rebuilt; 4
  `-ground.skp` exports (3 walks + merged) 12.4–13.6 MB each, all reopen with
  openSkp without warnings. Mac suite: **208 passed**.
- [ ] **Caveats to verify in field:** walk 2's −7.2 m Z change may be real slope
  or vertical drift; walk 3 returns within 2 m of its start but there is no
  loop-closure correction; merge overlaps are moderate and fitted trees
  include low/wide guesses (T03–T06). Check grades, trunk diameters and layout
  on site before relying on dimensions.
