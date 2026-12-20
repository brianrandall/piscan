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
- [x] Services active: `ssh`, `tailscaled`, `rustdesk`, and now `piscan-pi` (enabled, running). `sudo -n` works (passwordless).
- [x] Network: `wlan0` 192.168.50.211, `eth0` down, `tailscale0` 100.68.158.84.
- [x] LAN port 22 is filtered; SSH works only through Tailscale. The ACL's `ssh` rule is now `accept` (was `check`), so unattended rsync/import no longer hangs on an approval URL.
- [x] OpenCode agent is running (`opencode serve --service` + one interactive session) but was idle during setup; it must not edit `~/Documents/piScan`.
- [x] Repo snapshot at `~/Documents/piScan`, branch `mac-dev`, clean. The Pi has **no GitHub deploy key**, so code arrives via Mac-initiated `mac/scripts/sync-to-pi.sh`.

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Scaffolding: `pi/` directory skeleton created in shared repo (Mac-side).
- [x] Tested on Pi: `pi/scripts/install-rsync.sh --check` passes (rsync 3.5.0 already present).
- [x] Tested on Pi: `pi/scripts/list-completed.py --data-root ~/piscan-test-data --complete --json` returns valid JSON.
- [x] Tested on Pi: local venv `~/.venvs/piscan`; the Mac toolkit's **92 tests pass on aarch64/Python 3.13**, plus the **122 Pi tests**.
- [x] Tested on Pi: `piscan verify` accepts the synthetic session; contract v1 validation works on the Pi.
- [x] Pi-local `pi/config.toml` created from the example (data root `~/piscan-test-data`, synthetic/simulation mode).
- [ ] Untested: systemd service/kiosk (only after a smoke test).

### Capture / mapping
- [x] **Tested on Pi:** `piscan_pi.recorder` writes a contract-v1 session
  (`metadata.json`, `manifest.sha256`, `raw/frames.bin`, `notes.md`, `COMPLETE`)
  with atomic promotion out of `.in-progress/`, and the Mac verifier accepts it.
- [x] **Tested on Pi:** `piscan-pi record` recorded a 40-frame / 10 000-point
  session (`519ddd17-65ad-4619-b0ec-04f84dde3d57`, 122 132 raw bytes); it
  imported on the Mac, verified, and a re-import was `UNCHANGED`.
- [x] **Tested on Pi:** `pi/config.toml` is now read by `piscan-pi`
  (`config` shows the resolved path/data root; `record` without `--data-root`
  used it), with CLI flag > config > default precedence.
- [x] **Tested on Pi:** replay — `record --replay-from <session>` wrote
  `avi_redwood_replayed--3b32c39b` (`source: "replay"`, 6 frames × 2 repeats =
  12 frames, 720 points). Point data is bit-identical to the source and
  timestamps stay monotonic across repeats; it imported and verified on the Mac.
- [x] **Tested on Pi:** `pi/tests` (122 tests) pass on aarch64 / Python 3.13.
- [x] **Tested on Pi:** a session created through the tailnet API
  (`avi_redwood_watch_test--0543a6aa`) was listed by `list-completed.py` and
  imported by the Mac's `piscan watch` agent ~15 s later — the Pi itself never
  pushed anything.
- [x] Simulated: synthetic frame source only (`source: "synthetic"`,
  `simulation = true`). Points are generated, not measured.
- [ ] Untested: SDK2 integration. **The L2 is owned** but is not connected
  (the user is remote); no driver code has been written or run.
- [ ] Untested: real lossless L2 capture (timestamps/IMU/calibration from hardware).
- [ ] Untested: live LIO/SLAM cumulative preview.
- [ ] Untested: throughput — 40 synthetic frames is a smoke test, not a
  sustained-capture benchmark.

### Capture daemon
- [x] **Tested on Pi:** `piscan_pi.capture` runs a capture in its own thread, so
  it survives client disconnects: a session was started over HTTP, left alone
  for a second, and kept writing frames (14 tests on the Mac/Pi).
- [x] **Tested on Pi:** one active capture only — a second `POST /captures`
  returns **409**, and the batch `POST /sessions` refuses while a capture runs.
- [x] **Tested on Pi:** Stop & Save promotes a verifiable contract-v1 session;
  `Discard` promotes nothing and leaves no staging folder.
