# piScan — shared project specification

**Read this first on both machines.** Then read [README-PI.md](README-PI.md) on the Pi and [README-MAC.md](README-MAC.md) on the Mac. These three documents supersede the prior README; commands named `piscan` below are proposed interfaces to implement, not installed tools. Hardware and software compatibility must be tested, not assumed.

## OpenCode instructions (both agents)

Scaffold now, without waiting for the L2. Inspect existing files and installed software first; preserve working configuration and user files. Build runnable fixtures, tests, and actual documented commands, not empty placeholder modules masquerading as completed implementations. Work in separate machine-owned directories and report blockers in `docs/status-pi.md` or `docs/status-mac.md`. Neither agent changes the shared contract without documenting the change and coordinating with the other. No destructive operations, OS reflash, credential changes, public listeners or automatic deletion. Do not install large system dependencies blindly. Keep an explicit checklist of tested vs simulated vs untested features. Use the existing openSkp tooling; do not replace it with desktop SketchUp.

## 1. Objective

Walk a property with a pole-mounted scanner, capture tree trunks and hillside geometry from the ground, and produce an editable SketchUp site model. Replace the preliminary climbing trip used to measure tree spacing, lean, taper and cross-sections at hardware height whenever the scan has adequate coverage. Preserve the existing design workflow: design in SketchUp using **openSkp exclusively**; reuse the site geometry for Three.js client presentations.

The target is useful, dimensionally grounded design geometry. Display dimensions to the nearest 1/16 inch where appropriate, but do not imply the L2 or SLAM map is accurate to that tolerance. Verify critical connection and fabrication measurements in the field before installation. Mark occluded or poorly measured areas explicitly rather than inventing geometry.

### Non-negotiable requirements

- Always-on cumulative, registered live 3D preview while recording; show overlap, coverage, tracking health and missed areas.
- Preserve original full-resolution LiDAR and IMU data with timestamps; never downsample the master recording to improve preview speed.
- Offline field operation; no cloud service required for scanning or processing.
- No RGB camera on the scanner. Separate photographs can guide approximate materials, bark and foliage for presentations.
- SketchUp interoperability via openSkp only. No SketchUp Desktop, Ruby plugins or proprietary desktop workflow.
- Heavy reconstruction, multi-session alignment and export run on the M1 Pro Mac (32 GB RAM); the Pi is a data acquisition and live-preview appliance.
- Multiple independent recordings of the same site must be mergeable offline. No GPS/GNSS or extra positioning hardware is required for the baseline design; maintain a stable local site datum and preserve every session independently.
- Remote development from iPad via Tailscale + SSH and RustDesk. Both must work after a reboot, with the Pi connected to home Wi-Fi or Ethernet. OpenCode is already running on the Pi; keep Raspberry Pi OS and existing installed software.

## 2. Hardware and connections

| Part | Role |
|---|---|
| Raspberry Pi 5, 8 GB (CanaKit) | ARM64 compute, Ethernet, Wi-Fi, USB 3 |
| Active cooling, case, microSD, wall PSU | Bench development; use suitable ventilation for field housing |
| Unitree L2 and supplied adapter/cables | LiDAR and IMU over Ethernet UDP; separate sensor power |
| Compact HDMI touchscreen | Always-on live map; USB touch, power as required |
| External USB 3 SSD (500 GB starting point) | Original recordings and previews |
| Pole and mount | Rigid sensor mounting, strain relief, clear field of view |
| Portable battery and regulators | Later field power; consider existing Makita 18V LXT batteries |

Power is not delivered by Ethernet. Verify actual L2 voltage/current, cable pinout, Pi 5 USB-C current requirements, touchscreen load and SSD peak draw before buying field-power hardware. If using Makita, include a fuse, suitable low-voltage cutoff and correctly rated regulators. Start with supplied wall adapters.

## 3. Networking: bench mode vs field mode

### Bench / remote development mode (before L2 arrives)

```text
iPad (Tailscale + SSH + RustDesk)
              |
          tailnet
              |
Home router ---- Wi-Fi or Ethernet ---- Pi 5
                                  |
                             screen / SSD (when available)
```

Pi Ethernet uses DHCP from the router. Set a DHCP reservation if convenient. Enable Wi-Fi as a second tested management path. Suggested hostname `piscan`; normal non-root account (e.g. `scanner`). No public port forwarding.

