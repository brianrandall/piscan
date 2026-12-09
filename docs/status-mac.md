# piScan — Mac status

**Machine:** Mac (M1 Pro / Apple Silicon), macOS 15.7.9 (arm64)
**Workspace:** `/Users/brianrandall/Dropbox/PROJECTS/piScan`
**Date:** 2026-12-07
**Role:** Mac owns offline processing, imports, Multi-Mapcher, site datum, and openSkp/Three.js exports (per README-MAC.md).

## Inventory (tested)
- [x] Tools present: `git 2.39.5 (Apple)`, `python3 3.15.1`, `node/npm`, `docker`, `tailscale`, `ssh`, `shasum`, `brew`.
- [x] `rsync` upgraded to Homebrew **rsync 3.5.2** (`/opt/homebrew/bin/rsync`); macOS openrsync 2.6.9 was also present at `/usr/bin/rsync`.
- [x] Project scaffold created in repo root; machine READMEs kept in `machine-READMEs/` (root README is the repo overview).
- [x] Git repo initialized in `/Users/brianrandall/Dropbox/PROJECTS/piScan` (branch `main`).
- [x] `contracts/` v1 scaffold created (metadata/site JSON Schemas, schema_version, synthetic fixture session). `shasum -a 256 -c manifest.sha256` passes on the synthetic fixture (tested).
- [x] Python 3.12.15 venv at `~/.venvs/piscan-mac` (outside Dropbox), `piscan` installed editable.
- [x] **81 tests pass** (`~/.venvs/piscan-mac/bin/pytest mac/tests`); the Pi
  package adds 80 more (`PYTHONPATH=pi pytest pi/tests`).

## OpenSkp / SketchUp integration (UNRESOLVED)
- [ ] **Existing openSkp integration code not yet located.** Found only sample `.skp` files at `~/Dropbox/PROJECTS/open-cad/skp_import/` (`MCPtest.skp`, `trumans-house.skp`). `~/Dropbox/PROJECTS/scan-to-cad/` and `~/Dropbox/PROJECTS/open-cad/` inspected superficially — no clear openSkp API/CLI entrypoint identified yet.
- Blocker for: claiming/generating real `.skp` exports. Must reuse existing openSkp integration (no SketchUp Desktop/Ruby). Next: locate actual openSkp tool/API in existing projects and record entrypoint + units/origin expectations.

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Tested: directory scaffold + `.gitignore` + config examples created.
- [x] Tested: synthetic session fixture manifest verifies with `shasum -a 256 -c`.
- [x] Tested: JSON Schema validation via `jsonschema` (draft 2020-12, strict UUID/date-time checkers) in `mac/piscan/contracts.py`.
- [x] Tested: `piscan verify` validates schema, `COMPLETE`, sorted manifest, manifest coverage, file hashes, and the `metadata.raw_files ↔ manifest ↔ disk` cross-check.
- [x] Tested: rejection paths — traversal/absolute/NUL paths, symlinks, unsorted/duplicate/self-referencing manifests, tampered raw bytes, missing `COMPLETE`, in-progress status, undeclared raw files, mutable files listed in the manifest.

### rsync / import
- [x] Tested: Homebrew rsync 3.5.2 installed; Pi has rsync 3.5.0.
- [x] Tested: `piscan import --session` (local fixture) with staging, verification, atomic promotion, idempotent re-import, note-preservation, hash-mismatch quarantine, and destination-conflict quarantine.
- [x] Tested: **real Pi import** — fixture copied Mac → Pi, listed over SSH, pulled back with `piscan import --host piscan --remote-root /home/brain/piscan-test-data`, hashes verified, second import `UNCHANGED`.
- [x] Tested: `piscan import --host/...` preflight `COMPLETE` check and rsync command assembly, including SSH-failure and rsync-failure reporting.
- [ ] Untested: partial-resume after an interrupted transfer.
- [x] Pi side: `pi/scripts/install-rsync.sh --check` passed on the Pi (rsync 3.5.0); no install was needed.