- [x] **Tested on Pi:** `SIGTERM` (what systemd sends) finalizes an active
  capture as `status: "complete"` and keeps it; a source that raises midway is
  preserved as `status: "interrupted"` with **no `COMPLETE` marker**, so the Mac
  never imports a broken scan but the data is not lost.
- [x] **Tested on Pi, over the tailnet:** `POST /captures` through
  `https://raspberrypi.tail02ee1d.ts.net/` streamed a capture at a measured
  **19.99 Hz** (20 Hz requested); `POST /captures/stop` finalized 64 frames.
  The Mac's `piscan watch` imported it 16 s later and it verified.
- [x] **Tested on Pi:** `sudo systemctl restart piscan-pi` in the middle of a
  capture — SIGTERM kept **41 frames** as `status: "complete"` with `COMPLETE`
  present, left no staging folder, and the Mac imported and verified it.
  A restart is now safe for a recording in progress.
- [x] **Tested in headless Chrome:** the UI starts a capture, shows live
  frames/points/Hz in the header, and Stop & Save selects the new session.
- [x] **Tested in headless Chrome:** the New project dialog shows
  Exterior/Interior (Exterior default), a project created as Interior reports
  `scan_type: interior` from `GET /projects`, and a scan started inside a
  project inherits the project's type — the question is asked once.
- [x] **Tested in headless Chrome (2026-12-09):** the preview reports honesty.
  Two demo sessions built from the *same* walk, one with poses and one without:
  the posed one renders as a 30 m corridor with `registered preview · 120/120
  frames posed`; the unposed one stacks into a short tube with the amber
  `unregistered preview — every scan stacked at the origin`. The frame slider
  shows `single revolution 61 of 120 — raw, sensor frame`.
- [x] **Tested:** composition only happens when `metadata.frames.point_frame ==
  "sensor"` (6 tests in `test_preview.py`), so sessions in world coordinates are
  never double-transformed.
- [ ] **Untested:** composition with real LIO poses — none exist yet. The
  vendor sample sessions are unregistered by nature (bags carry no poses).
- [x] **Tested in headless Chrome:** the start screen offers exactly two
  choices. *New project* opens the dialog and, on Create, jumps straight into
  the new project while the first scan is still recording (project and scan
  appear together). *Open* lists projects from `GET /projects` and reopens one.
  The header chip returns to the chooser; `#p=<site_id>` deep-links a project.
- [ ] Untested: a capture longer than a couple of minutes, and behaviour when
  the disk fills mid-capture.
- [ ] **Not implemented:** `source: "live"` is refused (503) — the L2 driver is
  the next hardware-dependent piece.

### L2 live capture (PROVISIONAL)
- [x] **Simulated:** the protocol module decodes point and IMU packets built
  from the published SDK structs, in both documented payload sizes (1012 and
  1020 bytes), rejects bad magic, size mismatches, unknown sizes and CRC
  failures, and applies the vendor's calibration transform (13 tests).
- [x] **Simulated:** a live capture over a **real UDP socket** records
  `raw/frames.bin` *and* `raw/packets.bin`, counts sequence gaps, logs CRC-bad
  datagrams without decoding them, and verifies on the Pi **and on the Mac**
  (import + catalog).
- [x] **Simulated:** `piscan-pi decode <session>` rebuilds a session from the
  saved packet log with identical timestamps and point values — the path we use
  if the decoder turns out to be wrong on real hardware.
- [x] **Tested on Pi:** `pi/scripts/sensor-net.sh --check/--plan` — eth0 is
  down and has no address, `wlan0` (192.168.50.211) carries SSH/Tailscale, and
  the default route stays on Wi-Fi. `--apply` is untested until the sensor is
  connected, on purpose.
- [x] **Tested on Pi:** a live capture with the sensor absent fails fast and
  cleanly: `host_ip 192.168.1.2` is not on any interface, so the bind is
  refused with a pointer to `sensor-net.sh`; nothing is created in `scans/`.
- [ ] **Untested on hardware:** everything above. The L2 is owned but not
  connected. The wire layout is a reading of the SDK headers, and the headers
  themselves disagree about payload size (handled by accepting both).
- [x] **Measured on the Pi 5 with real L2 rates** (from the vendor's sample
  bag: 5 295 points/cloud at 11.95 Hz = ~63 000 points/s, IMU at 496 Hz):
  a live capture at the real rate (211 point packets/s + 496 IMU/s) kept
  **4 220/4 220 frames using 0.13 cores**; 5× the real rate still kept up at
  0.38 cores. Decode alone is 4 152 packets/s = 1.15 M points/s. The Python
  path has ~20× headroom, so the C++ SDK is not needed on the hot path.
  See `docs/l2-benchmark.md`.