### Field / sensor-connected mode

```text
L2 LiDAR + IMU ---- direct Ethernet UDP ---- Pi 5 ---- USB3 SSD
                                              |
                                         HDMI + USB touch
                                              |
                                   Wi-Fi / Tailscale / SSH
                                   when a network is available
```

Pi's Ethernet port becomes the dedicated sensor link. Wi-Fi remains the management/transfer connection. An optional USB Ethernet adapter or isolated switch can be added later if simultaneous wired router and sensor connections are useful; not needed initially.

The L2 defaults discussed previously are sensor `192.168.1.62`, host `192.168.1.2/24`, sensor port `6101`, host receive port `6201`. Treat these as provisional until confirmed in the shipped firmware/SDK configuration. Avoid overlapping the sensor subnet with the home Wi-Fi LAN: reconfigure the sensor to an unused private subnet if supported. Do not set a default gateway on the sensor-only interface. Keep router DHCP and sensor static profiles separate; switch profiles locally or from the already-tested Wi-Fi session, not from an SSH connection that depends on the interface being changed.

## 5. Software architecture

```text
Unitree L2 UDP (or replay / simulator)
                 |
       UniLiDAR SDK2 adapter
                 |
       decoded LiDAR + IMU events
           /                 \\
 raw recording worker     live LIO / SLAM
           |                 |
   SSD original data      bounded voxel map + pose
           |                 |
           |             WebSocket -> local Three.js UI
           |
       SSH / rsync -> Mac
           |
   offline LIO -> Multi-Mapcher session alignment -> segmentation
           |
  canonical site model + confidence / coverage
       /             |              \\
 openSkp .skp     GLB / PLY       measurements JSON
                 Three.js
```

Candidate components:

- Unitree SDK2 (C++/ARM64): packet decoding and sensor timestamps.
- ROS 2 (candidate, not mandatory; see Pi README): PointCloud2 and IMU message transport, replay and rosbag2 recorder; confirm topic names and per-point timing in driver.
- Unitree official Point-LIO (reference implementation), ROS2-compatible Point-LIO port or another compatible LIO implementation for live mapping. Benchmark on the Pi; verify IMU extrinsics, time units and frames.
- Python/FastAPI or another lightweight local service: scan sessions, health, disk space, map updates and status.
- Three.js + TypeScript: touch-friendly web UI; Chromium kiosk on the Pi. Use batched binary point updates rather than full map JSON; render with bounded point count and voxel decimation.
- Mac: Open3D / NumPy / SciPy for point cloud analysis; Linux ARM64 VM/container if needed for mapping dependencies; existing openSkp integration for native `.skp` exports.

Recorder and preview must be isolated. Preview queues may drop stale updates; the raw recorder must not silently lose data. Track packet sequence gaps where available, write errors, queue pressure and timestamp discontinuities. Keep sensor-native timestamps, per-point timing, IMU data, calibration/extrinsics and host receive times. Ideally capture original UDP packets too (PCAP or equivalent), in addition to decoded ROS messages, so future decoders can replay old sessions. Use bounded buffers; explicit disk-full and sensor-disconnect behavior; safe close and recovery after interruption.

## Shared source and independent development

The authoritative shared project folder on Mac is `~/Dropbox/PROJECTS/piScan`. On Pi use `~/piScan` as a local working copy. The user wants both OpenCode instances working simultaneously. Prefer a private Git repository with separate worktrees/checkouts and branches `pi-dev` and `mac-dev`; use Dropbox for sharing documents/source snapshots and approved exports, not as a live Git database. If a shared folder is already mounted on Pi, use it for exchanging docs and artifacts, but keep builds, environments and live recording local. Do not assume a Linux Dropbox client is available on ARM64. SSH/rsync can exchange machine-owned source directories until Git is set up. Never synchronize an entire active checkout bidirectionally with `--delete`. Both agents read the same version of `contracts/` before building. Mac agent owns shared schemas and compatibility tests; Pi agent proposes changes in its status file. Keep the shared contract stable and backward compatible.