### Pi-generated sessions
- [x] Tested: `mac/tests/test_pi_recorder.py` records with the Pi package and
  asserts the Mac verifier and importer accept it (import → `already-imported`,
  interrupting session → quarantined, tampered raw → rejected).
- [x] Tested: **real Pi recording** (`519ddd17-…`, 40 frames / 10 000 points)
  imported over SSH, verified, cataloged as a new site, re-import `UNCHANGED`.
- [x] Tested: **real Pi replay** (`3b32c39b-…`, 6 frames × 2 repeats) imported,
  verified, and confirmed bit-identical to its source points; timestamps stay
  monotonic across repeats.
- [x] Tested: `pi/config.toml` drives the Pi recorder (data root + source), with
  CLI flags overriding it.
- [x] Tested: the Pi's own verifier and the Mac verifier agree on valid and
  tampered sessions (counts and failures match).
- [x] Tested: sessions recorded through the Pi's loopback API imported on the
  Mac; reusing a `site_id` grouped two sessions under one site
  (`0f7b5c56`, revision 2).
- [x] Tested: the 180 000-point session recorded for the UI demo
  (`c84e2388`, 2 167 575 bytes) imported, verified, and cataloged.
- [x] Simulated: the touch UI was exercised in headless Chrome (WebGL via
  SwiftShader) through an SSH tunnel to the **real Pi server** — 7 sessions
  listed, 180 000 points drawn, `#<folder>` deep link honoured. Not yet opened
  on an iPad or on a physical touchscreen.
- [x] Tested: `https://raspberrypi.tail02ee1d.ts.net/` (Tailscale Serve → Pi
  loopback) serves the UI and API from the Mac; `POST /sessions` through it
  created `daf6b5af`, which imported and verified on the Mac.
- [ ] Untested: real L2 capture, sustained capture throughput, touch input on
  real hardware.

### Catalog
- [x] Tested: `piscan catalog` derives valid `site.json`, stable revisions, incremental revision on new sessions, archived membership for missing scans, `--check` without writes.

### Reconstruction / Multi-Mapcher
- [ ] Untested: Multi-Mapcher clone/build (ARM64 Linux container/VM) and upstream sample run.
- [ ] Untested: synthetic overlapping sessions, no-overlap rejection, repetitive-tree rejection.
- [ ] Untested: real L2 / field scan alignment.

### Exports
- [ ] Untested: openSkp `.skp` export (blocked on locating integration).
- [ ] Untested: `.glb`/`.ply`/measurement JSON export.

## Environment notes / risks
- Python 3.15.1 is very new; Open3D wheel availability for this version/arm64 must be verified before pinning. The Mac venv therefore uses Homebrew Python **3.12.15**.
- Dropbox + Git: repo is initialized inside Dropbox (per user request). README warns not to use Dropbox as a live Git DB; avoid simultaneous Git operations across machines on this copy.
- No Pi hardware/L2 data yet; all capture/mapping work must be labeled simulated/fixture until physically tested.
- `piscan import` resolves `rsync` from PATH. Confirm it resolves to `/opt/homebrew/bin/rsync` (3.5.2) before real transfers.
- Pi access: `ssh piscan` uses `~/.ssh/piscan_ed25519`. The Pi's LAN port 22 is filtered; SSH goes over Tailscale, whose ACL uses **check mode** — approve the login URL when prompted. LAN IP 192.168.50.211 responds to ping but not SSH.
- Pi checkout lives at `/home/brain/Documents/piScan` (user-chosen). It has no GitHub deploy key, so source is pushed with `mac/scripts/sync-to-pi.sh` (one-way, no `--delete`, refuses a dirty Pi checkout).

## Next commands (planned)
```bash
source ~/.venvs/piscan-mac/bin/activate
piscan verify contracts/fixtures/session-synthetic
piscan import --data-root ~/piScan-data --host piscan \
  --remote-root /home/brain/piscan-test-data --scan <folder> --json
piscan catalog --data-root ~/piScan-data
mac/scripts/sync-to-pi.sh            # push source changes Mac -> Pi
```