- [x] **Tested with real L2 geometry:** 20 s of `L2 Indoor Point Cloud Data.bag`
  converted to a session (239 clouds, 1 272 635 points, 15.3 MB), verified,
  imported into its project, and rendered in the UI over the tailnet
  (200 000 points sampled in 253 ms on the Pi).
- [x] **Tested with a 16.1 M-point session** (`L2 Park Point Cloud Data.bag`,
  333 s, 194 MB): importing and previewing stay responsive. `/sessions` went
  from ~0.36 s of hashing per poll to 2.5 ms (cached), and the point sample now
  covers the whole scan instead of its first seconds (390 ms cold, 2 ms
  cached). The UI orbited it at a steady 60 fps.
- [ ] Untested: whether the sensor streams without a start command (we only
  listen).
- [ ] Not implemented: live LIO/SLAM, so a live capture shows raw frames, not a
  registered map. Point-LIO has now been run successfully **offline on the Mac**
  (`docs/lio-first-run.md`); the Pi-side arm64 build and its CPU budget are
  still unmeasured.
- [x] **Tested on Pi:** the registered maps from those runs (351 k, 2.14 M and
  3.32 M points, each one frame) imported, verified and previewed.
- [x] **Tested on Pi:** sampling a 3.3 M-point single frame took 1.6 s cold and
  allocated a Python list of every point; with point-striding during decode it
  is **0.29 s** cold and 2 ms cached.
- [x] **Tested in headless Chrome:** two-finger drag pans the camera (target
  moved, yaw/pitch unchanged), pinch still zooms, and a preview fetch aborts
  with "preview timed out" rather than spinning forever.

### UI / API / ops
- [x] **Tested on Pi:** `piscan-pi verify` runs the same rules as the Mac
  verifier; a Mac cross-check test asserts both agree on good and tampered
  sessions.
- [x] **Tested on Pi:** loopback HTTP API (`piscan-pi serve`) — `/health` reported
  the data root and 109 GB free; `POST /sessions` created
  `avi_redwood_api_run--d7930aa2` (8 frames / 320 points) and
  `avi_redwood_api_replay--f27ec9e3` (4 replayed frames); `GET /sessions?complete=1`
  listed all 6 sessions with `verified: true`; `--bind 0.0.0.0` was refused.
  Both API sessions then imported and verified on the Mac.
- [x] **Tested on Pi:** the touch UI is served by the same process
  (`/`, `/app.js`, `/app.css` → 200 with the right content types). Opened from
  the Mac through an SSH tunnel to the Pi, it listed all 7 sessions with
  `verified` badges, drew `avi_redwood_ui_demo--c84e2388` (180 000 points) as a
  WebGL point cloud, and showed "102 GB free" from `/health`.
- [x] **Tested on Pi:** `GET /sessions/<folder>/points` returned a
  `PSCNPTS1` sample of 100 000 points (bbox ±7 m) in 9 ms for a 180 000-point
  session; ETag re-requests answer 304.
- [x] **Tested on Pi:** a session is previewable while it is still being written
  — `.in-progress/` appears in `GET /sessions` and its partial `raw/frames.bin`
  decodes (tolerant) instead of erroring.
- [x] **Tested on Pi:** the UI's New Scan / Add to Existing path works
  (`POST /sessions` with `site_id` + `link`); two sessions recorded through it
  imported on the Mac and grouped under one site (revision 2).
- [x] Simulated: the UI itself was exercised in headless Chrome (WebGL via
  SwiftShader) against the real Pi API — **it has not yet been opened on an
  iPad/Safari or on a touchscreen**.
- [x] **Tested on Pi:** reachable from another device over the tailnet.
  `tailscale serve --bg 8787` proxies `https://raspberrypi.tail02ee1d.ts.net/`
  to `127.0.0.1:8787` (real TLS cert, tailnet-only). From the Mac:
  `/health` → 200 in 64 ms, the UI rendered the 180k-point session through it,
  `POST /sessions` created `daf6b5af` (800 points), and `GET /sessions` listed
  8 sessions. The Python listener stays on 127.0.0.1; `ss -tlnp` shows 443 only
  on `tailscale0`.
