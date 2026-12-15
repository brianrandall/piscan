# AGENTS.md — piScan

Both machines run OpenCode. Read this before acting.

## Authority

- The **Mac checkout** (`~/Dropbox/PROJECTS/piScan`) is authoritative for source.
- The **Pi checkout** (`~/Documents/piScan`) is a run-only mirror. It is kept in
  sync one-way by `mac/scripts/sync-to-pi.sh`.
- Unless the user explicitly reassigns ownership, the **Mac session authors
  code, runs tests, commits and pushes**. The Pi session does not edit source,
  commit, push, rebase, or `git pull` into a dirty tree.
- If the Pi checkout has local changes, stop and report them. Do not `--force`
  a sync or reset the tree without the user's approval.

## Machines

| | Mac | Pi |
| --- | --- | --- |
| Repo | `~/Dropbox/PROJECTS/piScan` | `~/Documents/piScan` |
| Data root | `~/Dropbox/PROJECTS/piScan/app` | `~/piscan-test-data` (`/mnt/piscan-data` later) |
| Role | import, verify, catalog, reconstruction, exports | capture, live map, local API/UI, storage |

## Non-negotiables

- Never delete or overwrite scan data. Raw recordings are the source of truth.
- No fake "done": label every feature **tested**, **simulated**, or **untested**
  in `docs/status-mac.md` / `docs/status-pi.md`.
- No cloud dependency for capture or processing.
- No SketchUp Desktop or Ruby plugins; reuse the existing openSkp integration.
- Do not reflash the Pi OS, change SSH/Tailscale/RustDesk settings, remove
  installed apps, or add public listeners without explicit approval.
- Keep runtime data, venvs, secrets and generated models out of Git.
- Contract changes (`contracts/`) are coordinated: Mac owns schemas and
  compatibility tests; Pi proposes changes in `docs/status-pi.md`.

## Provisional decisions (revisit with real L2 data)

- **The L2 ingest path is provisional.** We listen on UDP and decode from a
  port of the published SDK headers, recording every datagram verbatim to
  `raw/packets.bin` as well. No live capture has been run against the sensor
  yet. Expect the wire layout, gap accounting, IMU attachment and the
  `piscan-packets-v1` container to change once real data exists; re-decode
  from the packet logs rather than re-scanning.
- **Do not treat the decoder as verified** in any status doc until a real
  capture has been inspected.

## Verified state (2026-12-09)

- Mac ↔ Pi rsync/import pipeline works end-to-end with the synthetic fixture.
- Pi: Debian 13, Python 3.13.5, rsync 3.5.0, no SSD attached yet, no Node.
- **The Unitree L2 is owned but not connected** (the Mac session is remote).
  Do not treat L2 work as blocked on purchase; do not claim hardware tests
  until the sensor is physically attached.
- Pi SSH is Tailscale; the `ssh` ACL rule is **accept** (changed from `check`)
  so unattended `piscan watch` imports work. LAN port 22 is filtered.
