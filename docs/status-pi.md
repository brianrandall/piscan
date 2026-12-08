# piScan — Pi status

**Machine:** Raspberry Pi (target: Pi 5, 8GB, Raspberry Pi OS arm64)  
**Workspace (planned):** `~/piScan` (local working copy) / shared source via Git or rsync  
**Date:** 2026-12-07  
**Role:** Pi owns capture, live mapping/preview, local API/UI, and session storage (per README-PI.md). Mac owns offline processing/exports.

## Inventory (not run on Pi from this Mac session)
- [ ] Untested: run read-only baseline checks from README-PI.md on the Pi and record results here.
- [ ] Untested: confirm 64-bit arm64 userland, storage, cooling, display session.
- [ ] Untested: confirm existing Tailscale/RustDesk/SSH/OpenCode preserved.

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Scaffolding: `pi/` directory skeleton created in shared repo (Mac-side).
- [ ] Untested: Pi config/service scripts on actual Pi OS.
- [ ] Untested: shared contract v1 validation on Pi.
- [x] Mac-side: `pi/scripts/install-rsync.sh` (installs/checks rsync >= 3.1, idempotent). **Not yet run on the Pi.**
- [x] Mac-side: `pi/scripts/list-completed.py` (read-only, shell-safe completed-session listing for Mac import). **Not yet run on the Pi.**

### Capture / mapping
- [ ] Untested: SDK2 integration (no L2 hardware yet).
- [ ] Untested: recorder (raw lossless + timestamps/IMU/calibration).
- [ ] Untested: live LIO/SLAM cumulative preview.
- [ ] Untested: replay/synthetic fixture mode.

### UI / API / ops
- [ ] Untested: New Scan / Add to Existing flows.
- [ ] Untested: systemd kiosk/service (only after smoke test).
- [ ] Untested: 30-minute sustained replay benchmark.

## Notes
- Do NOT reflash OS / change SSH/Tailscale / remove existing apps. Escalate OS changes only with measured blockers + user approval.
- No hardware tests marked complete until physically performed.