- [x] **Tested on Pi:** `systemd` unit `piscan-pi.service` installed from
  `pi/scripts/install-service.sh`, `enabled` for boot; `SIGKILL` of the main PID
  was followed by an automatic restart and `/health` 200 within 4 s.
  `--check` reports the unit matches the template.
- [ ] Untested: **reboot** — the unit is enabled but the Pi was not restarted.
- [ ] Untested: touch input (orbit/pinch/double-tap) on a real screen, and the
  UI in iOS Safari (iOS may warn about the certificate once).
- [x] Tested (2026-12-17, 1024x600 HDMI touchscreen): kiosk mode + Pi-native studio UI; see `docs/pi-studio-kiosk.md`.
- [ ] Untested: 30-minute sustained replay benchmark.
- [ ] Untested: touch input (orbit/pinch/double-tap) on real hardware.

## Transfer pipeline (tested)
- [x] Mac → Pi: synthetic fixture copied to `~/piscan-test-data/scans/session-synthetic--a1b2c3d4` over rsync.
- [x] Pi listing over SSH returned the session.
- [x] Pi → Mac: `piscan import --host piscan --remote-root /home/brain/piscan-test-data` promoted it after full hash verification.
- [x] Second import was a no-op (`UNCHANGED`); `piscan catalog` produced `site.json` revision 1.
- [x] **Pi-authored session:** recorded with `piscan-pi`, listed over SSH, imported on
  the Mac, verified (`raw/frames.bin` hash + size), cataloged as a new site
  (`avi_redwood_pi_synthetic_run--0f7b5c56`), re-import `UNCHANGED`.

## Field-readiness fixes (2026-12-16, hardware still untested)

- [x] **Tested (synthetic + loopback UDP):** capture failure/finalize failure
  never deletes staged raw data. On `finalize` error the recorder closes writers
  and preserves `.in-progress/<folder>/` with `raw/frames.bin`,
  `raw/packets.bin` (if live) and `PRESERVE.txt`; error says where it is.
  Explicit `abort`/discard still removes staging; a silent sensor with zero
  staged bytes leaves nothing. Tests: `test_finalize_failure_preserves_staged_frames`,
  `test_finalize_failure_preserves_live_packet_log`, `test_explicit_abort_still_discards_staging`.
- [x] **Tested:** replay carries `frames.point_frame` from its source and
  `--repeat 3` produces strictly increasing timestamps; tests cover repeat 3
  and sensor-frame provenance.
- [ ] **Hardware-dependent, untested on a real L2:** UDP link/Ethernet, packet
  layout/CRC/native timestamps/point timing, IMU acquisition, packet loss, the
  30-minute sustained capture, power-cut recovery and thermal behaviour.
- [ ] Not built yet: full quaternion poses/motion compensation, live registered
  cumulative map/trajectory/coverage UI, native Pi Point-LIO benchmark.

## Deferred review findings (2026-12-15)

- [ ] **Shelved until the L2 is attached.** Pi-side capture/replay findings
  (finalize failure deletes staged frames and `raw/packets.bin`; replay drops
  `point_frame`; `--repeat` > 2 timestamps repeat) are reproducible, not fixed.
  See `docs/deferred-review-findings.md`.

## Real L2 first light (2026-12-16, partial hardware test)

- [x] **Tested on hardware — link/power:** L2 connected to Pi `eth0`; link up
  **100 Mbps full duplex**. `pi/scripts/sensor-net.sh --apply` created the
  `piscan-sensor` NetworkManager profile (`192.168.1.2/24`, no gateway);
  default route stayed on `wlan0`, SSH over Tailscale stayed reachable.
- [x] **Tested on hardware — traffic + stop:** Pi ping/ARP to sensor
  `192.168.1.62` works; sensor streams UDP `6101 -> 6201` to `192.168.1.2`
  (observed ~216 point packets/s, 1044-byte L2 frames, type 102). Pi `rdguard`
  firewall was dropping these private-link packets; added one scoped rule in
  `/etc/rdguard.nft`: `iifname "eth0" ip saddr 192.168.1.62 udp dport 6201
  accept` (all other inbound policy unchanged). Vendor user-command standby
  (`cmd_type=2`, `cmd_value=1`, payload-only CRC, sent from `192.168.1.2:6201`
  to `192.168.1.62:6101`) stopped the packet stream (eth0 RX delta 0 after
  stop) and returned ACK packets. A later start command (`cmd_type=2`,
  `cmd_value=0`) returned ACK status 1 but did not resume streaming within
  7 s; power-cycle/resume behavior needs the next hardware test.
