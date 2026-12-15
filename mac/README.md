# piScan Mac workspace

Mac owns: SSH/rsync import, offline reconstruction, Multi-Mapcher alignment, geometry fitting, and exports via existing openSkp + Three.js formats (see `../README.md` and `../machine-READMEs/README-MAC.md`).

## Status

`piscan` (verify / import / pull / watch / catalog) is implemented and tested
against the shared synthetic fixture and the real Pi. Reconstruction,
Multi-Mapcher and exports are still scaffold-only. See `../docs/status-mac.md`.

## Local setup

Use a Python venv **outside Dropbox**:

```bash
/opt/homebrew/bin/python3.12 -m venv ~/.venvs/piscan-mac
~/.venvs/piscan-mac/bin/pip install -U pip
~/.venvs/piscan-mac/bin/pip install -e './mac[test]'
~/.venvs/piscan-mac/bin/pytest mac/tests
```

Rsync: use Homebrew rsync (`/opt/homebrew/bin/rsync`, 3.5.2). The macOS
openrsync at `/usr/bin/rsync` is 2.6.9 and is not what imports are tested with.
`piscan import` calls whatever `--rsync-bin` points at; make sure PATH resolves
to the Homebrew build during transfers.

## Local web app (`piscan serve`)

`piscan serve --data-root app [--port 5199]` runs the local, offline Mac web
app (working name piScan Studio) bound to `127.0.0.1` only. It is read-only for
model/scans; the Inbox card uploads/scans files into the inbox registry
(capture IDs, sha256, detected format/version, status/errors) and can import a
queued HouseCapture bundle: it is moved hash-verified into
`raw/<capture_id>/`, extracted safely under `processed/<capture_id>/bundle/`,
and written to canonical `model/scene.json`, `model/transforms.json` and
`model/measurements.json` (validated against `contracts/*.schema.json`). The
Captures card lists rooms/assets; the 3D model tab renders the canonical
interior model and the 2D plan tab draws its dimensioned floor plan (imperial
to 1/16") from `model/measurements.json`. Project browser covers scan type,
sessions, inbox entries by source folder (`piscan/`, `3d-model-anything/`,
`photos/`, `other/`), exports and `site.json` summary, plus three viewer modes: **Point cloud** (Three.js preview of a
selected session's raw point sample), **3D model** (Three.js meshes from
`site.glb` with layer toggles), and **2D site plan** for projects with
`site.json` (datum + elevation slider/imperial entry for horizontal trunk
sections, measured/interpolated/no-data labels, equivalent/major/minor
diameters, tree pair spacing/clearance, toggleable dimensions panel, optional
fitted planes, optional 3D section plane, per-tree taper/lean/centre-drift
profile panel, and `Export section` saving JSON under `exports/sections/`).
UI assets live in `mac/piscan/ui/`; three.js 0.169.0
and GLTFLoader are vendored under `ui/vendor/` (MIT). All measurements are
displayed in imperial feet-inches to the nearest 1/16" in the UI; the stored
`site.json`/API model stays in metres.

## Data layout

A **project** is the set of scans sharing one `site_id`. The Mac keeps each
project in its own folder with its scans inside:

```
~/Dropbox/PROJECTS/piScan/app/
  projects/
    avi_redwood_hillside--456a74d0/
      project.json                    membership, revision, anchor
      scans/avi_redwood_hillside--456a74d0/
      exports/                        exported .skp / .glb / index.json
      inbox/                          dropped capture exports awaiting ingest
        piscan/                       incoming Pi captures
        3d-model-anything/            HouseCapture exports / ZIP bundles
        photos/                       independent site reference photos
        other/                        any other capture export / bundle
  .incoming/    transient rsync staging
  .quarantine/  failed imports with REPORT.txt
```

`site_id` keeps its name because it lives inside `metadata.json`, which the
manifest seals — renaming it would rewrite every finalized capture. Everything
you read says project. `piscan migrate` moves an older `scans/` + `sites/` data
root into this shape (`--dry-run` first; it only renames, never copies, never
overwrites).

## Commands (implemented)

```bash
# Verify a finalized session (schema + COMPLETE + manifest + raw-file hashes)
piscan verify <session-dir> [--json]

# Import a local session folder
piscan import --data-root ~/Dropbox/PROJECTS/piScan/app --session <session-dir>

# Import over SSH/rsync from the Pi (Mac initiates; never uses --delete)
piscan import --data-root ~/Dropbox/PROJECTS/piScan/app \
  --host piscan --remote-root /home/brain/piscan-test-data \
  --scan avi_redwood_initial--a1b2c3d4

# Import every completed session the Mac does not have yet (one pass)
piscan pull --data-root ~/Dropbox/PROJECTS/piScan/app --host piscan \
  --remote-root /home/brain/piscan-test-data [--dry-run] [--json]

# Keep polling, importing and cataloging; backs off when the Pi is away
piscan watch --data-root ~/Dropbox/PROJECTS/piScan/app --host piscan \
  --remote-root /home/brain/piscan-test-data --interval 15

# Run `piscan watch` as a per-user launchd agent (starts at login)
mac/scripts/install-agent.sh --remote-root /home/brain/piscan-test-data
mac/scripts/install-agent.sh --check
mac/scripts/install-agent.sh --uninstall

# Write a scan as a SketchUp .skp block model (needs `pip install openskp`)
piscan export --data-root ~/Dropbox/PROJECTS/piScan/app --project <project> --voxel 0.5

# Derive project catalogs (project.json) from imported scans
piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app [--check]
piscan catalog --data-root ~/Dropbox/PROJECTS/piScan/app --set-type PROJECT=interior
piscan serve --data-root ~/Dropbox/PROJECTS/piScan/app        # localhost web app, port 5199

# One-time: move a flat scans/ + sites/ data root into projects/
piscan migrate --data-root ~/Dropbox/PROJECTS/piScan/app --dry-run
piscan migrate --data-root ~/Dropbox/PROJECTS/piScan/app

# Push source changes to the Pi (one-way; refuses a dirty Pi checkout)
mac/scripts/sync-to-pi.sh [--dry-run]
```

Behaviour guarantees enforced by `mac/tests`:

- A session is only promoted to `scans/` after schema, `COMPLETE`, manifest and
  raw-file hash checks pass (`metadata ↔ manifest ↔ disk` cross-check).
- Failed imports move to `.quarantine/<name>-<utc>/` with a `REPORT.txt`; they
  never land in `scans/`.
- Re-importing identical immutable content is a no-op. Same identity with
  different content is quarantined rather than overwritten.
- Local `notes.md` edits survive re-imports (mutable files are never copied over
  an existing session).
- `project.json` keeps previously listed sessions as `status: "archived"`
  instead of dropping them; writes are atomic and revisions only increment on
  change.
- Identity is `metadata.session_id`, never the folder name: renaming a project
  folder does not cause a duplicate import.
- `pull`/`watch` import only sessions the Pi marks completed, match local
  sessions by `session_id` (falling back to folder), and never delete or
  overwrite anything. A known-bad session is remembered in `.pull-state.json`
  so polling cannot re-quarantine it forever (`--retry-quarantined` re-tries).

## Proposed commands (to implement)

- `piscan reconstruct --session <uuid>`
- `piscan align --site <uuid> [--sessions <uuid,...>]`
- `piscan review --run <uuid>`
- `piscan approve --run <uuid>`
- `piscan export --site <uuid> --version <id>`

## Safety rules

- Mac initiates transfers; no `--delete`; never overwrite a valid completed scan.
- Validate manifest hashes before promoting imports.
- Notes/attachments are mutable: never silently overwrite local edits.
- No SketchUp Desktop / Ruby. openSkp integration must be located/reused (currently unresolved).