```text
piScan/
  README.md                 # shared requirements and data contract
  README-PI.md              # Pi agent implementation instructions
  README-MAC.md             # Mac agent implementation instructions
  contracts/                # JSON schemas, fixture manifests, protocol version
  pi/                       # Pi-owned driver, recorder, live SLAM, API, UI, services
  mac/                      # Mac-owned import, reconstruction, Multi-Mapcher, exports
  samples/                  # small synthetic and licensed test fixtures
  docs/status-pi.md
  docs/status-mac.md
  .gitignore
```

Runtime data lives outside source control. On Pi use `/mnt/piscan-data/` on the SSD; during bench tests use an explicitly configured local test root such as `~/piscan-test-data`. On Mac default `~/Dropbox/PROJECTS/piScan/app/`; configurable to Dropbox if the user wants raw scans synced. Keep raw data, build caches, venvs, secrets, upstream datasets and generated models out of Git. Both agents can access the same project docs, but must not edit the same runtime files.

## Mandatory scan selection and storage contract (v1)

Home screen: two prominent actions, **New Scan** and **Add to Existing**; also Saved Scans and Settings. New Scan asks for a user-specified name (required), optional notes, then starts a new site group named from that first scan. Add to Existing opens a searchable list of previous saved scans with name, date, site, completion status and optional thumbnail. Select one or more prior scans from the same site, then enter a name for the NEW scan. The existing site's name and ID stay unchanged. If the selection spans different groups, refuse automatic grouping and explain; a Mac-side explicit review can link groups later. No need to re-record or copy previous scans; no GPS. Allow cached catalog entries for prior scans that are archived on Mac, clearly marked as reference-only. On Pi, all new scans ALWAYS get their own folder, never nested inside the first scan or concatenated into its raw file. Site/group directories are automatically named from the initial scan and hold a manifest of linked sessions, not duplicate raw data. The Mac resolves the manifest and creates a group processing workspace containing references to all selected originals and derived results.

A **project** is the set of scans sharing one `site_id`; the Mac keeps each
project in its own folder with its scans inside it (see the Mac README). On the
Pi, scans stay flat under `scans/` because that is the capture appliance's
write path.

Example (Pi):

```text
DATA_ROOT/
  scans/
    avi_redwood_initial--a1b2c3d4/
      metadata.json
      raw/                  # lossless original LiDAR and IMU recording
      packets/              # native UDP packets if supported
      preview.ply           # downsampled registered map
      trajectory.csv        # timestamped live estimated trajectory
      coverage.json
      notes.md              # editable, optional user notes
      attachments/          # arbitrary photos, measurements, documents
      manifest.sha256       # immutable capture files only
      COMPLETE
    avi_redwood_north_side--e5f6a7b8/
      ... same layout ...
  .incoming/                # Mac-only incomplete imports
```

Naming: store exact human-readable name in metadata; filesystem slug is sanitized (no separators, traversal, reserved names, control chars); append UUID suffix and retry on collision. Use full UUID in metadata, not the short suffix as identity. Duplicate display names allowed, disambiguate by date and ID. Never overwrite existing folders. On creation use a staging folder on the same filesystem, or visible folder with `IN_PROGRESS`; finalization is atomic and writes `COMPLETE` last after flushing, checking recordings and hashing immutable capture files. Incomplete sessions remain recoverable and clearly labeled; never automatically discard or process them. Scan names are chosen before capture; allow display-name edits via mutable catalog metadata without renaming immutable paths or modifying hashed capture metadata. Names and site IDs remain stable across transfers. Notes and attachments are mutable and excluded from capture manifest; preserve their edits separately. No automatic remote overwrite of user files.

### Manifest schemas to scaffold first

`metadata.json` (immutable once finalized): `schema_version: 1`, `session_id` UUID, `site_id` UUID, `name`, `created_utc` ISO8601 UTC, `started_utc`, `ended_utc`, `linked_session_ids` array of UUIDs (selected prior scans; empty for New Scan), `source` (live/replay/synthetic), `device`, `firmware`, `driver_version`, `calibration`, `frames`, `units: m`, `timebase`, `point_count`, `imu_count`, `packet_gaps`, `status`, `raw_format`, `raw_files`. Include sensor-native timestamps, per-point time, IMU calibration/extrinsics, sequence gaps and host receipt times. File paths are relative and must remain within session directory. Keep scan metadata separate from mutable `notes.md`.

