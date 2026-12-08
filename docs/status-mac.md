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

## OpenSkp / SketchUp integration (UNRESOLVED)
- [ ] **Existing openSkp integration code not yet located.** Found only sample `.skp` files at `~/Dropbox/PROJECTS/open-cad/skp_import/` (`MCPtest.skp`, `trumans-house.skp`). `~/Dropbox/PROJECTS/scan-to-cad/` and `~/Dropbox/PROJECTS/open-cad/` inspected superficially — no clear openSkp API/CLI entrypoint identified yet.
- Blocker for: claiming/generating real `.skp` exports. Must reuse existing openSkp integration (no SketchUp Desktop/Ruby). Next: locate actual openSkp tool/API in existing projects and record entrypoint + units/origin expectations.

## Checklist (tested / simulated / untested)

### Scaffolding & contracts
- [x] Tested: directory scaffold + `.gitignore` + config examples created.
- [x] Tested: synthetic session fixture manifest verifies with `shasum -a 256 -c`.
- [ ] Untested: JSON Schema validation automated in `mac/tests` (pytest/jsonschema venv not set up yet).
- [ ] Untested: importer validates schema/IDs/paths/hashes end-to-end.

### rsync / import
- [x] Tested: Homebrew rsync 3.5.2 installed.
- [ ] Untested: `piscan import` / `mac/scripts/pull-scans` (not implemented).
- [ ] Untested: real Pi SSH import, partial-resume, hash mismatch quarantine, idempotent re-import, notes/attachments conflict staging.

### Reconstruction / Multi-Mapcher
- [ ] Untested: Multi-Mapcher clone/build (ARM64 Linux container/VM) and upstream sample run.
- [ ] Untested: synthetic overlapping sessions, no-overlap rejection, repetitive-tree rejection.
- [ ] Untested: real L2 / field scan alignment.

### Exports
- [ ] Untested: openSkp `.skp` export (blocked on locating integration).
- [ ] Untested: `.glb`/`.ply`/measurement JSON export.

## Environment notes / risks
- Python 3.15.1 is very new; Open3D wheel availability for this version/arm64 must be verified before pinning. May need a supported Python (e.g. 3.12) for the mac venv.
- Dropbox + Git: repo is initialized inside Dropbox (per user request). README warns not to use Dropbox as a live Git DB; avoid simultaneous Git operations across machines on this copy.
- No Pi hardware/L2 data yet; all capture/mapping work must be labeled simulated/fixture until physically tested.

## Next commands (planned)
```bash
# create isolated venv (outside Dropbox)
/opt/homebrew/bin/python3.12 -m venv ~/.venvs/piscan-mac  # confirm python version/wheels first
source ~/.venvs/piscan-mac/bin/activate
pip install -U pip
pip install jsonschema pytest pyyaml numpy scipy
# then: python -m pytest mac/tests
```
