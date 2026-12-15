# piScan

piScan is a small toolchain for scanning a property with a **Raspberry Pi 5 + Unitree L2 LiDAR** and turning those scans into usable site geometry on a Mac.

The basic idea is simple:

- **Pi (in the field):** record LiDAR/IMU data and show a live 3D map so you can see what you missed while you’re still there.
- **Mac (at desk):** pull the scan off the Pi, clean it up, combine multiple scans of the same site, and export geometry for design work.

This is for real-world site capture (trees, slope/terrain, rough structure) where a perfect survey model is not the goal — the goal is a useful, dimensionally grounded model you can design from.

## What it’s trying to do

- Capture ground-based LiDAR scans while walking a site (pole-mounted scanner).
- Keep a **live, cumulative** map on the Pi during recording (not just a single scan frame).
- Save the **original raw scan data** (never throw away fidelity for preview speed).
- Work **offline in the field**.
- Combine **multiple scans** of the same site later on the Mac (no GPS required).
- Export results for the existing workflow:
  - **SketchUp via openSkp** (not SketchUp Desktop/Ruby plugins)
  - **Three.js / GLB / point cloud** for web/viewer use
- Make it obvious what was measured well vs. what is guessed/occluded.

## How the system is split

```text
Unitree L2 (LiDAR + IMU)
        |
      Pi 5  -------------------->  Mac
  record + live preview         import + align + reconstruct + export
  (field appliance)             (heavy processing / openSkp / Three.js)
```

### Pi side
The Pi is the scanner appliance. It should:
- talk to the L2
- record raw data safely to SSD
- show a live map/coverage view on a small screen
- let you start/save named scans and add more scans to the same site later

### Mac side
The Mac does the heavier/offline work. It should:
- import completed scans over SSH/rsync
- verify files/manifests
- reconstruct and align sessions (including Multi-Mapcher-based workflows where appropriate)
- produce usable outputs (`.skp` via openSkp, `.glb`/`.ply`, measurements/quality metadata)

## Repo layout

```text
piScan/
  README.md                 # this file (repo overview)
  machine-READMEs/          # detailed machine-specific instructions/specs
    README.md               # shared detailed spec / data contract
    README-PI.md            # Pi build notes
    README-MAC.md           # Mac build notes
  contracts/                # shared schemas/fixtures (Pi <-> Mac contract)
  pi/                       # Pi-side code (capture/UI/server)
  mac/                      # Mac-side code (import/reconstruction/export)
  docs/                     # status/checklists
  samples/                  # small fixtures/samples only
```

## Current status

Early scaffold / work-in-progress, but the transfer path is now real.

- Repo structure and shared contract scaffolding are in place.
- A synthetic contract fixture exists for testing.
- Mac `piscan` CLI implements `verify`, `import` (local + SSH/rsync), and
  `catalog`, with 81 passing tests (plus 80 on the Pi package).
- The Pi can now **write its own sessions**: `piscan-pi record` produces
  contract-v1 sessions (atomic promotion, hashed raw payload) and the Mac
  verifier + importer accept them. Sources are synthetic and replay; live L2
  capture is not implemented.
- The Pi serves a **touch UI** on its loopback port: session list, WebGL point
  cloud preview, New scan and Add to existing, and a live **Stop & save** while
  a capture runs. Static files, no build step, no Node — it runs the same in
  iPad Safari and on the future touchscreen.
- Recording is a **background capture** on the Pi (`POST /captures`), not a
  request: a dropped connection or a closed browser does not interrupt a scan,
  and a systemd stop keeps what was captured.
- On the Mac, every scan lives inside its **project** folder
  (`projects/<slug>--<uuid8>/scans/<session>/`), where a project is the set of
  scans sharing one `site_id`. The Pi keeps scans flat under `scans/`.
- The Mac ↔ Pi pipeline is tested end-to-end: fixture pushed to the Pi,
  listed over SSH, pulled back, hashed, imported, and cataloged; the same holds
  for a session the Pi recorded itself. A second import is a no-op.
- Throughput has been measured against the vendor's real L2 recording
  (~63 000 points/s): the Python path keeps up on the Pi at ~13 % of one core.
  See `docs/l2-benchmark.md`.
- **L2 live capture is written but unproven**: it listens on UDP, decodes from
  the published SDK headers, and records every datagram verbatim alongside the
  decoded frames. The sensor is owned but not connected, so this path has only
  been exercised with synthetic packets. Live mapping (LIO/SLAM) is not
  implemented.
- Reconstruction is **started**: Point-LIO runs offline on the Mac and
  produced a coherent 30 × 34 × 4 m map from the vendor's indoor recording
  (`docs/lio-first-run.md`). Multi-Mapcher and export tooling are still not
  implemented.

See:
- `docs/TODO.md` (master to-do list)
- `docs/status-mac.md`
- `docs/status-pi.md`

## Important constraints (the real ones)

- **Don’t lose scan data.** Raw recordings are the source of truth.
- **No fake “done”.** If something is simulated/unverified, label it that way.
- **No cloud dependency** for scanning/processing.
- **No SketchUp Desktop/Ruby plugin workflow**; use existing openSkp integration.
- **No automatic destructive sync/delete** of scan data.

## Detailed docs

The longer, machine-specific instructions/specs live in:

- `machine-READMEs/README.md` (shared spec + data contract)
- `machine-READMEs/README-PI.md` (Pi)
- `machine-READMEs/README-MAC.md` (Mac)
- `docs/transfer-runbook.md` (Mac ↔ Pi rsync/import pipeline)

Those are more detailed on purpose; this root README is just the plain-English overview.