- [x] **Tested on hardware — CRC scope fixed:** real point/ACK frames carry the
  CRC over the **payload only**, not header+payload. `l2_protocol.parse_packet`
  and the synthetic packet builders were corrected (commit `3b37c51`);
  `pi/tests/test_l2.py` + `mac/tests/test_lio.py` pass.
- [x] **Tested on hardware — real point decode + stop (power-cycle run):**
  after power-cycling the L2 it auto-started streaming; a 1.5 s UDP receive/decode
  test got **324 point packets, 91 412 kept points, 0 CRC errors, 0 malformed,
  0 sequence gaps**, monotonic native timestamps (`timestamp_ns` hardware
  relative clock, not Unix epoch), payload layout 1020 (300 points/packet,
  real calibration/time_increment/scan_period values), then standby stopped
  the stream again (eth0 RX delta 0). No capture session was written in this
  check.
- [x] **Tested on hardware — IMU enabled via work mode + power cycle:**
  initial power-on had point packets only (0 IMU). Sent vendor work-mode
  command type 107 mode `0` (standard/3D/IMU enabled/Ethernet/auto-start),
  ACKed OK; after one power cycle the sensor streamed **both** point (type 102,
  layout 1020) and IMU (type 104, 80-byte frame) packets. 1.5 s socket check:
  311 point packets / 87 757 kept points + 366 IMU samples, 0 CRC errors;
  IMU values plausible (~10.1 m/s² accel, near-zero gyro/identity quat).
- [x] **Fixed/tested — coalesced datagrams + real IMU framing:** real sensor
  sometimes sends an 80-byte IMU frame + 1044-byte point frame in one
  1124-byte UDP datagram (14/691 observed). `l2_protocol.parse_packets` splits
  consecutive frames, `l2_source` uses it for live decode and recovery decode,
  and `packet_to_bag.py` does too; raw packet log still records the original
  datagram verbatim. Real IMU frames are 80 bytes total (56-byte payload);
  synthetic builders/tests updated. Point and IMU sequences are independent
  10-bit counters (wrap 1023→0); per-stream gap tracking implemented. Tests:
  `pi/tests/test_l2.py` coalesced datagram + wrap cases; container synthetic
  Point-LIO smoke still passes.
- [x] **Tested on Pi:** Pi local `pi/config.toml` switched to
  `recording.source = "live"` / `simulation = false`; `piscan-pi` restarted,
  `/health` reports `default_source: "live"` and capture idle. (Kitchen scan
  will record live L2 when the sensor is powered/streaming.)
- [x] **Tested on hardware — UI spin-up + warmup countdown:** `piscan-pi` UI
  New scan/New project now calls `POST /sensor/start` before recording, shows a
  countdown (`sensor.warmup_seconds`, default **60 s**, from `/health`), then
  starts capture automatically. Stop & Save/Discard and failed captures send
  `POST /sensor/standby`; Pi config `source=live`, `warmup_seconds=60`,
  `piscan-pi` restarted.
  Verified via API/socket on the real L2: start command from standby ACKed and
  first point packet arrived at **24.7 s** (IMU immediate), then standby
  stopped the stream (`eth0` RX delta 0). Tried setting work-mode bit4
  (mode 16 / "wait for start command without rotation") live: start ACKed but
  no point stream within 65 s, so reverted to factory mode 0; start/standby
  works without power cycling. Bit4 can be revisited after a power-cycle test
  if desired.
- [x] **Tested (JS syntax + UI tests) / hardware pending:** while a live
  capture is recording, the Pi UI auto-selects the in-progress session and
  refreshes its raw point-cloud preview every 2.5 s (guarded against overlap),
  so points accumulate in the viewer during the scan alongside the recording
  bar's frames/points/elapsed readout. Label remains honest: in-progress live
  points are unregistered sensor-frame points stacked at the origin; a live
  registered map on the Pi still needs native LIO (not built).
- [x] **Fixed/tested after first live Discard:** aborting a live capture left the
  L2 spinning because `Recorder.abort()` closed the packet-log sidecar before
  `L2Source.close()` tried to flush it (`ValueError: flush of closed file`), so
  the generator's `finally` never closed the UDP socket and `stop_sensor` could
  not bind port 6201. Discard now closes the source hook first, packet-log close
  is idempotent, socket close is exception-safe, and `POST /captures/abort`
  sends sensor standby after releasing the port. Pi UI also now matches the
  staging folder suffix (`<folder>.<pid>.<hex>`) when mapping/selecting the live
  in-progress session, so the raw cloud preview actually appears; reload the
  browser to get the updated JS. Tests added for abort socket release, API
  standby on abort, staging-base selection.
