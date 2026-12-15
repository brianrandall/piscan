# piScan master to-do list

_Updated 2026-12-15._ This is the single running list for piScan, the Mac
processing app, and the interior companion work. Keep it honest: mark items
**done** only with a check (tested on real data or named fixture), and keep
tested / simulated / untested labels in the status docs.

## Done (recent foundations)

- [x] Mac data root moved to `~/Dropbox/PROJECTS/piScan/app` (git-ignored).
- [x] Every project folder has an `inbox/` for dropped capture exports
  (created automatically by catalog/import/migrate; existing projects updated).
- [x] Existing indoor demo projects (`l2_sample_indoor_unitree`,
  `lio_map_indoor_point_lio`, `lio_map_indoor_full_point_lio`) classified
  `interior`; `piscan catalog --set-type PROJECT=TYPE` sets/backfills the
  Mac-owned `project.json` type without touching sealed session metadata.
- [x] Exterior pipeline: Pi capture (synthetic/replay verified; live L2
  untested), Mac import/catalog, Point-LIO maps, trunk profiles, CSF terrain,
  `site.json` + `site.glb`, openSkp export, Sculta framing demo.
- [x] Interior is **not** 3D Model Anything-only: existing indoor L2 / LIO
  demo data is classified interior, and the project `inbox/` can accept other
  sources too (adapters to be built).

## Mac-hosted processing web app (single source for views and exports)

Offline localhost-only web app on the Mac (no Pi hosting, no cloud). One place
to view every project's rendered data and produce exports from the same
approved geometry.

- [ ] App skeleton: local server in `mac/` (`piscan serve` or similar), static
  offline UI, reads the data root `app/`; localhost-only by default.
- [ ] Project browser: list all projects (exterior/interior, sessions,
  `inbox/` contents, exports, `site.json` status).
- [ ] Three.js 3D project view: render each project's model/point cloud;
  reuse or adapt existing Pi viewer code; state clearly when a cloud is
  unposed.
- [ ] 2D layout view: floor-plan/site plan view from the same model, with
  **toggleable trunk dimensions** (diameter, measured top, platform height,
  measured vs inferred provenance).
- [ ] Single processing path: `export skp` and `export glb` from the same
  reviewed/source geometry (`site.json` as source of truth); show exactly what
  was used and its provenance. No separate refits drifting from the views.
- [ ] Review/edit controls for the fields the app is allowed to change; keep
  all edits in Mac-owned overlay/model data, never in sealed scans.
- [ ] Inbox viewer/import portal: see files dropped in `project/inbox/` and
  trigger the appropriate importer (3D Model Anything ZIP, interior models,
  other capture exports) into that project.

## Interior scanning companion (separate app; shares conventions, not piScan code)

Interior sources are open: **3D Model Anything** (native iPad app, one input)
and **L2 interior** scans (piScan capture path), plus future inbox sources.
Wes Bos's repo is the reference/toolkit for bundle parsing and refinement, not
the only source of interior geometry.

- [ ] Conventions decision after inspecting `site.json`, openSkp and PyMuz:
  metres internally, explicit axis conversion, stable object IDs, origin, and
  measurement provenance. Interior schema lives in the companion unless the
  exterior schema genuinely fits.
- [ ] Companion skeleton (local Mac web app; data under `app/interior/` or via
  project `inbox/`): inbox watcher + upload form writing to the same inbox;
  originals preserved outside Git with hashes, never overwritten.
- [ ] First supported interior ingest: 3D Model Anything single-room ZIP
  (`house-capture/5`): preserve original RoomPlan JSON, mesh, photos, depth
  and capture transforms; parse walls/doors/windows/openings from RoomPlan,
  preserve original room indices and session transforms; missing optional
  inputs flagged, not errors.
- [ ] Editable interior geometry model with per-field provenance
  (captured / edited / inferred).
- [ ] Shared renderer: clean dimensioned 2D floor plan and Three.js 3D view of
  the **same** editable geometry; scan overlay toggle; edit wall and opening
  dimensions; dimensions clearly show capture vs edit vs inferred.
- [ ] Exports: openSkp `.skp` and `.glb` from one reviewed interior model;
  pass structured dimensions to PyMuz where its inputs fit.
- [ ] Refinement workflow: use Wes's `scan-to-threejs` agent workflow against
  the real bundle once basic import works, with matched-camera evidence.
- [ ] Prove scale and orientation on one tape-checkable real room: compare
  overall wall length, a door opening, ceiling height across plan, 3D view
  and SketchUp; report actual discrepancies and scan gaps.
- [ ] Two connected rooms: reuse upstream placement transforms where present;
  flag separate visits with unresolved placement for review.
- [ ] Other interior sources: L2 interior sessions from Pi (`scan_type:
  interior`), generic point-cloud/mesh inbox exports; same editable-model
  handoff where they fit. Do not force interior into exterior `site.json`.
- [ ] Handoff into master model: reviewed interior geometry can be ingested
  into a project's master model / project browser alongside exterior site
  data via a narrow contract.

## Exterior / L2 next steps

- [ ] Repeatable Mac path from a **native Pi packet log** → offline
  registration → site model: commit Point-LIO recipe + PCD→session converter
  (currently only a manual Docker recipe in `docs/lio-first-run.md`).
- [ ] Physical L2 scan field test once the sensor is connected: decode, live
  capture, registration drift, trunk/terrain geometry, openSkp measured in
  SketchUp.
- [ ] Site/export consistency: explicit deterministic session selection for
  `site build --project`; have SKP and GLB consume the same `site.json`
  geometry, origin and tree IDs instead of separate fits.
- [ ] Interior plane export for L2 interior scans (walls/floors as real
  rectangles) if it complements the companion interior model.
- [ ] Platform-height scoring; tighten automatic trunk detection on a real
  bare-trunk scan (leafy park still accepts shrubs).
- [ ] Sculta GPL boundary: external CLI only, never linked/bundled.
- [ ] Known review bugs deferred until the L2 is attached — see
  `docs/deferred-review-findings.md` (capture finalize failure deletes staged
  data, pull quarantine, replay `point_frame`/`--repeat`, redwood limits and
  measured labelling, clean-install deps). Not fixed yet; re-check before
  fixing.

## Blocked / awaiting hardware or real input

- [ ] Real L2 sensor connected: UDP decode correctness, timestamps/IMU sync,
  full-rate capture, Point-LIO on real data, field accuracy.
- [ ] First real iPad room ZIP in a project `inbox/` (dissect contents before
  finalising the interior schema) and a tape-measured room for scale proof.
- [ ] Real redwood / bare-trunk scan for trunk-model validation.

## Reference

- Status: `docs/status-mac.md`, `docs/status-pi.md`
- Review findings (deferred): `docs/deferred-review-findings.md`
- Site document: `docs/site-json.md`; reconstruction: `docs/reconstruction.md`
- Transfer: `docs/transfer-runbook.md`; Mac setup: `mac/README.md`
