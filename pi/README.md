# piScan Pi workspace

Pi owns: sensor ingestion, lossless recording, live cumulative LIO/SLAM preview, local API/UI, and session storage (see `../README.md` and `../machine-READMEs/README-PI.md`).

## Status

| Piece | State |
| --- | --- |
| `piscan_pi.recorder` (session writer) | **tested** — produces contract-v1 sessions, atomic promotion |
| `piscan_pi.simulator` (synthetic frames) | **tested** — deterministic walk around a synthetic trunk |
| `piscan_pi.replay` (replay a raw payload) | **tested** — `source: "replay"`, bit-stable, `--repeat` shifts timestamps |
| `piscan_pi.config` (`pi/config.toml`) | **tested** — CLI > config > default precedence, loopback warning |
| `piscan_pi.verify` (pre-flight check) | **tested** — agrees with the Mac verifier |
| `piscan_pi.api` (loopback HTTP) | **tested** — health, list, get, record, points; loopback-only |
| `piscan_pi.capture` (capture daemon) | **tested** — one active capture in its own thread, Stop & Save, SIGTERM keeps the session |
| `piscan_pi.points` (PSCNPTS1 sample) | **tested** — capped/strided point sample for the viewer |
| `piscan_pi/ui` (touch UI) | **simulated** — renders on headless Chrome against the real Pi API, incl. over the tailnet; not yet opened in iPad Safari |
| `pi/scripts/install-service.sh` (systemd) | **tested** on the Pi — enabled, restarts on kill; reboot not yet observed |
| `piscan-pi record` CLI | **tested** on the Pi (aarch64, Python 3.13) |
| `scripts/list-completed.py` | **tested** on the Pi |
| `scripts/install-rsync.sh` | **tested** on the Pi (rsync 3.5.0 already present) |
| `scripts/bench-decode.py` | **measured** on the Pi — decode 4 152 packets/s; real-rate capture kept up at 0.13 cores |
| `scripts/sensor-net.sh` | **tested (--check/--plan)** on the Pi — eth0 is free, Wi-Fi carries SSH; `--apply` untested until the sensor is connected |
| `piscan_pi.l2_protocol` (L2 wire format) | **untested on hardware** — ported from the published SDK headers; exercised against synthetic packets |
| `piscan_pi.l2_source` (live UDP capture) | **untested on hardware** — captures verbatim packets + decoded frames over a real UDP socket in tests |
| Live LIO/SLAM | **not implemented** |

"Tested" means it ran on the Pi and its output was accepted by the Mac
verifier and importer. Nothing involving the L2 sensor has been run.

The Mac polls `scripts/list-completed.py` with `piscan pull` / `piscan watch`
(launchd on the Mac) and imports completed sessions itself. The Pi still never
pushes, and no Mac-side state is written here.

## Recording a session

`piscan-pi record` reads `pi/config.toml` (gitignored, machine-local) for its
default data root and source. Precedence: CLI flag > config file > default.

```bash
~/.venvs/piscan/bin/piscan-pi config           # show resolved values + warnings
~/.venvs/piscan/bin/piscan-pi record --name "Avi Redwood - Pi synthetic run" \
  --frames 40 --points 250 --rate 10 --json
```

Use `--site-id <uuid>` to group several scans of the same site, and
`--link <session-id>` to record an add-to-existing session.

### Rehearsing with replay

Replay an existing session's raw payload into a new session (`source: "replay"`):

```bash
~/.venvs/piscan/bin/piscan-pi record \
  --name "Avi Redwood - replay" \
  --replay-from ~/piscan-test-data/scans/<folder> \
  --max-frames 20 --repeat 2 --json
```

`--max-frames` truncates, `--repeat` plays the file again with shifted
timestamps so the resulting stream stays monotonic. Point values are already
f32 on disk, so a replay is bit-stable.

### Checking a session before transfer

```bash
~/.venvs/piscan/bin/piscan-pi verify ~/piscan-test-data/scans/<folder> [--json]
```

Runs the same rules the Mac enforces (schema, `COMPLETE`, sorted manifest,
manifest coverage, hashes, raw cross-check), so a bad session is caught on the
Pi rather than quarantined after transfer. The Mac still does the authoritative
check on import.

## Live capture from the L2

With the sensor on Ethernet (defaults `192.168.1.62`, host `192.168.1.2`,
sensor port 6101, host port 6201), set `recording.source = "live"` in
`pi/config.toml` or pass `--source live`:

```bash
# 1. Give the sensor interface its address (read-only unless --apply)
./pi/scripts/sensor-net.sh --check
./pi/scripts/sensor-net.sh --plan
./pi/scripts/sensor-net.sh --apply      # NetworkManager profile, no gateway

# 2. Record
~/.venvs/piscan/bin/piscan-pi capture --name "Avi Redwood - north face" --source live
# Ctrl-C = Stop & Save (SIGTERM does the same, so systemd is safe)
```

`sensor-net.sh` only ever touches the sensor interface: no gateway, no Wi-Fi, no
DNS, no SSH/Tailscale change. `--revert` removes the profile again.

