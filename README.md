# piScan

piScan is an offline site-capture and reconstruction pipeline built around a
**Raspberry Pi 5 + Unitree L2 LiDAR**. It records real LiDAR/IMU scans in the
field, verifies and transfers them to a Mac, registers each scan into a map,
combines multiple scans into a merged site map, fits terrain/trunks/structures,
and exports geometry to the Mac web viewer and SketchUp via openSkp.

It is made for real-world property/landscape capture — a front yard, trees,
slopes, sheds, fences, interior rooms — where the goal is a **faithful,
dimensionally grounded reference model you can design over**, not a survey-grade
or photorealistic recreation. Raw LiDAR remains the source of truth; every
derived artifact is separate and reproducible from it.

---

## What piScan does today

### Field capture — Pi 5 + Unitree L2

- **Live L2 capture over dedicated Ethernet.** The Pi talks directly to the
  Unitree L2 on `eth0` (`192.168.1.2` ↔ sensor `192.168.1.62`), receives the
  raw UDP packet stream, validates CRC/sequence gaps, and records:
  - the original packet datagrams (`raw/packets.bin`), and
  - decoded sensor frames (`raw/frames.bin`).
- **Raw data is immutable.** Every completed session is sealed with
  `metadata.json`, a sorted SHA-256 manifest and `COMPLETE`; the Mac verifies
  the full contract before importing. Mac processing never rewrites raw scans.
- **Local touch UI and kiosk.** The Pi serves a 1024×600 touch interface on
  loopback: session list, point preview, New scan / Add to existing project,
  background recording, Start / **Stop & save**, big touch controls, dedicated
  bottom `◀`/`▶` scroll rails, and a built-in on-screen keyboard with
  5-point multi-touch support.
- **Capture is a background job.** Closing a browser or losing network does
  not stop a recording; a systemd stop saves what was captured.
- **Works offline.** Capture, local storage and the local UI do not depend on
  Wi-Fi, Tailscale or the internet. A dedicated `piscan-sensor` NetworkManager
  profile keeps `eth0` up for the L2 even when the home Wi-Fi is unavailable.
  The Mac watcher simply retries when the Pi is unreachable and imports once
  it returns.
- **Pi Studio mirror.** When the Pi and Mac can reach each other, a Mac
  LaunchAgent publishes a read-only project snapshot to the Pi every 10 s
  (`piscan-web` on loopback `5199`). The kiosk dock switches between
  **Capture** (`8787`), **Studio** (`5199`) and **⌂ Desktop**. The Pi Studio is
  a mirror only; Mac remains the processing authority.
- **Power/telemetry logging.** `piscan-power` logs 1 Hz pack voltage, Pi
  temperature/throttle flags, CPU and capture state to CSV for field battery
  and thermal checks.

### Mac ingestion and processing

- **Watch/pull pipeline.** The Mac LaunchAgent polls completed Pi sessions over
  SSH/rsync (with exponential backoff up to 120 s), verifies manifests, imports
  them into the project store, catalogs projects and runs automatic processing.
- **Projects.** A project is the set of scans with the same `site_id`.
  On the Mac, each project owns:
  - original scans under `scans/<session>/` (immutable),
  - `project.json` and project membership,
  - `inbox/` for uploads/drops,
  - `exports/` for `.skp` files and `index.json`,
  - `processed/` for derived Point-LIO and merge reports,
  - fitted site outputs `site.json`, `site.glb`, and the 2D plan derived from
    `site.json`.
- **Point-LIO registration.** `piscan lio reconstruct` converts the native
  packet log into a registered map with an offline pinned Point-LIO container.
  It produces:
  - a full 6-DOF trajectory (`trajectory.json` / `.csv`, quaternion poses),
  - a registered `map.pcd`,
  - a quality report (`report.json`) with scan/pose coverage, gaps, map bounds
    and warnings,
  - a derived session **`<original> (Point-LIO registered)`** with
    `frames.map_source = "point-lio-registered"`.
  Raw capture sessions are never overwritten.
