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
| Data root | `~/piScan-data` | `~/piscan-test-data` (`/mnt/piscan-data` later) |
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

## Verified state (2026-12-09)

- Mac ↔ Pi rsync/import pipeline works end-to-end with the synthetic fixture.
- Pi: Debian 13, Python 3.13.5, rsync 3.5.0, no SSD attached yet, no Node.
- **The Unitree L2 is owned but not connected** (the Mac session is remote).
  Do not treat L2 work as blocked on purchase; do not claim hardware tests
  until the sensor is physically attached.
- Pi SSH is Tailscale + check mode; run `ssh piscan` and approve the URL if
  prompted. LAN port 22 is filtered.
