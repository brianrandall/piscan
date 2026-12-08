# piScan — Raspberry Pi implementation instructions

Read [README.md](README.md) first; it defines the shared interfaces. This document is the task specification for OpenCode running ON the Pi. The Pi is already running Raspberry Pi OS and has software installed. Preserve it. **Do not reflash to Ubuntu, reinstall a working OS, change SSH/Tailscale settings or remove existing apps.** Use a compatible container if a mapping dependency needs Ubuntu. Escalate to OS reconsideration only after measured blockers and user approval.

## 1. Inventory and baseline

Run read-only checks first and write findings to `docs/status-pi.md`:

```bash
cat /etc/os-release
uname -m
dpkg --print-architecture
free -h
lsblk -f
df -h
ip -br addr
command -v python3 git rsync node npm docker opencode tailscale rustdesk
systemctl is-active ssh tailscaled
systemctl --user list-units --type=service --state=running
```

Confirm 64-bit userland (`arm64`), available storage, cooling and display session. Use existing package versions when compatible; do not force an OS upgrade. Install only missing prerequisites as needed (e.g. `sudo apt install git rsync build-essential cmake pkg-config python3-venv`); use a Python venv, lockfile and pinned Node dependencies. Check versions before choosing packages. Keep service credentials in user config, never repo. Existing Tailscale and RustDesk must be retained or installed if actually missing. SSH over Tailscale is the primary management channel; RustDesk is mandatory secondary desktop access. Test remote access and reboot recovery with user permission before changing services. Do not reboot or change network settings during remote work without a recovery plan.

ROS 2 on Raspberry Pi OS is not the same as Ubuntu package installation. Do not add Ubuntu apt repositories to Pi OS. Try a native SDK C++ adapter and portable recorder first; if ROS 2 is needed use a tested ARM64 Ubuntu-based Docker image (candidate `ros:jazzy-ros-base`), host networking for sensor UDP, a bind-mounted data root and non-root permissions. Check driver and LIO build compatibility against the chosen ROS distro; do not assume the official ROS1 Point-LIO package builds with Jazzy. Benchmark before committing. Official guidance: https://docs.ros.org/en/jazzy/How-To-Guides/Installing-on-Raspberry-Pi.html .

## 2. Build order (start before L2 arrives)

1. Create `pi/` modules: `driver/`, `recorder/`, `mapping/`, `server/`, `ui/`, `replay/`, `services/`, `tests/`, `scripts/`. Create `pi/config.example.toml` with configurable data root, port, sensor IP, rates, simulation flag and map voxel size. Create a single documented dev launcher (`pi/scripts/dev.sh`) and smoke test; no hardware needed. Coordinate schema changes with Mac agent.
2. Implement the shared scan-folder/catalog contract first. Build actual tests for New Scan, Add to Existing (multi-select), duplicate names, notes, attachments, atomic completion, recovery, archived catalog entries and same-site selection. No copying older scans when adding a new one.
3. Build the offline touch UI with a local Three.js scene and replay/synthetic data. A cumulative spatial map must always be visible while recording. Use a fixture with known scanner poses; do not pretend a simulated trajectory is real SLAM. Implement orbit/pan/zoom, top/side views, density/coverage, path, tracking health and visible errors. Keep map responsive with a bounded voxel cache and batched binary WebSocket updates.
4. Implement independent ingestion and recording workers. Store full-rate LiDAR/IMU and native timestamps, packet/point time, calibration and frame transforms. Raw recording must not depend on the UI or on network connection. Prefer original packet recording plus a replayable decoded stream (rosbag2/MCAP when compatible); if using a custom lossless container, document record fields, endianness, version and replay adapter in `contracts/` and prove round-trip. No lossy preview-only recording. Record local trajectory and keyframe references for Mac reconstruction. Monitor disk throughput, queue overruns, packet gaps and thermal health. Never silently drop original data. If overloaded, degrade preview density/rate but keep it active; if mapping fails show explicit stale/failed status and keep raw recording if safe.
5. Integrate Unitree SDK2 pinned version once hardware arrives. Validate the actual firmware/network defaults, point timestamps, IMU synchronization, extrinsics and axis conventions using vendor examples. Bench test moving sensor with known landmarks. Connect L2 via direct Ethernet, Pi on Wi-Fi for remote access. See shared README for provisional IP/port settings; do not apply sensor network configuration via the SSH interface being modified. Keep DHCP and static sensor profiles separate. No GPS or camera.
6. Implement actual online LIO/SLAM adapter (Point-LIO compatible implementation or another benchmarked backend). Must estimate scanner motion and produce registered cumulative map. Instantaneous sensor view is NOT sufficient. Capture loops, flags and relative pose metadata. Full Multi-Mapcher optimization is exclusively Mac-side. Optional previously approved coarse site overlay may be shown only after reliable relocalization; otherwise show the current scan alone and mark reference unaligned. Always keep current scan cumulative preview active.
7. Deploy local API and Chromium kiosk with systemd only after dev tests. Use a normal unprivileged user; local API bound to localhost by default, optional tailnet-only dev access explicitly configured. Use `systemd` service restart policy, log rotation, graceful stop, separate config and no hardcoded username. Detect X11/Wayland and Chromium executable on existing Pi OS; do not replace desktop blindly. Verify actual touch and headless RustDesk later. Do not enable auto-start until explicit smoke test passes.

