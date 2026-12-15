# piScan — Mac implementation instructions

Read [README.md](README.md) first. This document is for OpenCode running on the M1 Pro Mac (32 GB). Mac owns offline processing, imports, Multi-Mapcher, site datum and openSkp/Three.js exports. Pi owns capture and live mapping. Both share project specification/source via separate working directories; see shared README. Do not alter Pi OS or install heavyweight offline dependencies on it. No SketchUp Desktop, Ruby, or camera dependency.

## 1. Scaffold and inventory

Inspect existing `~/Dropbox/PROJECTS/piScan`, existing openSkp/scan-to-CAD tooling, Python, Git, rsync, Docker/VM options and Tailscale. Do not overwrite existing projects. Create `mac/` with `importer/`, `reconstruction/`, `multisession/`, `geometry/`, `exports/`, `cli/`, `scripts/`, `tests/`, `config.example.toml`. Own `contracts/` schema fixtures and document status in `docs/status-mac.md`. Keep a Python venv outside synced folders; pin NumPy/SciPy/Open3D versions that actually support installed macOS/Python/ARM64. Use Linux ARM64 VM/container for dependencies that need Linux. Preserve upstream licenses and pin working commits. Start with small synthetic five-trunk site and two overlapping simulated recordings with known poses, then public Unitree samples and actual Pi recordings.

## 2. SSH/rsync import — implement before hardware

Mac initiates imports from Pi via Tailscale SSH. User configures real Pi username, MagicDNS hostname or tailnet IP, and remote root. Do not assume credentials. Use explicit SSH key setup if not already present; verify normal SSH. Example manual staging commands (replace variables with actual values; use bench data root until SSD configured):

```bash
PI_HOST='your-user@piscan'
PI_ROOT='/mnt/piscan-data'
MAC_ROOT="$HOME/Dropbox/PROJECTS/piScan/app"
mkdir -p "$MAC_ROOT"/{scans,sites,.incoming,derived}
ssh "$PI_HOST" 'hostname; command -v rsync; df -h'
# Read the completed-session index from the Pi helper when implemented.
# For one known completed scan (exact folder basename returned by catalog):
SCAN='avi_redwood_initial--a1b2c3d4'
ssh "$PI_HOST" "test -f '$PI_ROOT/scans/$SCAN/COMPLETE'" || exit 1
mkdir -p "$MAC_ROOT/.incoming/$SCAN"
rsync -avP -e ssh "$PI_HOST:$PI_ROOT/scans/$SCAN/" "$MAC_ROOT/.incoming/$SCAN/"
# Verify immutable capture file hashes using macOS shasum:
(cd "$MAC_ROOT/.incoming/$SCAN" && shasum -a 256 -c manifest.sha256)
```

The shell example is for a trusted manually selected slug; the real importer must validate names/paths and use safe subprocess argument passing. No shell interpolation of user inputs. Implement `mac/scripts/pull-scans` or `piscan import` to enumerate complete entries through the Pi helper, transfer only completed sessions into `.incoming`, validate schema, IDs, complete marker, required files and manifest paths/hashes, and atomically promote on the same filesystem into `projects/<project>/scans/<folder>` only after all checks pass. Never automatically overwrite a completed local scan, delete from Pi, use `--delete`, or import a partial recording. On a duplicate ID with matching immutable hashes, treat as idempotent; with different hashes quarantine/report conflict. Transfer `notes.md` and `attachments/` too, but preserve edited local copies and stage conflicting versions, never silently overwrite. Use rsync partial transfer/resume in staging. Import `project.json` separately as a versioned, read-only catalog snapshot; accept new memberships only with validated IDs, mark missing sessions and allow pulling them. Never overwrite Mac-owned datum/model metadata with Pi catalog. Make a small `piscan catalog` command to list projects, scans, links and import status. Optionally export a small archived scan catalog and approved low-res previews back to Pi after explicit user action; no raw deletion.

Mac and Pi may access shared code via Git or explicitly scoped rsync, but raw sessions travel over SSH; don't transfer via live Dropbox unless user chooses that storage. Example Mac-only source deploy (if using local copies rather than Git): `rsync -avP ./contracts/ "$PI_HOST:~/piScan/contracts/"` after agreement on schema version; do not run bidirectional full-tree sync. Keep credentials outside source. No automatic timer necessary for MVP; expose manual import command and log errors. Test network interruption, partial rsync, hash mismatch, duplicates and attachments preservation.

## 3. Offline reconstruction and Multi-Mapcher


1. Import original LiDAR + IMU recording, validate timestamps/calibration and reproduce the map using full-resolution offline SLAM.
2. Process and align multiple independent sessions with the Multi-Mapcher workflow in section 9A; compare against known manual reference dimensions. Keep original and corrected transforms, and do not promote an unverified merge.
3. Remove noise and vegetation as appropriate; classify terrain vs trunks. Fit cross-sections at arbitrary elevations, preserve lean/taper/irregularity and mark missing circumference.
4. Identify trees with persistent IDs; allow manual correction and selection. Produce cross-section contours and distances at hardware height, including center-to-center and surface-to-surface spans along selected beam axes.
5. Generate simplified editable mesh/solid geometry through existing **openSkp** tooling. Preserve tree IDs and a common origin, units and vertical datum. No SketchUp Desktop dependency.
6. Export `.glb`/`.ply` and measurement JSON from the same geometry for Three.js. Use separate site photos for approximate bark, terrain and vegetation materials. Allow raw scan / construction / presentation modes later.

