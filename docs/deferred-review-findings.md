# Review findings (2026-12-15; status updated 2026-12-16)

A code review of `mac-dev` at `40e080d` reproduced five bugs on temporary data
(real scans and services untouched). **All five are shelved by user decision
until the L2 is attached and real-capture tests can run.** None is fixed yet.
Re-check each before fixing; line numbers are from that commit.

Baseline at review time: 132 Mac / 138 Pi tests passing.

## Status update (2026-12-16, field-capture readiness)

- **1a FIXED:** finalize failure (or any recording failure with staged bytes)
  now closes writers and preserves `.in-progress/...` with raw `frames.bin` and
  `packets.bin` (plus `PRESERVE.txt`), instead of calling `abort()`. Explicit
  abort still discards; tests cover finalize failure for both synthetic frames
  and a live UDP capture with packet log. A zero-frame silent sensor with no
  staged payload still leaves nothing.
- **1b OPEN:** transport rsync/SSH failure still quarantines permanently.
- **2a/2b FIXED:** `record_replay` carries source `point_frame` (e.g. sensor);
  repeat offset accumulates so `--repeat 3` timestamps are strictly increasing;
  tests cover both.
- **3 PARTIAL:** RANSAC/explicit max radius raised to 3.0 m (redwood diameter
  6 m), `DEFAULT_MAX_HEIGHT` raised to 30 m, `find_trunks` default
  `max_base_radius` raised to 2.0 m and exposed via `piscan site build
  --max-base-radius/--max-height/--max-eccentricity`; `TrunkFit.fitted` now
  uses the same max radius; `radius_at` only labels a platform measured when
  within 3 cm of an actual slice (10 cm above last slice is now inferred).
  Tests include 2.7 m diameter trunk and platform just above last slice.
- **4 OPEN:** site/export session selection and separate SKP fit remain.
- **5 OPEN:** clean install still lacks numpy/scipy in pyproject (field laptop
  uses `~/.venvs/piscan-mac`, which has them).

| # | Area | Status | Core of the bug | Files |
| --- | --- | --- | --- | --- |
| 1a | Pi capture recovery | reproducible | A finalize failure (`OSError`/`RecorderError`) calls `recorder.abort()` and deletes the staged `raw/frames.bin` **and** verbatim `raw/packets.bin`. Only a mid-capture failure that still finalizes keeps an `interrupted` session. | `pi/piscan_pi/capture.py:407-414`, `pi/piscan_pi/recorder.py:612-631` |
| 1b | Pull quarantine | reproducible | Any rsync/SSH failure is written to `.pull-state.json` as a permanent quarantine with a timestamp that is never consulted; `piscan watch` then skips that valid session until `--retry-quarantined`. | `mac/piscan/pull.py:269-275`, `:311-318`, `mac/piscan/importer.py:164-169` |
| 2a | Replay `point_frame` | reproducible | `record_replay` drops `frames.point_frame = "sensor"` (writes `None`), so the Mac's `load_points` neither composes nor refuses the stacked sensor-frame cloud — it treats it as world geometry. | `pi/piscan_pi/replay.py:96-113`, `mac/piscan/skp_export.py:69-106` |
| 2b | Replay `--repeat` | reproducible | Repeat offset does not accumulate: `offset = last_ns - first_ns + step` uses already-offset values. `--repeat 3` gives relative ms `0..900, 500..900, 500..900` (not strictly increasing). Existing test only covers `repeat=2`. | `pi/piscan_pi/replay.py:87`, `pi/tests/test_config_replay.py:204-206` |
| 3 | Redwood trunk fitting | reproducible | RANSAC radius cap `1.2 m` / `region_radius` rejects a clean 2.7 m diameter trunk both auto and manual; `find_trunks` `max_base_radius = 0.5 m` rejects it automatically; `DEFAULT_MAX_HEIGHT = 6.0 m` hides platforms above 6 m. Platform 10 cm above the last slice is labelled `measured` because `radius_at` accepts `abs(z - slice.z) <= 0.2 m`. | `mac/piscan/reconstruct.py:31`, `:84`, `:96`, `:172-178`, `:253`, `:492`, `:562` |
| 4 | Shared site model | reproducible / not built | `site build --project` picks one session by `p.stat().st_size` (directory entry size, all 224 B → tie); `export --project` exports every session. `export --mode site` re-fits inside `export_site` and never reads `site.json`, so SKP and GLB are separate fits with no shared artifact; GLB has only layer meshes, no tree IDs. Packet log → decode exists, but offline registration is only a manual Docker recipe (`docs/lio-first-run.md`), no committed script or PCD→session converter. | `mac/piscan/cli.py:245`, `:329-345`, `mac/piscan/skp_export.py`, `mac/piscan/site_document.py` |
| 5 | Clean Mac install | reproducible | `pip install -e './mac[test]'` installs only `jsonschema`; `piscan --help` and `piscan verify` fail with `ModuleNotFoundError: numpy` because `cli.py` imports `site_document`, which imports `numpy`/`scipy` at module top. `trimesh`/`openskp`/`CSF` are optional, though `write_site` silently writes `exports.glb: null` if `trimesh` is missing. | `mac/README.md:16-19`, `mac/pyproject.toml:11`, `mac/piscan/cli.py:14`, `mac/piscan/site_document.py:26` |

## Suggested fix order (when resumed)

1. **Capture failure handler** (1a) — on finalize failure leave the staging dir in
   `.in-progress` marked failed/interrupted instead of aborting; discard only on
   explicit abort.
2. **Pull state** (1b) — don't persist transport failures as permanent quarantine;
   make sticky quarantine content-only and/or expire it.
3. **Replay fidelity** (2) — carry `point_frame` into replay metadata and
   accumulate the repeat offset; test repeat ≥ 3.
4. **Trunk limits** (3) — raise/parameterise the RANSAC radius and region bounds
   for large redwoods; tie `max_height` to the requested platform height; require
   `z <= measured_top` for `measured`; add `measured_from_z` and gap markers.
5. **One site model** (4) — explicit deterministic session selection; make
   `export` consume `site.json` so SKP and GLB share one fit/origin/ID set; commit
   the Point-LIO recipe and PCD→session converter as one repeatable chain.
6. **Clean install** (5) — declare `numpy`/`scipy` or move them behind lazy
   imports so `verify`/`import`/`catalog`/`pull` stay light; make README setup
   tested.

## Still requires the actual L2 and a field measurement

- UDP packet decode against real datagrams (payload layout, CRC, gap counting),
  sensor start/standby behaviour, timestamps/IMU sync, live capture at full rate.
- Point-LIO on real L2 data and drift over a real walk.
- Trunk-profile accuracy vs a tape-measured trunk (especially the 2.7 m case —
  all fitting checks above were synthetic).
- CSF terrain on the real hillside; openSkp SKP measured in SketchUp against a
  known baseline.