- [x] **Fixed/tested (unit) — Stop & Save left L2 spinning (2026-12-17):**
  after a 9.6 s live kitchen scan (`kitchen_test_12_16_2026_12_17_22_00--b8ca8baf`,
  2,035 frames / 593,474 points), `POST /captures/stop` returned 200 and the
  session was promoted/imported, but the L2 kept streaming (459 pkt/s) until
  manual `stop_sensor`. Root cause: `cmd_serve` called `make_server(...)`
  without `sensor=loaded.sensor`, so `state.sensor` was `None`; the stop/abort
  handler's `if was_live and (state.sensor or {}).get("sensor_ip")` skipped
  standby. (UI `pollCapture` fallback also missed because stop applied the
  complete status before the next poll.) Now `serve` passes the configured
  sensor section, stop/abort logs standby failures (2 s timeout), and the UI
  Stop/Discard handler explicitly posts `/sensor/standby` for live captures
  as a fallback. Tests cover CLI sensor plumbing and stop standby. Hardware
  sensor manually put back in standby (`eth0` RX 0/s); next UI Stop verifies
  the full path.
- [x] **Tested on hardware — power-on CMD START mode:** after setting work
  mode `0x10` (bit4 power-on waits for start command) and power-cycling, the
  L2 came up **quiet** (`eth0` RX delta 0/s). `POST /sensor/start` ACKed and
  the first point packet arrived at **22.5 s** (IMU too); `POST /sensor/standby`
  stopped it (RX 0/s). Sensor left quiet in standby; next power-up stays still
  until New scan. Earlier live mode-bit4 write without reboot didn't wake point
  stream; it requires the power cycle and now works.
- [x] **Tested on hardware — real live capture + Mac pipeline:** real Pi UI
  captures `kitchen_test_12_16--9a9032e1` (interior) and
  `front_house_12_16--c0622b9e` (exterior, 20.7 s, 4,445 point packets,
  360,314 points, 5,201 IMU, 0 CRC/malformed/gaps) synced to the Mac and
  auto-ran Point-LIO (exterior: 75,099 map points, 98.38% tracked) plus
  site/site.glb/SKP generation. Capture used CMD START mode after warmup;
  sensor returned to standby. [ ] Still untested: sustained capture, thermal
  and power-cut behavior, and a panned/walked exterior capture from the Pi.
- [x] **Tested on hardware — reboot:** Pi rebooted; SSH over Tailscale,
  `rustdesk`, `tailscaled`, `NetworkManager`, and `piscan-pi serve` all came
  back up within ~17 s (preflight services were enabled/active).

## Pi-native studio UI + touchscreen kiosk (2026-12-17)

- [x] **Tested on hardware:** new `piscan-web.service` on Pi loopback `5199`
  serves the shared Mac web UI natively over a read-only Mac-published mirror
  (`/home/brain/piscan-studio-data`, 18 projects; full sync ~619 MB / ~2 min).
  `/api/health` reports `kiosk: true`, `read_only: true`, `capture_url`;
  mutating POSTs return 403; read-only UI hides write controls.
- [x] **Tested on hardware (1024x600 HDMI touchscreen):** `~/Desktop`
  `piscan.desktop` + `~/.config/autostart/piscan-kiosk.desktop` launch Chromium
  kiosk after boot; responsive CSS fits the screen; kitchen 3D model renders
  with WebGL on Pi 5 GPU. Compact dock `Capture` (iframe of existing Pi capture
  UI on `8787`) and `Desktop`; Desktop posts loopback-only `/api/kiosk/desktop`,
  writes `~/.local/state/piscan-kiosk/close.request`, launcher exits Chromium
  and labwc desktop appears; desktop icon reopens kiosk. Full reboot verified.
- [x] **Tested visually on the 1024x600 touchscreen:** Pi capture UI frame
  stepping switched from the tiny range slider to large `-10/-1/+1/+10` +
  `All frames` buttons; session and project lists get ▲/▼ touch scroll rails
  (shared studio sidebar gets them too); larger 56–72 px cards and
  `touch-action: manipulation` for better touch response.
