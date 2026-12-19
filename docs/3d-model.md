# Mac 3D model

The **3D model** tab offers each available Point-LIO and merged map. The
current registered point-cloud selection carries over. Merged scans sort
first. HouseCapture remains the default for a canonical interior scene.
**Fitted site** still opens site.glb, which uses the same fit as the 2D plan.
Changing the 3D source never refits the plan or changes an SKP.

## Controls

- **Surface** shows locally supported triangles. **Detail** shows measured
  returns farther from mesh vertices, excluding fitted bark. Hide both for
  the simplified hillside, trunks and walking paths.
- **Trunks** uses 48-sided rings. **Ground** is the smoothed grade.
  The fitting and base extensions use the SKP algorithms. The display
  reuses matching export profiles when available. Tree IDs are per map.
- **Paths** shows placed Point-LIO trajectories with a colour per source.
  Hover the legend for the source. Routes follow the estimated grade with
  a small display offset when all retained positions fall on the terrain.
  Otherwise they stay at recorded sensor height. A stationary recording
  gets one dot at its median location when 95% of the horizontal positions
  lie within 35 cm of that location. Paths keep samples about 12 cm apart,
  split at jumps over 2 m and interpolate a smooth line for display. Missing
  poses produce no marker. The approximate route is for orientation.
- **Points** overlays registered XYZ in cyan. The viewer samples at most
  1.5 million points per map for this overlay and Detail. Geometry fitting
  uses the full finite map. The separate Point cloud tab keeps its own
  preview and per-frame controls.
- **Cut above** clips the selected map at an absolute Z elevation in its
  own coordinate frame, in one-inch steps. Each visible trunk section
  interpolates its centre and radius at that height. This is independent of
  the 2D plan's datum and does not change section exports. The plan's
  original plane overlay remains available with the fitted site.
- **Top view** looks straight down with an orthographic projection. Pan
  and zoom retain that projection. Orbit or **Reset view** returns to
  perspective.

## Processing

GET /api/projects/{project}/sessions/{session}/scan-model reads a registered
map. The PSM1 payload has an eight-byte prefix (magic and little-endian
uint32 padded JSON length), JSON metadata and six aligned arrays. The
arrays contain scan positions and indices, ground positions and indices,
point positions and detail indices, alternating float32 and uint32. World
coordinates are Z-up metres. No external assets or network service are
needed beyond the Mac app.

The viewer targets up to 420,000 context triangles. Sparse regions can
stay open, and short gaps may be interpolated. Fitted circles complete
unseen bark. Ground in unobserved areas is approximate. Check points
before relying on geometry for layout. This view has no effect on capture,
registration, merge transforms or the export pipeline.

The first request builds geometry in memory. A small existing point
preview can appear during the build. The Mac serializes builds and caches
the three most recent payloads per process, keyed by session and input
file stamps. Switching views cancels the browser request. An in-progress
server calculation can still complete and populate the cache.
