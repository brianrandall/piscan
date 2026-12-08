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
- [x] **73 tests pass** (`~/.venvs/piscan-mac/bin/pytest mac/tests`).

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
- [x] Tested: Homebrew rsync 3.5.2 installed.
- [x] Tested: `piscan import --session` (local fixture) with staging, verification, atomic promotion, idempotent re-import, note-preservation, hash-mismatch quarantine, and destination-conflict quarantine.
- [x] Tested: `piscan import --host/--remote-root/--scan` command assembly and preflight `COMPLETE` check (unit-tested with a stubbed rsync; **not yet run against a real Pi**).
- [ ] Untested: real Pi SSH import, partial-resume, notes/attachments conflict staging across machines.
- [ ] Pi side: `pi/scripts/install-rsync.sh` added (installs/checks rsync >= 3.1); **not yet run on the Pi**.
- [ ] Untested: end-to-end transfer against the real Pi; see `docs/transfer-runbook.md`.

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

## Next commands (planned)
```bash
source ~/.venvs/piscan-mac/bin/activate
piscan verify contracts/fixtures/session-synthetic
# once the Pi is reachable and rsync is installed there:
ssh scanner@piscan 'python3 ~/piScan/pi/scripts/list-completed.py --data-root /mnt/piscan-data --complete --json'
piscan import --data-root ~/piScan-data --host scanner@piscan \
  --remote-root /mnt/piscan-data --scan <folder> --json
piscan catalog --data-root ~/piScan-data
```