- [x] **Tested:** Mac `com.piscan.publish` LaunchAgent runs incremental
  `publish-to-pi.sh` rsync every 10 s; unit tests for kiosk health/desktop
  endpoint, Host/Origin rejection, read-only 403 and studio CLI. Still open:
  tailnet Serve switch from `8787` to `5199`, action queue for Pi-side edits,
  merged capture controls (currently iframe), cleaner mirror pruning/SSD.

## Touchscreen multi-touch + built-in keyboard (2026-12-17)

- [x] **Hardware verified:** QDTECH MPI7002 reports 5 touch slots
  (`ABS_MT_SLOT` max 4), MT positions 0..1024 × 0..600, `hid-multitouch`.
- [x] **Fixed/tested:** labwc `mouseEmulation="yes"` + `mapToOutput="NOOP-1"`
  (written by Pi OS autotouch) collapsed touch to a single mouse; changed to
  `mapToOutput="HDMI-A-2"`, `mouseEmulation="no"` (backup kept), restarted
  LightDM. Chromium kiosk now passes `--touch-events=enabled`; both viewers use
  explicit Touch Events for one-finger orbit, two-finger pan and pinch zoom.
- [x] **Tested on hardware (user-confirmed 2026-12-17):** two-finger slide
  pans and pinch zooms; one-finger orbit/click/buttons work; built-in touch
  keyboard appears on focused text inputs, hides on outside tap, edits text;
  scan start/stop flow works from the touchscreen; Desktop closes kiosk.
  Squeekboard remains for normal Pi OS; kiosk doesn't rely on it. Desktop icon
  double-tap still needs press-and-hold → Open (accepted).

## Battery pack + power telemetry (2026-12-17)

- [x] **Tested on hardware:** `piscan-power.service` logs 1 Hz Pi 5 power
  telemetry to `~/piscan-power/power-YYYYMMDD.csv` (`EXT5V_V`, `HDMI_V`,
  `VDD_CORE_V/A`, throttle bits, temp, CPU MHz, eth0 RX, capture state);
  `--report` summarizes. Battery switch rebooted Pi once; logger returned.
- [x] **Tested on battery — CPU 4 cores + L2 spin-up/capture simultaneously
  (2026-12-17 20:07 PST):** high-rate 0.25 s logger min `EXT5V_V` **5.136 V**
  (idle ~5.20 V), `throttled=0x0` (no under-voltage/freq-cap/thermal bits),
  max temp **71.4 °C**, CPU 2400 MHz, VDD_CORE peak ~4.8 A. L2 point stream
  started ~24 s after start (216 Hz during active capture; 1693 frames /
  484,017 points), capture verified OK, 0 CRC/malformed/gaps, sensor
  standby RX 0/s. `power_l2_test_12_17--3cb4e2fa` saved/preserved.
  [ ] Still open: walking soak/thermal drift, battery pack cutoff/power-loss
  reboot recovery, sustained multi-minute capture on battery.

## First walking scan + battery field test (2026-12-18)