## 3. UI and API acceptance


- Start / stop / save; job and scan name.
- Live cumulative map, not a single instantaneous scan. Orbit, pan, zoom, top view and side/elevation view; show scanner pose and traversed path.
- Color by approximate point density / repeated observations or height; display overlap and low-coverage regions at hardware elevations. Density is a proxy, not proof of complete coverage.
- Tracking health, LiDAR/IMU rates, dropped packets, recording duration, disk space, CPU temperature and optional battery status (only if actually measured).
- Visible warnings for tracking loss, low disk, recorder failure and missing sensor; indicate stale map rather than presenting it as live.
- Saved sessions list and safe shutdown action.
- Keep controls large enough for a small 5-inch touchscreen. No internet assets; package all JS/fonts locally. Keep preview on during capture, degrade visual detail before compromising recording.

Implement the exact home choices **New Scan** and **Add to Existing**. New Scan requires name, optional notes; Add to Existing lists previous scans, allows one or more same-group selections, requires new name, creates a new folder, records links, updates site group after successful save. Expose saved sessions and group members. Provide progress and cancel before recording, explicit Stop & Save, note editor, optional attachment browsing, disk remaining, scan path and completion status. Add-to-existing must work entirely offline. A missing archived reference is still selectable as a catalog entry, but cannot be previewed unless cached. Store no arbitrary uploaded path outside the scan folder.

Suggested endpoints to implement and document (not existing): `GET /api/scans`, `GET /api/sites`, `POST /api/scans` with `{mode, name, selected_session_ids, notes}`, `POST /api/scans/{id}/start`, `/stop`, `GET /api/health`, `WS /ws/preview`. Enforce one active recorder and reject invalid state transitions. Return UUID and relative path. Local UI clients must distinguish simulated/live and tracking validity. Use JSON Schema fixtures from shared contract. For Pi -> Mac transfer the Pi exposes completed sessions over SSH; do not require a cloud service or automatically push/delete anything.

## 4. Storage and transfer readiness

Use an explicit data-root config. Bench `~/piscan-test-data`; field `/mnt/piscan-data` with SSD mounted by UUID, permissions for the scanner account, and mount/space verification before start. Never silently record to SD card if configured SSD is missing. Keep site catalog and scan folders under the data root. Immutable capture files finalized before `COMPLETE`; notes and attachments editable. Preserve interrupted captures and expose recovery. No automatic pruning. Provide `pi/scripts/list-completed.sh` or equivalent `piscan list --complete --json` for the Mac; print session IDs, relative paths and site manifest revisions, not a shell-expanded list of untrusted names. Use SSH key authentication and check the tailnet hostname. Mac initiates transfers with rsync; see Mac README for exact staging/verification policy. Test transfer of a simulated session now.

## 5. Tests and deliverables

- [ ] Read-only inventory, report architecture and existing tooling; preserve Pi OS.
- [ ] Real folder/catalog service + tests and offline UI with both scan options.
- [ ] Replay fixtures, independent recorder and mandatory registered preview; distinguish simulation.
- [ ] Reproducible scripts, build instructions, version pins and status report; local web preview before screen arrives.
- [ ] Run 30-minute sustained replay and report CPU, RAM, temperature, disk, loss and map latency. No silent packet/recording losses; preview stays current. Verify failure cases and restart recovery.
- [ ] Confirm iPad -> Mac/Pi SSH and RustDesk remain operational after deployment.
- [ ] After L2 arrival: actual sensor acquisition, mapping and field loop tests; demonstrate two separate sessions linked to one site, then imported by Mac. Validate trunk visibility, coverage, known measurements and tracking health.

Do not mark hardware tests complete until physically performed. Report real blockers and exact reproducible commands, and leave a functional simulator even if hardware integration is pending.