- **Automatic multi-scan merge.** When a project has two or more registered
  maps, `piscan merge` / the watcher creates a derived **`Merged scans`**
  session (`frames.map_source = "merged-registered"`) by rigid Z-up map
  registration:
  - 2D occupancy FFT correlation for yaw/XY candidates,
  - 3D nearest-neighbour candidates for Z offset,
  - local Nelder-Mead refinement,
  - acceptance only when **both directions** have sufficient overlap within
    25 cm.

  Every transform, overlap metric and unplaced scan is recorded in
  `processed/merge/report.json`. A new registered scan automatically refreshes
  the merged session.
- **Fitted site model.** `piscan site build` / automatic processing fits an
  exterior site into `site.json` + `site.glb`:
  - ground surface (CSF or lowest-return heightfield),
  - tree trunks with measured per-slice radial profiles,
  - canopy surface,
  - fitted structure planes,
  - parameter provenance in `fitting`.

  When a merged map exists, it is the **preferred source** for the fitted site,
  2D plan, `site.glb` and linked site export. Automatic merged refits preserve
  the existing `fitting` parameters and skip when the site is already current.
- **HouseCapture interior import.** A dropped 3D Model Anything / HouseCapture
  bundle in the project inbox can be promoted into the canonical interior
  model (`model/scene.json`, measurements and objects). A real kitchen bundle
  import has been tested; LiDAR interior wall/plane reconstruction is not built
  yet.
- **Inbox ingestion.** Projects expose `inbox/piscan/`,
  `inbox/3d-model-anything/`, `inbox/photos/` and `inbox/other/`. Uploads and
  filesystem drops are hashed, detected and registered without touching the
  source files. HouseCapture imports are implemented; photo sets, drone
  photogrammetry, meshes, point clouds and Gaussian splats are detected and
  reserved for future adapters.

### Viewing and export

- **Mac web app** (`piscan serve`, localhost `5199` by default):
  - project browser and session/source tables,
  - **Point cloud** preview,
  - **3D model** tab with registered/merged sources:
    - **Surface** — locally reconstructed scan-surface triangles,
    - **Detail** — measured returns away from mesh vertices,
    - **Trunks** — 48-sided section-fitted tagged trunks in the viewer
      (32-sided rings in SKP),
    - **Ground** — smoothed terrain grade,
    - **Paths** — placed Point-LIO trajectories per source,
    - **Points** — registered XYZ overlay,
    - **Cut above** — absolute Z section slider,
    - **Top view** — orthographic top view,
  - **2D plan** derived from `site.json`,
  - **Fitted site** view from `site.glb` (separate from the detailed scan
    surface),
  - site fitting/refit controls, inbox, export list and health status.
- **Automatic SKP exports.** Every `point-lio-registered` and
  `merged-registered` session gets its own cached SketchUp file:
  - exterior maps → **`<session>-ground.skp`**:
    - triangulated measured scan surface,
    - smooth terrain grade constrained by low returns and recorded paths,
    - separate tagged round trunks (`Tree T01`, …) with 32-sided rings,
    - tags/layers allow isolating **Scan context**, **Ground**, and each tree,
  - interior maps → **`<session>-surface.skp`**,
  - existing older exports (`-site100.skp`, `-voxel50.skp`) are preserved on
    disk.

  Exports are recorded in `exports/index.json` and skipped when already current
  for the source map. `piscan export --mode surface|site|voxel|auto` can also
  run explicitly.
- **Walk project example (2026-12-18):**
  - two real walking scans plus a merged map,
  - three exterior SKPs: two LIO-registered scan surfaces and one merged
    surface,
  - fitted site refit from the merged map: 10 trees, 6 structure planes,
    722 ground faces, 343 canopy faces, `site.glb` and 2D plan updated from
    the same merged fit.
- **Validation/quality.** All outputs carry explicit provenance and quality
  data. `piscan verify` checks contract/v1 manifests; every derived session
  passes the same metadata contract; tests cover surfaces, trunks, terrain,
  merge registration, site documents, web API/UI, transfer and Pi records.

---

## How the pipeline is split

```text
Unitree L2 (LiDAR + IMU)
        │ UDP over dedicated Ethernet
        ▼
Raspberry Pi 5 ── local storage (raw/packets.bin + raw/frames.bin)
  capture daemon + touch kiosk
  local UI :8787 / Studio mirror :5199
        │
        │ Mac polls completed sessions over SSH/rsync
        ▼
Mac
  verify → import → catalog/project
        │
        ├─ Point-LIO → registered map + full 6-DOF trajectory
        ├─ multi-scan merge → Merged scans + merge report
        ├─ exterior site fit → site.json / site.glb / 2D plan
        ├─ scan surface/trunks/ground → -ground.skp / -surface.skp
        └─ web viewer + exports + read-only Pi mirror
```