- [x] **Tested on hardware:** `site_2026_12_18_20_10--52eac3df` ("Site -
  2026-12-18 20:10", default name because keyboard bug) — held overhead and
  walked 19.35 s sensor span (38.8 s capture incl. warmth), 708,487 raw points,
  8,351 point packets / 9,763 IMU, 0 CRC/malformed/gaps. Battery pack on AC
  splitter (Pi + L2): 20:23–20:27 log `EXT5V` min **5.136 V**, max temp
  **52.1 °C**, **zero** throttle flags (`0x0`). Pi imported, Point-LIO/site
  auto-built.
- [x] **Tested keyboard fix (real touch injection, 2026-12-18):** root cause
  was the custom keyboard sitting behind a modal `<dialog>` in the top layer,
  so taps hit the dialog instead of keys while hit-box dismissal suppressed
  outside taps. Now the keyboard is inserted into the open modal dialog (or
  `body` otherwise), and the dialog is lifted above the keyboard. Verified on
  Pi via Chromium CDP touch injection in both capture UI (New project dialog:
  typed `xyz` → backspace `xy` → `123`/`1` → `xy1`, enter/outside dismiss) and
  studio (search typed `ab`, outside tap hides) including the capture iframe.
  Commits `437a0ea`, `bfb2f8a`.
- [ ] Site modeling still rough: walking map 316,738 points, 6 trees (2 strong:
  T03 Ø0.446 m top 7.3 m, T06 Ø0.713 m top 12.66 m; wide low T04/T05 likely
  non-trees; T02 foliage-contaminated), 6 oversized structure planes,
  canopy 262 faces/blobs, ground 647 faces/49.8% interpolated. Walking
  Point-LIO auto run lost tail at 0.5x playback; slower 0.3x + drain 10 s
  recovered 460/464 poses (99.14%), 21.05 m path, 16.03 m displacement.

## Notes
- Do NOT reflash OS / change SSH/Tailscale / remove existing apps. Escalate OS changes only with measured blockers + user approval.
- No hardware tests marked complete until physically performed.
- Node is absent; the live web UI will need Node later, but nothing in the transfer path depends on it.
- The SD card is the only storage: field recording must wait for the SSD (`/mnt/piscan-data`) before any real capture.

## Take-two walking scan + offline capture check (2026-12-18)

- [x] **Tested on hardware:** `take_two_walk_test--5cd3f3b0` ("take two walk
  test") captured 2026-12-18 23:24:25–23:25:02 UTC: 7,779 frames / 819,648
  points / 7,778 IMU, 214.22 Hz, 0 CRC/malformed/gaps; battery pack on AC
  splitter `EXT5V` 5.1255–5.22466 V, max temp **49.9 °C**, zero throttle
  flags. Mac watcher imported at 23:25:05 UTC; manifest verified.
- [x] **Tested offline capture path (inspected, not RF-disabled):** L2 streams
  on dedicated `eth0` (`piscan-sensor` NM profile, static 192.168.1.2/24 →
  sensor 192.168.1.62) independent of `wlan0`/home Wi-Fi/Tailscale. Capture
  writes raw frames/packets locally under `/home/brain/piscan-test-data`,
  local API/UI on loopback, and RTC/time is local. Watcher log during the
  20:24 walk was `ok` throughout; the 20:55–23:21 UTC `unreachable` run was
  Pi offline until its 23:22 boot (not during a scan), and the watcher retried
  and auto-imported take two once reachable.
- [x] **Changed (service reload, not offline-boot tested):** removed
  `network-online.target`/`tailscaled.service` ordering from
  `piscan-pi.service` and `network-online.target` from `piscan-web.service`
  so capture/studio start locally after boot even with no Wi-Fi/Tailscale;
  units installed, `daemon-reload` done, all three services still active.
- [ ] Not yet tested: full capture with `wlan0`/Tailscale physically disabled
  and on-site offline boot; Pi Studio mirror is stale offline (Mac processes
  and publishes later), while Capture UI/project list/take-less local backend
  works from `piscan-test-data`.

## Merged multi-scan session published (2026-12-18)

- [x] **Tested via Mac->Pi mirror:** walking project now publishes
  `merged_scans--7486463c` ("Merged scans", 647,428 points, map
  `merged-registered`) alongside the two raw and two Point-LIO registered
  sessions; Pi studio API exposes `merged_scan_count=2/2` and shared UI shows
  the merged row.
- [ ] Site model/SKP on Mac still anchored to scan one; merged-cloud site
  refit and offline capture of multiple scans into one project remain open.

## Auto SKP exports mirrored (2026-12-18)

- [x] **Tested on walking project export set:** Mac watcher now auto-exports
  SKPs for every Point-LIO registered and merged map session per project; the
  three walking project `.skp` files and updated `exports/index.json` publish
  to the Pi studio mirror.

## Site scan `avi_th1` captures (2026-12-19/20)

- [x] **3 live walks on hardware:** `avi_th1--09801e71`,
  `avi_th1_walk_2--b5c23a16`, `avi_th1_walk_3--1d516707` — 10,138,937 raw
  points total (1.21M / 2.63M / 6.30M), 0 CRC/malformed/gaps, all `COMPLETE`
  and Mac-verified; `piscan-pi verify` passes all three.
- [x] **Power/thermal during captures:** 04:11–04:24 UTC log rows:
  `EXT5V` **5.113–5.231 V**, max temp **60.9 °C**, CPU max 2400 MHz, **zero**
  throttle flags (`0x0`) across all 3 walks.
- [ ] Not field-validated: walk 2's manifold/tilted acquisition produced a
  −7.2 m Z trajectory change (slope vs vertical drift unknown); walk 3 is a
  near-loop (2.04 m start/end displacement) without loop closure. Sensor
  still quiet/idle after scan.
