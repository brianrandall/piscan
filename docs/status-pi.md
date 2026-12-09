# piScan — Pi status

**Machine:** Raspberry Pi 5 Model B Rev 1.1, 8 GB, aarch64
**OS:** Debian GNU/Linux 13 (trixie), kernel `6.18.60+rpt-rpi-2712`
**Workspace:** `/home/brain/Documents/piScan` (user-chosen; **not** `~/piScan`)
**Data root (bench):** `/home/brain/piscan-test-data`
**Date:** 2026-12-09
**Role:** Pi owns capture, live mapping/preview, local API/UI, and session storage (per README-PI.md). Mac owns offline processing/exports.

## Inventory (tested 2026-12-09, over SSH from the Mac)
- [x] Pi 5 Model B Rev 1.1, 8 GB RAM; root filesystem on the 117 GB SD card (`/dev/mmcblk0p2`, ext4, ~102 GB free). **No external SSD attached yet.**
- [x] Temperature 53.2 °C, `get_throttled=0x0` at idle.
- [x] `python3` 3.13.5, `rsync` 3.5.0, `git` 2.47.3, `tailscale` 1.106.4.
- [x] `node`, `npm`, `docker` are **not installed**.
- [x] Services active: `ssh`, `tailscaled`, `rustdesk`. `sudo -n` works (passwordless).
- [x] Network: `wlan0` 192.168.50.211, `eth0` down, `tailscale0` 100.68.158.84.
- [x] LAN port 22 is filtered; SSH works only through Tailscale, whose ACL uses **check mode** (one browser approval per session window).
- [x] OpenCode agent is running (`opencode serve --service` + one interactive session) but was idle during setup; it must not edit `~/Documents/piScan`.
- [x] Repo snapshot at `~/Documents/piScan`, branch `mac-dev`, clean. The Pi has **no GitHub deploy key**, so code arrives via Mac-initiated `mac/scripts/sync-to-pi.sh`.

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Scaffolding: `pi/` directory skeleton created in shared repo (Mac-side).
- [x] Tested on Pi: `pi/scripts/install-rsync.sh --check` passes (rsync 3.5.0 already present).
- [x] Tested on Pi: `pi/scripts/list-completed.py --data-root ~/piscan-test-data --complete --json` returns valid JSON.
- [x] Tested on Pi: local venv `~/.venvs/piscan`; the Mac toolkit's **73 tests pass on aarch64/Python 3.13**.
- [x] Tested on Pi: `piscan verify` accepts the synthetic session; contract v1 validation works on the Pi.
- [x] Pi-local `pi/config.toml` created from the example (data root `~/piscan-test-data`, synthetic/simulation mode).
- [ ] Untested: systemd service/kiosk (only after a smoke test).

### Capture / mapping
- [ ] Untested: SDK2 integration (no L2 hardware yet).
- [ ] Untested: recorder (raw lossless + timestamps/IMU/calibration).
- [ ] Untested: live LIO/SLAM cumulative preview.
- [ ] Untested: replay/synthetic fixture mode.

### UI / API / ops
- [ ] Untested: New Scan / Add to Existing flows.
- [ ] Untested: 30-minute sustained replay benchmark.

## Transfer pipeline (tested)
- [x] Mac → Pi: synthetic fixture copied to `~/piscan-test-data/scans/session-synthetic--a1b2c3d4` over rsync.
- [x] Pi listing over SSH returned the session.
- [x] Pi → Mac: `piscan import --host piscan --remote-root /home/brain/piscan-test-data` promoted it after full hash verification.
- [x] Second import was a no-op (`UNCHANGED`); `piscan catalog` produced `site.json` revision 1.

## Notes
- Do NOT reflash OS / change SSH/Tailscale / remove existing apps. Escalate OS changes only with measured blockers + user approval.
- No hardware tests marked complete until physically performed.
- Node is absent; the live web UI will need Node later, but nothing in the transfer path depends on it.
- The SD card is the only storage: field recording must wait for the SSD (`/mnt/piscan-data`) before any real capture.