The Mac is the processing authority; the Pi never edits Mac state. The Pi can
capture and save entirely offline and transfers when connectivity returns.

---

## Field setup and offline operation

- **L2 network:** dedicated `eth0` link, host `192.168.1.2/24`, sensor
  `192.168.1.62`; `pi/scripts/sensor-net.sh --check/--plan/--apply` manages
  the non-gateway `piscan-sensor` profile. Do not use the 240 W inverter’s
  USB-C PD outlet for the Pi — it sags; use the Pi AC supply via the inverter
  splitter.
- **Battery telemetry:** `piscan-power` records pack voltage, temperature,
  throttle bits, CPU frequency and capture state. Measured walking test:
  `EXT5V` minimum ~5.13 V and zero throttle flags while capturing with L2.
- **Touchscreen:** 1024×600, 5-point multi-touch; labwc mouse emulation off,
  mapped to the HDMI touch output; Chromium kiosk with touch events; custom
  on-screen keyboard implemented in `touch-keyboard.js`.
- **Network independence:** `piscan-pi` and `piscan-web` services do not wait
  on `network-online.target`/`tailscaled`; capture works with the Wi-Fi off.
  The Pi Studio mirror is naturally stale until the Pi reconnects; local
  capture/UI keeps working.

---

## Repo layout

```text
piScan/
  README.md                     # this overview
  machine-READMEs/              # detailed Pi/Mac build and data-contract notes
  contracts/                    # JSON schemas + fixtures (metadata/site/etc.)
  pi/
    piscan_pi/                  # recorder, live L2 UDP capture, config, verify,
                                # local API, touch UI, Studio mirror, points codec
    scripts/                    # service/kiosk/net/power/watcher helper scripts
    systemd/, kiosk/            # Pi service units and installers
    tests/                      # Pi-side test suite
  mac/
    piscan/
      lio.py                    # native packet log -> Point-LIO map/trajectory
      merge.py                  # multi-scan map registration + Merged scans
      reconstruct.py            # ground/trunks/canopy/structure fitting
      scan_surface.py           # triangulated registered scan surface
      stems.py                  # round section-fitted trunks
      terrain.py                # smoothed grade / path-aware terrain
      site.py, site_document.py # site.json / site.glb / 2D plan fit
      skp_export.py             # openSkp SKP export + auto-export listener
      scan_model.py             # 3D model PSM1 payload for the web viewer
      web.py, cli.py            # Mac web server + CLI
      pull.py                   # Mac watcher import/auto-processing
      ui/                       # vanilla ES modules + vendored Three.js viewer
    scripts/                    # publish/sync/watch/install scripts
    tests/                      # Mac test suite
  docs/                         # status, field notes, benchmarks, architecture
  samples/                      # small fixtures/samples only
```

---

## One-command installer

From a checkout on the Mac, run the interactive global installer:

```bash
./install.sh            # configure/install Mac + Pi
./install.sh --dry-run  # show the plan without changing anything
./install.sh --run-tests # also run both test suites at the end
```

It prompts for:

- **Pi SSH connection** (host/IP, user, port, optional identity file, and a
  local SSH host alias such as `piscan`);
- **where files should be installed on the Pi** (source/docs checkout);
- **where Pi scan data should live**;
- **where piScan files should be installed on the Mac** — the Mac `app/`
  data root is created inside that path;
- the Pi and Mac virtualenv paths (defaults: `~/.venvs/piscan` and
  `~/.venvs/piscan-mac`).

It then copies the checkout to the chosen paths, creates/updates both
virtualenvs, installs the Python packages, creates a Pi config if missing
(or preserves/updates the existing one), installs the Pi capture/studio/power
systemd services and touchscreen kiosk, and installs the Mac watcher and
publish LaunchAgents for the selected paths and SSH alias. It does not delete
scan data or change SSH/Tailscale/RustDesk service settings; it only adds the
chosen SSH alias to `~/.ssh/config` if it is not already configured.

---

## Quick start

### On the Pi