Example deliverables: `site.skp`, `site.glb`, `site.ply`, `trees.json`, `measurements.json`, `quality.json` and a coordinate-transform manifest. Keep SI meters internally; convert explicitly to the units expected by openSkp and Three.js. Provide fractional-inch formatting only at the display/export boundary. Do not confuse rounded values with sensor accuracy.

### Integration contract (Mac)

Use https://github.com/url-kaist/multi-mapcher as a separate pinned GPL-3.0-only C++/ROS backend, preserving its license and notices. The upstream supported/tested environments are ROS1 Noetic on Ubuntu 20.04 and ROS2 Humble on Ubuntu 22.04; start with the latter in an isolated Linux container/VM on Apple Silicon. ARM64 build, dependencies (PCL, Eigen, GTSAM, yaml-cpp, etc.), and L2 data adaptation are unverified. Do not require a change from the Pi's selected OS/ROS version solely for this offline backend. Pin a working commit and container image after testing. Document license implications if redistributed.

1. Ingest each completed session via SSH/rsync and verify hashes. Replay full-resolution LiDAR + IMU through the selected LIO pipeline. Preserve calibrated sensor-frame, timestamp-associated, motion-compensated scan/keyframe data plus an estimated trajectory; do not feed the final accumulated PCD alone. Validate timestamp association, pose direction, units, extrinsics and gravity alignment.
2. Create a custom upstream-compatible dataset: numbered PCD frames (or supported binary XYZ/XYZI), a TUM-format estimated trajectory (`timestamp tx ty tz qx qy qz qw`), and generated dataset YAML using `input_type: legacy`. Verify scan ordering and timestamp matching against the pinned upstream version. Save source scans and optimized trajectories separately.
3. Run `mode: single_session` per recording, starting with upstream `s2sub.yaml`. Inspect optimized trajectory, `after/global_map.pcd`, `after/scan_references.csv`, `comparison.txt`, and `after/pose_graph.g2o`. Require accepted intra-session loop constraints; upstream rejects odometry-only graphs for multi-session optimization. A failed session needs review, a more suitable capture or another verified registration route; never manufacture loop edges.
4. Run `mode: multi_session` on the verified `after/` result directories with `input_type: result`. The first session is the central map. Inspect `alignments.txt`, `inter_session_loops.csv`, `comparison.txt` and `merged_before.pcd` / `merged_after.pcd`. Try `sub2sub.yaml` only if useful; it is more compute-intensive. Ground-truth iSAE evaluation is optional and requires independent reference trajectories; do not use estimated poses as ground truth.
5. Quality gate: compare inter-session residuals, accepted match distribution, overlap coverage, visually colored session overlays, cross-sections at hardware height, and independent measured control distances. Check for double trunks, incorrect tree associations, vertical offsets and local distortion. Metrics alone do not prove alignment. Allow user-selected corresponding landmarks and a separate rigid registration fallback (e.g., Open3D global registration followed by ICP) if appropriate, subject to the same validation. Reject/flag ambiguous alignment, rather than forcing a merge.
6. Keep a persistent site datum and tree IDs. The first approved model fixes the export frame; Multi-Mapcher may optimize poses, including the central session. Re-anchor the optimized result to the established datum using stable reference geometry/control points, preserving a versioned transform. Report changes in geometry separately from global frame changes; never silently move existing designed structures. If the site has changed physically, preserve per-session observations and flag changes instead of averaging them away.
7. Publish only an approved map version for trunk fitting, terrain reconstruction, openSkp `.skp` export and Three.js `.glb` / point cloud export. Preserve old versions for repeatability and comparison. No SketchUp Desktop or Ruby dependency.

### Backend setup and execution milestones

Clone upstream in a Mac-local external dependency directory (not into shared Git/Dropbox source):

```bash
mkdir -p "$HOME/piScan-deps"
git clone https://github.com/url-kaist/multi-mapcher.git "$HOME/piScan-deps/multi-mapcher"
cd "$HOME/piScan-deps/multi-mapcher"
git rev-parse HEAD
```

Read pinned checkout README and `docs/USAGE.md`; follow its ROS2 Humble/Ubuntu 22.04 build instructions inside ARM64 Linux container/VM, recording exact dependencies, commit and image digest. Do not assume native macOS build or blindly copy ROS1 instructions. Build and run one upstream sample end-to-end first. Create `mac/multisession/Dockerfile` or a documented VM bootstrap and `mac/scripts/multimapcher` wrapper after proving commands; wrapper must generate YAML from validated inputs, mount session inputs read-only and output workspace writable, run upstream single-session then multi-session modes, log stdout/stderr/exit code, collect artifacts and parse quality metrics. If ARM64 fails, document the actual compile error and test an x86_64 VM/emulation only if practical; do not claim support until verified. Keep a fallback rigid-registration backend isolated (manual correspondences/global registration + ICP) for sessions without acceptable intra-session loop constraints; don't fabricate edges. No GPS required. Multi-Mapcher is not a generic finished-PCD merger. Preserve timestamped individual scans and estimated poses, verify TUM convention and per-frame calibration. Use source data; don't invent a trajectory from the merged point cloud. Save config and provenance in each run directory.

