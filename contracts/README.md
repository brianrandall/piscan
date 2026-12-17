# piScan contracts (v1)

Shared, versioned contract between Pi (capture) and Mac (import/processing). Both agents read the same version before building. Mac owns shared schemas and compatibility tests; Pi proposes changes via `docs/status-pi.md`.

## Files
- `schema_version.txt` — current contract version (`1`).
- `metadata.schema.json` — immutable-per-finalized-session scan metadata (`metadata.json` inside a session folder).
- `project.schema.json` — Mac-derived project catalog
  (`projects/<slug>--<uuid8>/project.json`). A **project** is the set of
  scans sharing one `site_id`; that field keeps its name because it lives
  inside `metadata.json`, which the manifest seals.
- `site.schema.json` — the earlier Pi-side catalog shape, kept for
  compatibility; the Mac writes `project.json`.
- `external-dataset.schema.json` — reserved descriptor for non-LiDAR external
  datasets (drone/ground photos, photogrammetry, splats, orthophotos/DEMs);
  LiDAR remains the measurement authority (see `docs/external-data.md`).
- `fixtures/` — small synthetic fixtures and sample manifests for shared tests.

## Rules (from shared README)
- Paths are **relative** and must remain within the session/data root (no absolute paths, no `..`, no NUL).
- IDs are full UUIDs (suffix in folder name is not identity). Display names may duplicate.
- `manifest.sha256`: conventional `sha256sum`/`shasum -a 256` format lines, **sorted**, relative to scan folder, **no self-reference**.
  - Includes immutable capture files: `metadata.json`, raw files, trajectory, preview, coverage (when present).
  - Excludes mutable items: `notes.md`, `attachments/`, `COMPLETE`, and the manifest itself.
- Finalization is atomic: write `COMPLETE` last after flush + hash verification. Incomplete sessions stay recoverable and are never auto-discarded.
- `site.json` is Pi-owned catalog state (versioned, atomically updated). Mac imports catalog snapshots read-only and keeps datum/alignment in its own derived workspace.

## Validation (Mac)
- `shasum -a 256 -c manifest.sha256` (from inside the session folder) verifies immutable capture files.
- JSON Schema validation for `metadata.json` and `site.json` via `jsonschema` (see `mac/tests`).

Status: schemas are a v1 scaffold based on the README; treat as the starting contract and evolve only with coordinated, backward-compatible changes.