`project.json` (Mac-derived project catalog, versioned; the earlier
Pi-side `site.json` shape is kept in `contracts/site.schema.json`): `schema_version: 1`, `site_id`, `site_name` (first scan's name), `anchor_session_id`, `created_utc`, `revision`, `sessions` array of `{session_id, relative_path, name, created_utc, status}`. Store paths relative to DATA_ROOT; validate existence or mark archived. Update atomically with lock; recover/rebuild catalog by scanning metadata, no need for central DB. Only add finalized sessions to completed membership; show in-progress separately. Never silently remove a member. The Mac derives this from session metadata and never treats it as capture data; the alignment/datum state lives in its own derived workspace. `site_id` keeps that name because it is sealed inside every session's `metadata.json`; everything a person reads says *project*. Maintain an importable lightweight site index/cache for return visits. No symlinks from untrusted input; validate paths and UUID uniqueness. Use versioned JSON Schema and sample files in `contracts/`.

`manifest.sha256`: conventional SHA-256 lines relative to scan folder, sorted, no self-reference. Include `metadata.json`, raw, trajectory, preview and coverage if present; not notes/attachments/COMPLETE. Validate all required files and reject malformed manifests or extra unverified raw files. If hashes fail, quarantine import and retransfer; never treat failed import as a valid capture. Keep a separate mutable asset sync manifest if useful. Do not overwrite existing notes/attachments on Mac when importing again; stage conflicts for review.

### Shared tests (run on both)

- New Scan named `Avi Redwood` creates one distinct scan folder and group; Add to Existing selecting it creates a second independently named folder and updates the same site manifest. Multiple selection works; cross-group selection is rejected. Third session and archived-reference selection work.
- Duplicate names, empty names, traversal attempts, interrupted capture, disk full, catalog recovery, and restarting without internet. Old data survives every case. Session manifests reference valid IDs; immutable hashes remain valid after notes are edited.
- Pi fixture imported by Mac without translation of paths or IDs. Import twice is idempotent. Failure never overwrites a valid scan. Notes and attachments arrive and are not silently overwritten. Site processing selects all or an explicit subset of sessions; no duplicate raw recording.
- Simulator vs real sensor visibly distinguished; no simulated data called a verified scan. No unverified map presented as measured geometry.

## System acceptance


A successful first release records a complete offline scan while displaying a usable, spatially registered live map. A user can spot missed coverage in the field, save a session, transfer it over SSH, and reproduce it on the Mac. The Mac can generate tagged editable tree and terrain geometry in `.skp` through openSkp, plus cross-sections and a Three.js-compatible site export. Critical measurements are independently checked and uncertain surfaces remain clearly flagged. Independent overlapping scan sessions must be mergeable on the Mac without GPS; uncertain or failed merges must not overwrite the approved site model.

No arbitrary performance promise until tested. Suggested initial benchmark: 30-minute continuous replay and live test with no silent recorder loss, responsive touch interaction, stable thermals and a map that remains sufficiently current to guide walking. If Pi SLAM is too slow, optimize live voxel size and map rate, choose a lighter mapping implementation, or reconsider compute hardware; do not remove live preview or sacrifice the master recording.

## 12. References / implementation starting points

- Unitree L2 downloads: https://www.unitree.com/download/L2/
- Unitree SDK2: https://github.com/unitreerobotics/unilidar_sdk2
- Official Point-LIO and sample datasets: https://github.com/unitreerobotics/point_lio_unilidar
- Candidate ROS2 L2 driver targeting Pi 5: https://github.com/markgol/l2lidar_node
- Candidate ROS2 Point-LIO port: https://github.com/dfloreaa/point_lio_ros2
- ROS2 Jazzy (candidate, see Pi-specific OS guidance): https://docs.ros.org/en/jazzy/
- Tailscale Linux installation: https://tailscale.com/docs/install/linux
- RustDesk Linux setup: https://rustdesk.com/docs/en/client/linux/
- RustDesk official builds: https://github.com/rustdesk/rustdesk/releases
- Three.js: https://threejs.org/docs/
- Open3D: https://www.open3d.org/docs/
- Multi-Mapcher: https://github.com/url-kaist/multi-mapcher
- Multi-Mapcher usage: https://github.com/url-kaist/multi-mapcher/blob/main/docs/USAGE.md

Existing openSkp implementation is the authoritative SketchUp integration; locate and reuse it from the existing project code rather than replacing it. The candidates above are starting points, not a tested compatibility matrix.