### Project workspace

A **project** is the set of scans sharing one `site_id`. The project name comes
from its first scan and the ID persists. On the Mac every scan lives inside its
project folder, so `projects/` *is* the grouping — there is no separate flat
`scans/` tree and no separate `sites/` tree:

```text
DATA_ROOT/
  projects/<first-scan--id>/
    project.json                 # membership, revision, anchor (derived, not capture data)
    scans/<named-session--id>/   # immutable captured files, mutable notes/assets
    exports/                     # future .skp / .glb / measurements
  derived/projects/<first-scan--id>/
    site-state.json              # approved datum, persistent tree IDs and revision
    inputs.json                  # session UUIDs, relative paths, capture hashes
    sessions/<session-id>/       # per-frame PCD, TUM trajectory, single-session result
    registrations/<run-id>/      # YAML, logs, poses, transforms, quality, merged maps
    models/<version>/            # accepted SKP, GLB, PLY, measurements, QA
```

`inputs.json` is a manifest, not copies of all raw scans. All selected scan folders remain independently accessible for notes, photos and measurements. A group can select multiple saved scans, process all complete members by default, or explicit subset. If missing member, show status and permit import; never pretend it is present. Adding a later session creates a new registration run from original individual results, not repeated merge of a lossy combined map. Keep accepted model versions and transforms stable. Inspect/approve registration with colored session overlay, hardware-height trunk slices and independent measured distances. Reject false matches, no overlap, double trunks or changed physical surfaces; preserve older model.

## 4. Proposed CLI (implement, don't claim already exists)

`piscan import --host <user@host> --remote-root <path> --data-root <path>`; `piscan catalog`; `piscan reconstruct --session <uuid>`; `piscan align --site <uuid> [--sessions <uuid,...>]`; `piscan review --run <uuid>`; `piscan approve --run <uuid>`; `piscan export --site <uuid> --version <id>`. Use `--dry-run` for transfer planning, test paths, and noninteractive machine-readable status. Provide real `--help`, sample commands and exit codes. Make review/approval explicit; no automatic replacement of existing SketchUp models. Export via existing openSkp only; discover local API/CLI, round-trip and check units before claiming integration. Geometry internal SI meters, explicit axis/scale conversion for SKP and GLB; retain stable site frame and tree IDs. Display inches to 1/16 only as rounding, not guaranteed measurement accuracy. Use separate photos for approximate Three.js presentation aesthetics; no camera added to hardware.

## 5. Tests and acceptance


- Before hardware: build upstream in isolated Linux, reproduce one documented dataset workflow, then generate synthetic overlapping five-trunk hillside sessions with known transforms and controlled noise/occlusion. Test the custom L2-format adapter. Verify that insufficient overlap and repeated-trunk ambiguity do not produce an accepted merge.
- Hardware: scan the same area twice with different starting positions/headings and partial overlap; repeat after restarting the Pi. Compare individual and merged maps at multiple trunk elevations against known dimensions; include a deliberately nonoverlapping negative test. Later test a third scan and changed site conditions.
- Acceptance: merge independently recorded overlapping scans without GPS, keep all raw data, improve usable coverage without obvious duplicated/distorted trunks, preserve approved site datum and IDs, expose uncertainty, and export consistently via openSkp and Three.js. No fixed accuracy guarantee until tested. Critical fabrication dimensions remain field-verified.

Upstream documentation: https://github.com/url-kaist/multi-mapcher/blob/main/docs/USAGE.md ; paper DOI https://doi.org/10.1109/TIV.2025.3635064 .

- [ ] Verify Mac importer with actual Pi simulator recording and site catalog, including a second separately named scan and notes/attachments.
- [ ] Run sample Multi-Mapcher workflow and document reproducible build and command line; record ARM64/VM limitations. If unable to build, implement adapter fixture tests and report backend blocked, not done.
- [ ] Validate synthetic known-transform registrations, no-overlap and repetitive-tree rejection; verify actual field scans later. Preserve first site frame when subsequent scans are added.
- [ ] Generate actual editable openSkp `.skp`, matching `.glb`, `.ply` and measurement/quality JSON from accepted synthetic or sample geometry. Test scale, origin, IDs and cross-section math. Mark simulation clearly. Critical hardware/fabrication dimensions require field verification.
- [ ] Document working CLI, fixture paths, exact tested commands and unresolved hardware work in `docs/status-mac.md`.

Upstream sources: https://github.com/url-kaist/multi-mapcher ; https://github.com/url-kaist/multi-mapcher/blob/main/docs/USAGE.md ; https://github.com/unitreerobotics/point_lio_unilidar ; https://www.open3d.org/docs/ . See shared README for additional references.