A live session records **two** raw files:

```
raw/frames.bin     decoded points, piscan-frames-v1 (the preview and the Mac's input)
raw/packets.bin    every UDP datagram verbatim, piscan-packets-v1
```

`raw/packets.bin` is a `PISCANPK` + u32 version header followed by
`u64 received_ns, u32 length, bytes[length]` records. Both files are hashed into
the manifest, so the packet log is as sealed as the frames. **It is the truth of
the session**: if the decoder is wrong, the packets are still there.

Re-decode without the sensor:

```bash
~/.venvs/piscan/bin/piscan-pi decode ~/piscan-test-data/scans/<folder> --json
```

That writes a **new** session (`source: "replay"`, `frames.decoded_from: <folder>`)
from the saved packets. Nothing is ever modified in place.

Decoding notes:

- The packet layout comes from `unitree_lidar_protocol.h`; the point transform
  is a port of `parseFromPacketToPointCloud`. Both payload variants the header
  implies (1012 and 1020 bytes) are accepted, chosen by `packet_size`.
- CRC32 (the SDK's polynomial, i.e. `zlib.crc32` over header+payload) is checked;
  a bad datagram is still logged but never decoded.
- `packet_gaps` counts missing `DataInfo.seq` values across point and IMU
  packets.
- IMU is attached to a point frame only if the sample is within 200 ms; the
  exact interleaving lives in the packet log.
- The sensor is **listened to**, never commanded: nothing is sent to it. If the
  firmware leaves the lidar in standby, no packets arrive and the capture fails
  loudly after `sensor.idle_timeout` (default 15 s) rather than saving an empty
  scan.

**None of the live path has been run against a physical L2.** It is written from
the vendor's headers and tested by sending synthetic packets at the same UDP
socket; the first real capture is the acceptance test.

What *has* been measured is throughput, using the vendor's own sample recording
(`L2 Indoor Point Cloud Data.bag`: ~5 295 points per cloud at 11.95 Hz, i.e.
~63 000 points/s, IMU at 496 Hz). At that rate the Python path uses about
**13 % of one Pi core** and loses no frames; see `docs/l2-benchmark.md` and
`pi/scripts/bench-decode.py`:

```bash
~/.venvs/piscan/bin/python pi/scripts/bench-decode.py decode --packets 2000
~/.venvs/piscan/bin/python pi/scripts/bench-decode.py capture --seconds 20 --rate 211
```

## Preview honesty: poses or a blob

A frame's points are in the **sensor frame**: each revolution is centred on the
scanner. Stacking revolutions without their poses draws every scan where the
scanner wasn't, which reads as a fuzzy blob. That is not a data problem — it is
missing registration.

- Producers that know their geometry set `metadata.frames.point_frame = "sensor"`
  (live L2 capture, packet re-decode, the bag converter).
- When it is set, `/points` composes each frame with its `(x, y, z, yaw)` before
  sampling, and reports `X-Preview-Posed: 1` with `X-Preview-Frames: posed/total`.
- When it is absent the points are stacked **and the UI says so** — it never
  guesses, because a session already in world coordinates would be
  double-transformed.
- `?frame=N` returns one revolution, raw and in the sensor frame, for judging
  the sensor itself. `X-Session-Frames` carries the session's frame count for
  the slider.
- Sampling thins points **while decoding** (`iter_raw_frames(point_stride=…)`),
  so a single multi-million-point frame (a Point-LIO map) is never turned into a
  Python list first: 3.3 M points sample in ~0.3 s cold on the Pi.

A registered map therefore requires real poses, which means LIO. Until then the
vendor sample sessions are correctly labelled unregistered.

## Local API

```bash
~/.venvs/piscan/bin/piscan-pi serve          # http://127.0.0.1:8787
```

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | version, data root, free disk |
| GET | `/projects` | sessions grouped by `site_id` (what the UI calls a project) |
| GET | `/sessions[?complete=1]` | list sessions with a `verified` flag |
| GET | `/sessions/<folder>` | one session's metadata + verification |
| GET | `/sessions/<folder>/points` | `PSCNPTS1` binary sample (`?max=`, `?stride=`, `?frame=N`, ETag) |
| POST | `/sessions` | record to completion, then answer (batch; 201) |
| GET | `/captures` | the active capture, with live frame/point/Hz counts |
| POST | `/captures` | **start** a background capture (202; accepts `scan_type`) |
| POST | `/captures/stop` | **Stop & Save** the active capture (200) |
| POST | `/captures/abort` | discard it (200) |

`POST /captures` is the live path and what the UI uses. The recording runs in
its own thread, so closing the browser, losing Wi-Fi or reloading the page does
not interrupt it; `GET /captures` shows progress. `POST /sessions` remains the
batch path for tests and one-shot runs, and refuses while a capture is active —
there is only ever one recorder.

```bash
curl -s -X POST localhost:8787/captures \
  -d '{"name": "Avi Redwood - north face", "frames": 400, "points": 1200}'
curl -s localhost:8787/captures        # frames, points, elapsed, measured Hz
curl -s -X POST localhost:8787/captures/stop
```

`source: "live"` is refused with **503** and an explicit message until the L2
driver exists, rather than recording an empty session.

`POST /sessions` also accepts `source`, `site_id`, `session_id`, `link`,
`notes`, `points`, `rate`, `seed`, and for replay `replay_from`, `max_frames`,
`repeat`.

It binds loopback only; binding anywhere else requires the explicit
`--allow-non-loopback` flag, because the Pi must not expose a public listener
without approval. There is no TLS, no auth and no CORS — it is a local control
surface, not a web service.

`GET /sessions` includes sessions still being written (`.in-progress/`) with
`in_progress: true`, and their `/points` payload decodes whatever has landed so
far — so the UI can show a scan while it records.

## Touch UI

`http://127.0.0.1:8787/` serves a static touch UI from `piscan_pi/ui/`
(`index.html`, `app.css`, `app.js`). No build step, no bundler, no Node: three
files that are copied by `rsync` like everything else.

It opens on a **start screen with two choices**:

- **New project** — the new-scan dialog: name, **Exterior / Interior**, and
  frame/point counts when the source is synthetic. The project is created by its
  first scan, so there is nothing to configure first. The site type is asked
  once, stored in the session metadata, and travels with the scan to the Mac,
  where it picks the reconstruction path.
- **Open** — the project list (name, scan count, points, last activity), newest
  first. Picking one opens it.

A **project is the set of scans sharing one `site_id`** — the Pi has no
`site.json` (that catalog is Mac-derived), so projects are derived from session
metadata by `GET /projects`. Inside a project:

- the list shows that project's scans only, and every new scan joins it
  automatically (the site is already known, so "Add to existing" disappears);
- the header shows the project name; tapping it returns to the start screen.

`#p=<site_id>` opens a project directly, and `#<folder>` still opens one scan
(resolving its project first), so both are bookmarkable.

- session list with verified/source badges, 5 s refresh
- WebGL point cloud: drag to orbit, **two-finger drag to pan**, pinch or
  scroll to zoom, double-tap to reset (shift-drag or middle-drag pans on desktop)
- **New scan** (name, frames, points) and **Add to existing** (reuses the
  selected session's `site_id` and links the new session to it)
- `#<folder>` in the URL selects a session, so a scan can be bookmarked
- **Stop & save** and **Discard** appear in the header while a capture runs, with
  live frame/point/Hz counts
- the preview says whether it is **registered** (frames composed by pose) or
  **unregistered** (every revolution stacked at the origin — which is what a
  blob actually is), and a slider steps through single revolutions to inspect
  the raw sensor data

It runs as a systemd unit (`pi/scripts/install-service.sh`), so it is up
after a reboot:

```bash
./pi/scripts/install-service.sh            # install / update + start
./pi/scripts/install-service.sh --check    # diff, active, /health
./pi/scripts/install-service.sh --dry-run  # show the rendered unit
./pi/scripts/install-service.sh --uninstall
```

Reaching it from an iPad: `tailscale serve --bg 8787` on the Pi exposes
**https://raspberrypi.tail02ee1d.ts.net/** (real TLS cert, tailnet-only, the
Python listener stays on loopback). Without that, forward the port instead:

```bash
ssh -N -f -L 8787:127.0.0.1:8787 piscan   # then http://127.0.0.1:8787/
```

A session is staged in `<data-root>/.in-progress/` and promoted with a single
rename into `<data-root>/scans/<slug>--<uuid8>/`. `COMPLETE` is written last,
so a crash or power cut cannot produce a session the Mac would accept.

## Session layout

```
<data-root>/scans/<slug>--<uuid8>/
  metadata.json      immutable, in the manifest
  manifest.sha256    sha256sum format, sorted, no self-reference
  notes.md           mutable, deliberately NOT in the manifest
  raw/frames.bin     immutable, in the manifest and in metadata.raw_files
  COMPLETE           present only for finished sessions
```

`raw/frames.bin` is the lossless record (`piscan-frames-v1`, little-endian):

```
header   b"PISCANFR" + u32 version
frame    u64 timestamp_ns
         u32 point_count
         point_count * (f32 x, f32 y, f32 z)
         u8  flags          bit0 = pose, bit1 = imu
         [f32 x, y, z, yaw]                 if bit0
         [f32 ax, ay, az, gx, gy, gz]       if bit1
```

Decode with `piscan_pi.recorder.iter_raw_frames(path)`.

## Safety rules

- Do not reflash OS or remove existing apps.
- Raw recording must never depend on UI/network.
- No silent data loss; degrade preview before recording.
- No GPS/camera in baseline. No public listeners.
- Never overwrite an existing session folder; the recorder raises instead.
- Do not edit `~/Documents/piScan` by hand — it is a one-way mirror of the Mac
  checkout (`mac/scripts/sync-to-pi.sh`). See `../AGENTS.md`.