```bash
# Live L2 capture from the touch UI (Capture app), or CLI:
~/.venvs/piscan/bin/piscan-pi capture --name "Front yard - walk 1" --source live

# Check/config and testing
~/.venvs/piscan/bin/piscan-pi config
~/.venvs/piscan/bin/pytest -q pi/tests
```

Services: `piscan-pi` (loopback API/UI `8787`), `piscan-web` (Studio mirror
`5199`), `piscan-power` (telemetry CSV). Kiosk autostart launches `piscan-kiosk`
on the touchscreen; `⌂ Desktop` exits Chromium to the normal desktop.

### On the Mac

```bash
# One polling pass / continuous watcher (normally the LaunchAgent runs this)
~/.venvs/piscan-mac/bin/piscan pull --data-root app --host piscan \
  --remote-root /home/brain/piscan-test-data

# Manual reprocessing
~/.venvs/piscan-mac/bin/piscan lio reconstruct --data-root app \
  --session <scan-folder> --play-rate 0.3 --drain-seconds 10 --no-site
~/.venvs/piscan-mac/bin/piscan merge --data-root app --project <project> --force
~/.venvs/piscan-mac/bin/piscan site build --data-root app --project <project>
~/.venvs/piscan-mac/bin/piscan export --data-root app --project <project> \
  --mode surface

# Local Mac web UI
~/.venvs/piscan-mac/bin/piscan serve --data-root app --port 5199
```

The watcher normally handles the whole chain automatically: import →
Point-LIO register new live scans → merge multi-scan maps → refit exterior site
from merged map → export SKPs for registered/merged maps. Logs:
`~/Library/Logs/piScan/watch.log`, `publish.log`.

---

## Testing

```bash
# Mac
cd piScan
PYTHONPATH="$PWD/mac:$PWD/pi" ~/.venvs/piscan-mac/bin/python -m pytest -q mac/tests

# Pi
ssh piscan 'cd ~/Documents/piScan && ~/.venvs/piscan/bin/pytest -q pi/tests'
```

Current full Mac suite: **207 passing**; Pi package suite is tested separately.
Tests cover contracts/manifests, importer and pull state, Pi recorder/replay/
capture, Point-LIO pipeline helpers, map merge/registration, exterior site
fitting, scan surface/stems/terrain, SKP export, scan-model API/3D UI and web
project endpoints.

---

## Current limits / not built yet

These are the real boundaries; don’t mistake them for finished features:

- **No live LIO/SLAM on the Pi.** The Pi records raw data and shows a point
  preview; full registered maps and the 3D scan surface are processed on the
  Mac and mirrored back when connected.
- **No loop closure or global bundle adjustment.** Multi-scan merge is rigid
  map-overlap registration; walking drift (including vertical drift) can remain
  in the merged map and inherited scan surface. Check critical dimensions on
  site.
- **Fitted site geometry is still heuristic.** Tree/trunk/canopy/structure
  detection can confuse foliage, posts, walls and roofs; the fitted
  `site.json`/plan is an estimated reference, while the scan-surface SKP shows
  measured points without CAD interpretation.
- **Photos / external data:** `inbox/photos/` and other external formats are
  detected/registered, but photogrammetry, splat training/rendering and
  photo/Ollama semantic classification are not implemented yet. HouseCapture
  interior import is implemented.
- **Storage/field hardware:** local Pi storage is the current capture target;
  an external SSD is not automatically required by the software. Pi OS,
  SSH/Tailscale, RustDesk and public listener settings are intentionally left
  untouched.

---

## Detailed docs

- `docs/status-mac.md`, `docs/status-pi.md` — exact tested/simulated/untested
  state and field measurements
- `docs/TODO.md` — active roadmap
- `docs/site-json.md`, `docs/reconstruction.md` — fitted geometry contracts
- `docs/skp-export.md` — SKP modes, scan surface/trunks/ground, openSkp notes
- `docs/3d-model.md` — 3D model sources, layers, controls and payload
- `docs/lio-first-run.md` — Point-LIO setup and verification
- Merge details: `processed/merge/report.json` in each multi-scan project
- `docs/external-data.md` — inbox/external data architecture and reserved
  formats
- `docs/transfer-runbook.md`, `docs/pi-studio-kiosk.md` — Pi/Mac workflow and
  kiosk details
- `machine-READMEs/` — machine-specific build and contract references
